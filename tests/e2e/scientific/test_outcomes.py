"""Negative controls for measured scientific row reconciliation."""

import asyncio
import base64
import json
import unittest
from collections.abc import Mapping
from dataclasses import replace
from typing import Self, override
from unittest.mock import patch

from assertions import require_json_object, require_mapping, require_sequence
from clients import (
    CausalScope,
    CausalSkipped,
    GatewayClient,
    GraphQLOperationError,
    WorkerRequest,
)
from galadril_pipeline.events import Failure
from galadril_pipeline.telemetry_contract import ErrorCode, VisionPhase
from science.contracts import Observation
from science.transport import Chunk

from scientific.outcomes import (
    Outcome,
    SinkFailure,
    _persisted,
    check_isolation,
    collect_outcome,
    resolve_probe,
)
from scientific.provision import Lane
from scientific.readings import Reading, reconcile


class OutcomesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.chunk = Chunk(
            (
                Observation(8, "one", (("x0", "7.0"), ("x1", "on"))),
                Observation(9, "two", (("x0", "8"), ("x1", ""))),
            ),
            envelope=True,
        )
        self.first = Reading(8, "one", "event1", "subject", "7", {"x0": "7"})
        self.second = Reading(9, "two", "event2", "subject", "7", {"x0": 8.0})

    def test_out_of_order_commits(self) -> None:
        self.assertEqual(
            reconcile(self.chunk, [self.second, self.first]),
            (self.first, self.second),
        )

    def test_missing_duplicate_and_foreign(self) -> None:
        for rows in (
            [self.first],
            [self.first, self.first],
            [self.first, replace(self.second, event="event1")],
            [self.first, replace(self.second, identity="8")],
            [self.first, replace(self.second, entity="subject2")],
            [self.first, replace(self.second, coordinate="foreign")],
            [self.first, replace(self.second, values={"x0": "7"})],
            [self.first, replace(self.second, values={"x0": 8, "x1": 1})],
            [self.first, replace(self.second, values={"x0": True})],
        ):
            with self.assertRaises(AssertionError):
                reconcile(self.chunk, rows)


class _Challenge(GatewayClient):
    def __init__(self, *, stale_at: int = 0) -> None:
        self.stale_at = stale_at
        self.calls: list[tuple[str, str, Mapping[str, object] | None]] = []

    @override
    async def execute(
        self,
        token: str,
        query: str,
        variables: Mapping[str, object] | None = None,
        *,
        trace_id: str | None = None,
    ) -> dict[str, object]:
        self.calls.append((token, query, variables))
        if token == "local":
            raise GraphQLOperationError(
                [
                    {
                        "extensions": {"code": "FORBIDDEN"},
                        "path": ["analyticalSnapshot"],
                    }
                ],
                200,
            )
        root = "a" if len(self.calls) <= 3 else "b"
        snapshot = "c" if self.stale_at == len(self.calls) else root
        return {
            "analyticalSnapshot": json.dumps(
                {"snapshot": snapshot * 64, "sources": {}}
            )
        }


def _outcome(tenant: str, token: str) -> Outcome:
    return Outcome(
        Lane(tenant, token, "revision", "science." + tenant, "generation"),
        (Reading(8, "one", "event1", "subject", "7", {"x0": "7"}),),
        "definition",
        "cache-" + tenant,
        1,
        0,
        True,
        (tenant + "-events", tenant + "-analysis"),
        ("a" * 64, "b" * 64),
    )


class ChallengeTest(unittest.IsolatedAsyncioTestCase):
    async def test_owner_replays_same_query_on_both_sides(self) -> None:
        api = _Challenge()
        await check_isolation(
            api, _outcome("river", "local"), _outcome("machine", "owner")
        )
        self.assertEqual(
            [item[0] for item in api.calls], ["owner", "local", "owner"] * 2
        )
        for owner, challenge, after in (api.calls[:3], api.calls[3:]):
            self.assertEqual(owner, after)
            self.assertEqual(owner[1:], challenge[1:])

    async def test_stale_owner_invalidates_challenge(self) -> None:
        for index in (1, 3, 4, 6):
            with self.assertRaisesRegex(AssertionError, "snapshot changed"):
                await check_isolation(
                    _Challenge(stale_at=index),
                    _outcome("river", "local"),
                    _outcome("machine", "owner"),
                )


class _Rows:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows

    async def fetchall(self) -> list[tuple[object, ...]]:
        return self.rows


class _Journal:
    """Supply PostgreSQL-shaped rows while capturing the actual binding parameters."""

    def __init__(self, chunk: Chunk) -> None:
        self.key = f"river/raw/science/{'a' * 32}/samples.csv"
        self.checksum = base64.b64encode(bytes.fromhex(chunk.sha256)).decode(
            "ascii"
        )
        self.ticket: tuple[object, ...] = (
            self.key,
            "published",
            32,
            self.checksum,
        )
        self.progress: tuple[object, ...] = (None, None, False, False, 1, 1)
        self.event: dict[str, object] = {
            "kind": "measurement",
            "sample_index": "8",
            "coordinate": "one",
        }
        self.signed: dict[str, object] = {
            "tenant_id": "river",
            "entity_id": "subject",
            "event_id": "event1",
            "licorne_identity_id": "7",
            "scalar_names": ["x0"],
            "scalar_values": [1.0],
        }
        self.state: dict[str, object] = {
            "gol_state_value": self.signed,
            "scalar_evidence": {"x0": 1.0},
        }
        self.window: tuple[object, ...] = (3, 3, 1, True, True)
        self.requests: list[tuple[str, tuple[object, ...]]] = []
        self.downstream: list[tuple[object, ...]] = [
            ("completed", False, False, None)
        ]
        self.pending = False
        self.resolutions: list[tuple[object, ...]] = [("completed", None, True)]

    async def connect(self, _dsn: str) -> Self:
        return self

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def execute(
        self, query: str, parameters: tuple[object, ...]
    ) -> _Rows:
        self.requests.append((query, parameters))
        if "FROM ingestion_uploads" in query:
            return _Rows([self.ticket])
        if "JOIN pipeline_executions AS resolution" in query:
            if self.pending:
                self.pending = False
                return _Rows([("retry_pending", None, None)])
            return _Rows(self.resolutions)
        if "JOIN pipeline_executions AS downstream" in query:
            return _Rows(self.downstream)
        if "FROM failures" in query:
            return _Rows([self.progress])
        if "JOIN identity_links" in query:
            return _Rows([("subject", "event1", "7", self.event, self.state)])
        if "FROM causal_runs" in query:
            return _Rows([self.window])
        raise AssertionError("Unexpected scientific probe")


class _Analytics(GatewayClient):
    def __init__(self) -> None:
        self.inputs: list[dict[str, object]] = []
        self.generation = "generation"

    @override
    async def execute(
        self,
        token: str,
        query: str,
        variables: Mapping[str, object] | None = None,
        *,
        trace_id: str | None = None,
    ) -> dict[str, object]:
        if (
            token != "owner"
            or "analyticalSnapshot" not in query
            or variables is None
        ):
            raise AssertionError("Unexpected analytics session")
        raw = variables.get("definition")
        if not isinstance(raw, str):
            raise AssertionError("Missing definition")
        plan = require_json_object(raw, "dashboard")
        (source,) = require_sequence(plan["sources"], "sources")
        descriptor = require_mapping(source, "source")
        self.inputs.append(require_mapping(descriptor["input"], "input"))
        name = descriptor["id"]
        if name == "events":
            identifier = "event1"
            row = {
                "eventKey": "event1",
                "eventKind": "measurement",
                "coordinate": "one",
            }
        elif name == "analysis":
            identifier = "subject"
            row = {"samples": "3", "links": "0"}
        else:
            raise AssertionError("Unexpected dashboard source")
        projection = {
            "snapshot": "a" * 64,
            "sources": {
                name: {
                    "snapshot": "b" * 64,
                    "generation": self.generation,
                    "ids": [identifier],
                    "rows": [row],
                }
            },
        }
        return {"analyticalSnapshot": json.dumps(projection)}


class CollectorTest(unittest.IsolatedAsyncioTestCase):
    """Characterize the real collector with deterministic adapter responses."""

    def setUp(self) -> None:
        self.lane = _outcome("river", "owner").lane
        self.chunk = Chunk(
            (Observation(8, "one", (("x0", "1"),)),), envelope=True
        )
        self.db = _Journal(self.chunk)
        self.api = _Analytics()
        self.stages: list[str] = []
        self.probes: list[Failure] = []
        self.source = "science_" + "a" * 32
        self.result: dict[str, object] = {
            "observation_count": 3,
            "entity_scope_size": 1,
            "event_scope_size": 3,
            "causal_links": 0,
            "cache_key": "cache-river",
        }

    async def _collect(self) -> Outcome:
        async def check() -> None:
            self.stages.append("active")

        async def denial(failure: Failure) -> str:
            self.probes.append(failure)
            return "gateway pinned_policy Read Relationship"

        async def authorize(
            _phase: str, _body: Mapping[str, object]
        ) -> Mapping[str, object]:
            raise AssertionError("Unexpected external worker authorization")

        async def publish(
            entity: str,
            *,
            source_key: str,
            trace_id: str,
            authorize: WorkerRequest,
            scope: CausalScope,
            event: str,
        ) -> str:
            self.assertEqual(
                (entity, source_key, event), ("subject", self.db.key, "event1")
            )
            self.assertEqual(
                scope,
                CausalScope(
                    "river",
                    "observations",
                    "revision",
                    "discover",
                    "science.river::Measurement",
                ),
            )
            self.assertEqual(len(trace_id), 32)
            self.stages.append("dispatch")
            return "correlation"

        async def causal(
            entity: str, *, correlation_id: str, scope: CausalScope
        ) -> dict[str, object]:
            self.assertEqual(
                (entity, correlation_id, scope.tenant),
                ("subject", "correlation", "river"),
            )
            if self.result.get("status") == "skipped":
                raise CausalSkipped("cache-river", "empty_slice")
            self.stages.append("analysis")
            return self.result

        with (
            patch(
                "scientific.outcomes.psycopg.AsyncConnection.connect",
                new=self.db.connect,
            ),
            patch("scientific.outcomes.publish_causal_command", new=publish),
            patch("scientific.outcomes.read_causal_state", new=causal),
        ):
            return await collect_outcome(
                self.api,
                self.lane,
                self.chunk,
                authorize,
                source=self.source,
                generation=7,
                published=lambda: self.stages.append("bronze"),
                check=check,
                denial=denial,
            )

    async def test_skip_is_localized_without_changing_the_command(self) -> None:
        self.result = {"status": "skipped"}
        for age, states, position in [
            (900000001, 0, "before"),
            (900000000, 1, "inside"),
            (0, 1, "inside"),
            (-1, 0, "after"),
        ]:
            self.db.window = (1, age, 900000000, states)
            with self.assertRaisesRegex(
                AssertionError, f"skipped.*empty_slice.*{position}"
            ) as error:
                await self._collect()
            self.assertNotIn("cache-river", str(error.exception))
            self.assertNotIn("subject", str(error.exception))
            self.assertEqual(self.db.requests[-1][1][:2], ("event1", "event1"))
        self.db.window = (0, None, 900000000, 0)
        with self.assertRaisesRegex(AssertionError, "ambiguous"):
            await self._collect()

    async def test_graph_join_waits_for_complete_sink_count(self) -> None:
        with patch(
            "scientific.outcomes.psycopg.AsyncConnection.connect",
            new=self.db.connect,
        ):
            self.db.progress = (None, None, False, False, 0, 0)
            self.assertIsNone(
                await _persisted(self.lane, self.chunk, self.db.key)
            )
            self.assertEqual(len(self.db.requests), 1)
            self.db.progress = (None, None, False, False, 0, 1)
            self.assertIsNotNone(
                await _persisted(self.lane, self.chunk, self.db.key)
            )
            self.assertEqual(len(self.db.requests), 3)
            self.db.progress = (None, None, False, False, 1, 2)
            with self.assertRaisesRegex(AssertionError, "sink count"):
                await _persisted(self.lane, self.chunk, self.db.key)

    async def test_authority_and_measurement_scope(self) -> None:
        result = await self._collect()
        self.assertEqual(
            self.stages, ["active", "bronze", "dispatch", "analysis"]
        )
        self.assertEqual(
            (
                result.rows,
                result.identities,
                result.observations,
                result.causal_links,
            ),
            (1, 1, 3, 0),
        )
        self.assertEqual(
            result.readings,
            (Reading(8, "one", "event1", "subject", "7", {"x0": 1.0}),),
        )
        journal, progress, graph, window = self.db.requests
        self.assertIn("NOT failed.retry_pending", progress[0])
        self.assertIn("ticket->>'issuer' = %s", journal[0])
        self.assertEqual(
            journal[1],
            (
                "river",
                "observations",
                "revision",
                f"acquisition:{self.source}:7",
            ),
        )
        self.assertEqual(
            graph[1],
            (
                "river",
                "river/observations/revision",
                f"s3://lake/{self.db.key}",
                "science.river::Measurement",
                "science.river::ObservationState",
                2,
            ),
        )
        self.assertEqual(
            window[1],
            (
                "event1",
                "science.river::ObservationState",
                "event1",
                "subject",
                "river",
                "entity:subject",
                "cache-river",
                "science.river::CausalRun",
            ),
        )
        self.assertEqual(
            self.api.inputs,
            [
                {
                    "kind": "events",
                    "ids": ["event1"],
                    "symbol": "science.river::Measurement",
                    "start_ms": 0,
                    "end_ms": 4102444800000,
                    "fields": [
                        "eventKey=@id",
                        "eventKind=kind",
                        "coordinate=coordinate",
                    ],
                },
                {
                    "kind": "causal",
                    "ids": ["subject"],
                    "fields": [
                        "samples=observation_count",
                        "links=causal_links",
                    ],
                },
            ],
        )

    async def test_malformed_publication_never_dispatches(self) -> None:
        for ticket in (
            (self.db.key, "published", 32, "other"),
            (self.db.key, "published", 31, self.db.checksum),
            (
                self.db.key.replace("river", "machine"),
                "published",
                32,
                self.db.checksum,
            ),
            (self.db.key, "rejected", 32, self.db.checksum),
            (self.db.key, "cancelled", 32, self.db.checksum),
            (self.db.key, "unknown", 32, self.db.checksum),
        ):
            self.db.ticket = ticket
            with self.assertRaises(AssertionError):
                await asyncio.wait_for(self._collect(), timeout=1)
        self.assertEqual(self.stages, ["active"] * 6)

    async def test_signed_measurement_must_match_state(self) -> None:
        for field, value in (
            ("tenant_id", "machine"),
            ("entity_id", "foreign"),
            ("event_id", "foreign"),
            ("licorne_identity_id", 8),
            ("scalar_names", ["x1"]),
            ("scalar_values", [2.0]),
            ("scalar_values", [True]),
            ("scalar_names", ["x0", "x0"]),
        ):
            self.db.state["gol_state_value"] = {**self.db.signed, field: value}
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(AssertionError),
            ):
                await self._collect()
        self.assertEqual(self.api.inputs, [])

    async def test_wrong_projection_generation_stops_before_dispatch(
        self,
    ) -> None:
        self.api.generation = "stale"
        with self.assertRaisesRegex(AssertionError, "projection differs"):
            await self._collect()
        self.assertEqual(self.stages, ["active", "bronze"])

    async def test_quarter_hour_counterfactual_cannot_replace_the_actual_window(
        self,
    ) -> None:
        self.db.window = (3, 3, 1, True, False)
        result = await self._collect()
        self.assertIs(result.within_quarter_hour, False)
        self.assertIn("interval '15 minutes'", self.db.requests[-1][0])

    async def test_missing_current_event_or_foreign_window_fails(self) -> None:
        for window in (
            (3, 3, 0, True, True),
            (3, 3, 1, False, True),
            (2, 2, 1, True, True),
            (3, 3, 1, True, None),
        ):
            self.db.window = window
            with self.assertRaisesRegex(AssertionError, "Amarth window"):
                await self._collect()
        self.assertEqual(len(self.api.inputs), 4)

    async def _probe(
        self,
        label: str = "gateway write_invariant Flow",
        *,
        expect_creation: bool = True,
    ) -> str:
        async def check() -> None:
            self.stages.append("active")

        async def denial(failure: Failure) -> str:
            self.probes.append(failure)
            return label

        with patch(
            "scientific.outcomes.psycopg.AsyncConnection.connect",
            new=self.db.connect,
        ):
            return await resolve_probe(
                self.lane,
                self.chunk,
                source=self.source,
                generation=7,
                expect_creation=expect_creation,
                check=check,
                denial=denial,
            )

    async def test_measurement_requires_canonical_unsigned_decimal(
        self,
    ) -> None:
        for index in (
            8,
            True,
            "08",
            "+8",
            "٨",
            "8.0",
            "8\n",
            "-1",
            "18446744073709551616",
            "9" * 6000,
        ):
            self.db.event["sample_index"] = index
            with self.assertRaisesRegex(AssertionError, "measurement index"):
                await self._collect()

    async def test_resolve_probe_scopes_success_to_current_bronze_object(
        self,
    ) -> None:
        self.assertEqual(await self._probe(), "resolved")
        query, parameters = self.db.requests[1]
        self.assertIn(
            "resolution.correlation_id = origin.correlation_id", query
        )
        self.assertIn("resolution.tenant_id = origin.tenant_id", query)
        self.assertIn("resolution.pipeline = origin.pipeline", query)
        for binding in (
            "jsonb_array_length(projected.items) = 1",
            "->'is_unknown' = 'false'::jsonb",
            "->'licorne_created_identity' = to_jsonb(%s::boolean)",
            "prototype.tenant_id = resolution.tenant_id",
            "prototype.entity_id = projected.items->0->>'resolved_entity_id'",
            "prototype.licorne_identity_id",
            "prototype.gol_receipt",
            "prototype.gol_value->>'entity_id'",
            "prototype.gol_value->>'licorne_identity_id'",
        ):
            self.assertIn(binding, query)
        self.assertIn(
            "origin.result->'output'->'record'->>'storage_path' = %s", query
        )
        self.assertEqual(
            parameters,
            (
                True,
                "river",
                "river/observations/revision",
                f"s3://lake/{self.db.key}",
            ),
        )
        self.assertFalse(self.probes)

    async def test_resolution_retries_are_not_terminal(self) -> None:
        self.db.pending = True
        self.assertEqual(await self._probe(expect_creation=False), "resolved")
        journal, pending, settled, sink = self.db.requests
        self.assertIn("downstream.status", sink[0])
        self.assertEqual(pending, settled)
        self.assertIn("resolution.retry_pending", pending[0])
        self.assertIn("NOT origin.retry_pending", pending[0])
        self.assertIs(pending[1][0], False)
        self.assertNotEqual(journal, pending)
        self.assertFalse(self.probes)

    async def test_terminal_infer_failure_cannot_be_a_gateway_denial(
        self,
    ) -> None:
        diagnostic = Failure(
            code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER
        ).model_dump_json()
        self.db.resolutions = [("infer_failed", diagnostic, None)]
        with self.assertRaisesRegex(
            AssertionError, "inference failed"
        ) as terminal:
            await self._probe()
        self.assertNotIn(diagnostic, str(terminal.exception))
        self.assertFalse(self.probes)

    async def test_resolve_probe_waits_for_matching_sink(self) -> None:
        self.db.downstream = [("failed", False, False, "private")]
        with self.assertRaisesRegex(AssertionError, "downstream sink"):
            await self._probe()
        sql, params = self.db.requests[-1]
        self.assertIn("downstream.correlation_id = origin.correlation_id", sql)
        self.assertIn("authz_outbox", sql)
        self.assertIn(f"s3://lake/{self.db.key}", params)
        self.assertFalse(self.probes)

    async def test_sink_error_retains_its_own_occurrence_after_resolution(
        self,
    ) -> None:
        failure = Failure(
            code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER
        )
        self.db.downstream = [
            ("failed", False, False, failure.model_dump_json())
        ]
        with self.assertRaisesRegex(
            SinkFailure, "downstream sink.*access_denied"
        ) as terminal:
            await self._probe()
        self.assertEqual(terminal.exception.diagnostic, failure)
        self.assertNotIn(str(failure.occurrence_id), str(terminal.exception))
        self.assertEqual(self.probes, [])
        self.assertIn("downstream.error", self.db.requests[-1][0])

    async def test_resolve_probe_exact_denial_only(self) -> None:
        failure = Failure(
            code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER
        )
        self.db.resolutions = [("failed", failure.model_dump_json(), None)]
        self.assertEqual(await self._probe(), "gateway write_invariant Flow")
        self.assertEqual(self.probes, [failure])
        detail = "gateway write_invariant Flow WriteDown symbol identity_state fresh same_generation"
        self.assertEqual(await self._probe(detail), detail)
        with self.assertRaises(AssertionError):
            await self._probe(detail + " untrusted")
        with self.assertRaises(AssertionError):
            await self._probe("untrusted detail")
        for rows in (
            [("completed", None, False)],
            [("completed", None, True)] * 2,
            [("failed", "sensitive", None)],
            [
                (
                    "failed",
                    failure.model_dump_json(exclude={"occurrence_id"}),
                    None,
                )
            ],
        ):
            self.db.resolutions = list(rows)
            with self.assertRaises(AssertionError):
                await self._probe()

    async def test_other_capture_failure_does_not_decide_new_result(
        self,
    ) -> None:
        self.db.progress = ("resolve", "stale", False, False, 1, 1)
        self.assertEqual((await self._collect()).rows, 1)
        self.assertFalse(self.probes)

    async def test_only_current_capture_correlates_denial(self) -> None:
        failure = Failure(
            code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER
        )
        self.db.progress = (
            "resolve",
            failure.model_dump_json(),
            True,
            False,
            0,
            0,
        )
        with self.assertRaises(AssertionError) as terminal:
            await self._collect()
        self.assertEqual(self.probes, [failure])
        self.assertEqual(
            terminal.exception.__notes__,
            ["Scientific river: gateway pinned_policy Read Relationship"],
        )
        self.assertNotIn(str(failure.occurrence_id), str(terminal.exception))
        query, parameters = self.db.requests[1]
        self.assertIn("origin.correlation_id = failed.correlation_id", query)
        self.assertIn("origin.tenant_id = failed.tenant_id", query)
        self.assertEqual(parameters[0], f"s3://lake/{self.db.key}")

    async def test_no_gateway_join_with_missing_or_foreign_occurrence(
        self,
    ) -> None:
        failure = Failure(
            code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER
        )
        for error, matched in (
            (failure.model_dump_json(exclude={"occurrence_id"}), True),
            (
                failure.model_copy(
                    update={"code": ErrorCode.INTERNAL}
                ).model_dump_json(),
                True,
            ),
            ("{invalid}", True),
        ):
            self.db.progress = ("resolve", error, matched, False, 0, 0)
            with self.assertRaises(AssertionError):
                await self._collect()
        self.assertEqual(self.probes, [])

    async def test_vision_failure_does_not_log_untrusted_details(self) -> None:
        self.db.progress = ("resolve", "sensitive", True, False, 0, 0)
        with self.assertRaisesRegex(
            AssertionError, "resolve failed"
        ) as failure:
            await self._collect()
        self.assertNotIn("sensitive", str(failure.exception))
        self.assertEqual(self.stages, ["active", "bronze"])


if __name__ == "__main__":
    unittest.main()
