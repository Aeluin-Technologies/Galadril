"""Tests for Vision's ESKG-to-Amarth observation bridge."""

import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from random import Random
from threading import Event
from types import SimpleNamespace
from typing import Never
from unittest.mock import AsyncMock, Mock, patch

import pytest
from amarth.inquiry import RevisionPlan
from amarth.observations import CausalLink, ObservationWindow, WindowEvidence
from amarth.router import AmarthRouter, AnalysisResult
from amarth.study import Investigation, Report, investigate
from galadril_ontology import (
    GatewayGolClient,
    GolDenied,
    GolEffect,
    GolLease,
    GolRequest,
)
from galadril_pipeline.embedding_profiles import EmbeddingProfile
from galadril_vision.causal.runner import (
    AmarthCausalRunner,
    CausalJobError,
    CausalSliceSpec,
    build_slice_spec_from_step_params,
)
from galadril_vision.causal.study_evidence import Predecessor, study_summary
from galadril_vision.connectors.postgres.client import PostgresClient
from galadril_vision.connectors.postgres.fence import (
    ExecutionFence,
    ExecutionFenceLost,
)
from galadril_vision.connectors.postgres.graph import GraphStore
from pydantic import JsonValue, TypeAdapter

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_LEASE = GolLease(
    tenantId="tenant-a",
    ontologyId="test",
    ontologyVersion="1.0.0",
    sourceRevision="revision",
    generationId="generation",
    contextId="context",
)


class _Cursor:
    def __init__(
        self, rows: list[tuple[object, ...]] | None = None, *, rowcount: int = 1
    ) -> None:
        self.rows = rows or []
        self.rowcount = rowcount

    async def fetchone(self) -> tuple[object, ...] | None:
        return None

    async def fetchall(self) -> list[tuple[object, ...]]:
        return self.rows


class _Connection:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    @property
    def statements(self) -> int:
        return len(self.calls)

    async def execute(
        self, query: str, parameters: tuple[object, ...]
    ) -> _Cursor:
        assert query.count("%s") == len(parameters)
        assert "$1" not in query
        self.calls.append((query, parameters))
        if "SELECT EXISTS" in query:
            return Mock(spec=_Cursor, fetchone=AsyncMock(return_value=(False,)))
        return _Cursor()


class _Client:
    def __init__(self) -> None:
        self.connection = _Connection()
        self.pg: PostgresClient = Mock(
            spec=PostgresClient, tenant_connection=self.tenant_connection
        )

    @asynccontextmanager
    async def tenant_connection(
        self,
        tenant_id: str,
        *,
        execution_fence: ExecutionFence | None = None,
        effect_deadline: float | None = None,
    ) -> AsyncGenerator[_Connection]:
        assert tenant_id == "tenant-a"
        assert execution_fence is None
        yield self.connection


def _causal_runner(
    client: _Client,
    *,
    graph: GraphStore | None = None,
    k_max: int = 0,
    profile: EmbeddingProfile | None = None,
) -> AmarthCausalRunner:
    """Exercises the public coordinator with typed SQL and graph ports."""
    return AmarthCausalRunner(
        pg=client.pg,
        embedding_profile=profile,
        graph=graph if graph is not None else Mock(spec=GraphStore),
        tenant_id="tenant-a",
        spec=build_slice_spec_from_step_params(
            {
                "target": "entity:one",
                "bucket": "1s",
                "k_min": 1 if k_max else 0,
                "k_max": k_max,
            }
        ),
        target_outcome="confidence",
    )


def _graph_scope(
    relationships: tuple[tuple[str, str, str, dict[str, JsonValue]], ...] = (),
) -> GraphStore:
    """Supplies the same bounded neighborhood for the real SQL readers."""
    return Mock(
        spec=GraphStore,
        get_entity_k_hop_neighbors=AsyncMock(return_value=("two",)),
        get_event_ids_for_entities=AsyncMock(return_value=("event-one",)),
        get_relationship_observations=AsyncMock(return_value=relationships),
        upsert_causal_link=AsyncMock(),
    )


class _ObservationCapture:
    """Records the admitted input passed to Amarth without running a model."""

    def __init__(self) -> None:
        self.windows: list[ObservationWindow] = []

    def analyze_observation_window(
        self, window: ObservationWindow, outcome: str, **_kwargs: object
    ) -> dict[str, object]:
        assert outcome == "confidence"
        self.windows.append(window)
        return {
            "causal_links": [],
            "causal_effects": [],
            "metadata": {"samples_processed": 1, "counterfactual_ready": False},
        }


def _space() -> EmbeddingProfile:
    return EmbeddingProfile.model_validate_json(
        Path(
            "platform/pipeline/tests/fixtures/embedding_profile.json"
        ).read_bytes()
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_graph_without_approved_space_omits_vectors() -> None:
    client = _Client()
    await _causal_runner(client, graph=_graph_scope(), k_max=2).run()
    assert all(
        "FROM entity_embeddings" not in query
        for query, _ in client.connection.calls
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_neighborhood_uses_the_closed_bucket_before_cache_lookup() -> (
    None
):
    """A later event must not choose an earlier cohort or reuse an open traversal."""
    at = datetime.fromisoformat("2026-10-05T05:30:00.900000+05:30")
    cutoff = datetime(2026, 10, 5, tzinfo=UTC)
    graph = _graph_scope()
    payloads: list[dict[str, object]] = []

    def record(payload: dict[str, object]) -> str:
        payloads.append(payload.copy())
        return "key"

    with (
        patch.object(
            graph, "get_entity_k_hop_neighbors", return_value=()
        ) as hops,
        patch.object(
            graph, "get_event_ids_for_entities", return_value=()
        ) as events,
        patch("galadril_vision.causal.runner._make_cache_key", new=record),
    ):
        await _causal_runner(_Client(), graph=graph, k_max=2).run(at=at)
    assert hops.await_args is not None and events.await_args is not None
    assert hops.await_args.kwargs.get("as_of") == cutoff
    assert events.await_args.kwargs["window_end"] == cutoff
    (payload,) = payloads
    assert payload["graph_selection"] == "event-cut/v1"


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_historical_causal_edges_cannot_supply_new_discovery_evidence() -> (
    None
):
    """Exclude earlier conclusions from both graph traversal and feature reads."""
    graph = _graph_scope()
    with (
        patch.object(
            graph, "get_entity_k_hop_neighbors", return_value=("two",)
        ) as neighbors,
        patch.object(
            graph, "get_relationship_observations", return_value=()
        ) as features,
    ):
        await _causal_runner(_Client(), graph=graph, k_max=2).run()
    for query in (neighbors, features):
        query.assert_awaited_once()
        assert query.await_args is not None
        kinds = TypeAdapter(tuple[str, ...]).validate_python(
            query.await_args.kwargs["relationship_types"]
        )
        assert "TRIGGERS" in kinds
        assert "CAUSES" not in kinds


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_queries_use_psycopg_placeholders() -> None:
    """Keeps every causal SQL path compatible with the live psycopg pool."""
    client = _Client()
    result = await _causal_runner(
        client, graph=_graph_scope(), k_max=2, profile=_space()
    ).run()

    assert result["reason"] == "empty_slice"
    assert client.connection.statements == 7
    queries = [query for query, _ in client.connection.calls]
    assert sum("SELECT result_summary" in query for query in queries) == 1
    assert sum("SELECT EXISTS" in query for query in queries) == 1
    assert sum("pg_advisory_xact_lock(" in query for query in queries) == 1
    assert sum("FROM entity_states" in query for query in queries) == 1
    assert sum("FROM entity_embeddings" in query for query in queries) == 1
    query, arguments = next(
        (query, params)
        for query, params in client.connection.calls
        if "FROM entity_embeddings" in query
    )
    assert "embedding_profile = %s" in query
    assert _space().space_id in arguments
    assert _space().index.execution_id in arguments
    assert _space().index.artifact_sha256 in arguments
    assert _space().index.model in arguments
    assert _space().index.revision in arguments
    assert "metadata->'gol_value'->>'event_id'" in query
    assert sum("FROM eskg_events" in query for query in queries) == 1
    assert sum("INSERT INTO causal_runs" in query for query in queries) == 1


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_analysis_receives_states_embeddings_scalar_values_and_edges() -> (
    None
):
    """Passes admitted scalar evidence and graph and embedding features to Amarth."""
    observed = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    signed = {
        "tenant_id": "tenant-a",
        "entity_id": "one",
        "event_id": "event-one",
        "state_type": "Trial",
        "event_time": observed.isoformat(),
        "confidence": 0.99,
        "scalar_names": ["treatment", "outcome"],
        "scalar_values": [1.0, 6.5],
    }

    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            result = await super().execute(query, parameters)
            if "FROM entity_states" in query:
                return _Cursor(
                    [
                        (
                            observed,
                            "Trial",
                            {
                                "gol_state_symbol_key": "test::ObservationState",
                                "gol_state_id": "state-one",
                                "gol_state_value": signed,
                                "gol_state_receipt": "signed-provenance",
                            },
                            "one",
                            "event-one",
                        )
                    ]
                )
            if "FROM entity_embeddings" in query:
                return _Cursor(
                    [
                        (
                            observed,
                            "text",
                            [1.0] + [0.0] * 1023,
                            "one",
                            {"state_type": "Trial"},
                            "embedding-1",
                        )
                    ]
                )
            return result

    client = _Client()
    client.connection = Connection()
    relationships: tuple[tuple[str, str, str, dict[str, JsonValue]], ...] = (
        ("one", "two", "TRIGGERS", {"timestamp": observed.isoformat()}),
    )
    analysis = _ObservationCapture()

    with patch(
        "galadril_vision.causal.runner.AmarthRouter",
        return_value=analysis,
    ):
        result = await _causal_runner(
            client, graph=_graph_scope(relationships), k_max=2, profile=_space()
        ).run()

    assert result["status"] == "success"
    (window,) = analysis.windows
    state, embedding = window.observations
    assert state.scalar_values == {
        "confidence": 0.99,
        "treatment": 1.0,
        "outcome": 6.5,
    }
    assert embedding.embeddings["text_embedding"] == (1.0,) + (0.0,) * 1023
    assert window.relationships[0].relationship_type == "TRIGGERS"


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize(
    ("format_name", "expected_second"),
    [
        ("aware", 2),
        ("naive", None),
        ("zulu", 4),
        ("outside", None),
        ("old", None),
        ("bad", None),
        ("missing", None),
        ("late", 12),
        ("unknown_at_cut", None),
        ("malformed_second_clock", None),
        ("boundary", 0),
    ],
)
async def test_relationship_observation_uses_the_bounded_window(
    format_name: str, expected_second: int | None
) -> None:
    runner = _causal_runner(_Client(), k_max=2)
    analysis = _ObservationCapture()

    async def graph_window(
        _spec: CausalSliceSpec, entity_id: str, start: datetime, end: datetime
    ) -> tuple[object, ...]:
        properties: dict[str, dict[str, object]] = {
            "aware": {"timestamp": start + timedelta(seconds=2)},
            "naive": {
                "observed_at": (start + timedelta(seconds=3))
                .replace(tzinfo=None)
                .isoformat()
            },
            "zulu": {
                "timestamp": (start + timedelta(seconds=4))
                .isoformat()
                .replace("+00:00", "Z")
            },
            "outside": {"timestamp": (end + timedelta(seconds=1)).isoformat()},
            "old": {"timestamp": start - timedelta(seconds=2)},
            "late": {
                "timestamp": start + timedelta(seconds=3),
                "observed_at": start + timedelta(seconds=12),
            },
            "unknown_at_cut": {
                "timestamp": start + timedelta(seconds=3),
                "observed_at": end + timedelta(seconds=1),
            },
            "malformed_second_clock": {"timestamp": start, "observed_at": ""},
            "boundary": {"observed_at": start},
            "bad": {"timestamp": "invalid"},
            "missing": {},
        }
        states = ((start, "Trial", {"confidence": 0.9}, entity_id, "event"),)
        relationships = (
            (entity_id, "two", "TRIGGERS", properties[format_name]),
        )
        return (entity_id,), ("event",), states, (), (), relationships

    with (
        patch.object(runner, "_graph_window", side_effect=graph_window),
        patch(
            "galadril_vision.causal.runner.AmarthRouter",
            return_value=analysis,
        ),
    ):
        assert (await runner.run())["status"] == "success"

    (window,) = analysis.windows
    if expected_second is None:
        assert window.relationships == ()
        return
    (relationship,) = window.relationships
    assert relationship.observed_at == window.start + timedelta(
        seconds=expected_second
    )


def _recommit_invalid_claim(report: Report, substitution: str) -> Report:
    """Recommit a false claim on the same roster, preserving record offsets."""
    from amarth.dossier import Basis

    if substitution == "grid":
        edited = report.model_copy(update={"evidence": "f" * 64})
    elif substitution == "positions":
        (proposal,) = report.dossier.proposals
        cohort = proposal.cohort.model_copy(update={"positions": "f" * 64})
        changed = proposal.model_copy(update={"cohort": cohort})
        dossier = report.dossier.model_copy(update={"proposals": (changed,)})
        edited = report.model_copy(update={"dossier": dossier})
    elif substitution == "adjustment":
        rows = tuple(
            r.model_copy(update={"detail": "dowhy_backdoor:[y]"})
            if r.kind == "identification"
            else r
            for r in report.records
        )
        edited = report.model_copy(update={"records": rows})
    elif substitution == "profile":
        search, provider = report.methods
        edited = report.model_copy(
            update={
                "methods": (
                    search,
                    provider.model_copy(update={"identification": "none"}),
                )
            }
        )
    else:
        rows = tuple(
            r.model_copy(
                update={"kind": "total", "status": "estimated", "value": 1.0}
            )
            if r.kind == "scope"
            else r
            for r in report.records
        )
        edited = report.model_copy(update={"records": rows})
    dossier = edited.dossier
    digest = hashlib.sha256(b"amarth.scalar.dossier.v1\0")
    digest.update(edited.model_dump_json(exclude={"dossier"}).encode())
    digest.update(
        dossier.model_dump_json(include=set(Basis.model_fields)).encode()
    )
    for proposal in dossier.proposals:
        digest.update(proposal.cohort.model_dump_json().encode())
    return edited.model_copy(
        update={
            "dossier": dossier.model_copy(
                update={"commitment": digest.hexdigest()}
            )
        }
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize(
    "substitution",
    [
        "none",
        "plan",
        "document",
        "window",
        "adjustment",
        "context",
        "profile",
        "positions",
        "grid",
        "missing",
        "swapped",
        "ambiguous",
    ],
)
async def test_simulation_is_preserved_without_certifying_counterfactuals(
    substitution: str,
) -> None:
    """Run an explicit additive study through the public Vision coordinator."""
    client = _Client()
    runner = _causal_runner(client, k_max=2)
    spec = build_slice_spec_from_step_params(
        {
            "target": "entity:one",
            "bucket": "1s",
            "lookback": "30m",
            "k_max": 2,
            "amarth_target_outcome": "State.y",
            "investigation": {
                "version": 1,
                "variables": [
                    {"name": name, "feature": f"State.{name}"} for name in "xy"
                ],
                "treatment": "x",
                "outcome": "y",
                "control": -0.5,
                "intervention": 0.5,
                "graphs": [
                    {
                        "name": "additive",
                        "edges": [{"source": "x", "target": "y"}],
                        "assumptions": [
                            "causal_sufficiency",
                            "linear_additive",
                            "independent_errors",
                        ],
                    }
                ],
            },
        }
    )
    start = datetime(2026, 9, 30, tzinfo=UTC)
    rng = Random(23)
    rows: list[tuple[datetime, str, dict[str, float], str, str]] = []
    for i in range(256):
        x = rng.gauss(0, 1)
        values = {"x": x, "y": 2 * x + rng.gauss(0, 0.1)}
        rows.append(
            (start + timedelta(seconds=i), "State", values, "one", str(i))
        )
    window = (("one",), tuple(row[4] for row in rows), tuple(rows), (), (), ())

    def produce(
        plan: Investigation,
        inputs: ObservationWindow,
        *,
        predecessor: str | None,
    ) -> Report:
        if substitution == "plan":
            plan = plan.model_copy(update={"control": -0.75})
        if substitution == "window":
            inputs = inputs.model_copy(
                update={"start": inputs.start - timedelta(seconds=1)}
            )
        report = investigate(plan, inputs, predecessor=predecessor)
        if substitution == "document":
            return report.model_copy(update={"evidence": "f" * 64})
        if substitution in (
            "adjustment",
            "context",
            "profile",
            "positions",
            "grid",
        ):
            return _recommit_invalid_claim(report, substitution)
        return report

    def review(
        report: Report,
        plan: Investigation,
        inputs: ObservationWindow,
        source: str,
        parent: Predecessor | None,
    ) -> dict[str, object]:
        first, second, *tail = inputs.observations
        replacements = {
            "missing": (second, *tail),
            "swapped": (second, first, *tail),
            "ambiguous": (first, first, *tail),
        }
        if substitution in replacements:
            inputs = inputs.model_copy(
                update={"observations": replacements[substitution]}
            )
        return study_summary(report, plan, inputs, source, parent)

    with (
        patch("galadril_vision.causal.runner.study_summary", new=review),
        patch("galadril_vision.causal.runner.investigate", new=produce),
        patch.object(runner, "_graph_window", return_value=window),
        patch(
            "galadril_vision.causal.runner._make_cache_key",
            new=_cache_revision,
        ),
    ):
        job = runner.run(
            spec=spec,
            at=start + timedelta(minutes=30),
            target_outcome="State.y",
        )
        if substitution != "none":
            with pytest.raises(GolDenied):
                await job
            assert not any(
                "INSERT INTO causal_runs" in query
                for query, _ in client.connection.calls
            )
            return
        result = await job
    assert result["status"] == "success"
    assert result["cache_key"] == "revision-21"
    (stored,) = (
        args[-1]
        for query, args in client.connection.calls
        if "INSERT INTO causal_runs" in query
    )
    assert isinstance(stored, str)
    summary = _JSON_OBJECT.validate_json(stored)["gol_value"]
    assert isinstance(summary, dict) and isinstance(
        summary["investigation"], str
    )
    document = _JSON_OBJECT.validate_json(summary["investigation"])
    records = document["records"]
    assert isinstance(records, list)
    assert any(
        isinstance(row, dict)
        and row.get("kind") == "counterfactual"
        and row.get("status") == "simulated"
        for row in records
    )
    assert summary["counterfactual_ready"] is False


def test_causal_slice_uses_owned_limits_from_step_parameters() -> None:
    spec = build_slice_spec_from_step_params(
        {
            "target": "entity:face-node",
            "lookback": "30m",
            "bucket": "15m",
            "max_events": "10",
            "max_states": -2,
            "k_min": 2,
            "k_max": 1,
            "max_vertices": 7,
            "include_presence_links": False,
        }
    )

    assert spec.target == "entity:face-node"
    assert spec.lookback == timedelta(minutes=30)
    assert spec.bucket == "15m"
    assert spec.max_events == 10
    assert spec.max_states == 1
    assert (spec.k_min, spec.k_max, spec.max_vertices) == (2, 2, 7)
    assert not spec.include_presence_links


def test_causal_slice_defaults_bound_an_unconfigured_request() -> None:
    spec = build_slice_spec_from_step_params({})

    assert spec.lookback == timedelta(days=7)
    assert spec.bucket == "1h"
    assert (spec.max_events, spec.max_states) == (20_000, 20_000)
    assert (spec.k_min, spec.k_max, spec.max_vertices) == (1, 2, 500)
    assert spec.include_presence_links


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ({"lookback": 30}, "Causal lookback must be a duration string"),
        ({"max_states": [10]}, "Causal slice limits must be numeric"),
    ],
)
def test_causal_slice_rejects_malformed_limits(
    parameters: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        build_slice_spec_from_step_params(parameters)


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("event", "signed_update", "expected_error"),
    [
        ("event-one", {}, None),
        ("wrong-event", {}, "scope changed"),
        ("event-one", {"tenant_id": "tenant-b"}, "scope changed"),
        ("event-one", {"entity_id": "other"}, "scope changed"),
        ("event-one", {"state_type": "Other"}, "scope changed"),
        ("event-one", {"event_time": "invalid"}, "time unavailable"),
        ("event-one", {"event_time": "2026-09-29T00:00:00Z"}, "time changed"),
        ("event-one", {"event_time": 1}, "time changed"),
        ("event-one", {"scalar_values": []}, "scalar observation unavailable"),
        ("event-one", {"scalar_names": [1]}, "scalar observation unavailable"),
        (
            "event-one",
            {"scalar_names": ["signal", "signal"], "scalar_values": [1.5, 2.5]},
            "scalar observation unavailable",
        ),
        (
            "event-one",
            {"scalar_names": ["confidence"]},
            "scalar observation unavailable",
        ),
        ("event-one", {"scalar_names": None}, "scalar observation unavailable"),
    ],
)
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_observation_uses_signed_values_only(
    event: str,
    signed_update: dict[str, object],
    expected_error: str | None,
) -> None:
    now = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    signed: dict[str, object] = {
        "tenant_id": "tenant-a",
        "entity_id": "one",
        "event_id": "event-one",
        "state_type": "Trial",
        "event_time": now.astimezone(timezone(timedelta(hours=2))).isoformat(),
        "confidence": 0.95,
        "scalar_names": ["signal"],
        "scalar_values": [1.5],
        "display_label": "private",
        **signed_update,
    }

    class Cursor(_Cursor):
        async def fetchall(self) -> list[tuple[object, ...]]:
            return [
                (
                    now,
                    "Trial",
                    {
                        "confidence": 100.0,
                        "gol_state_symbol_key": "test::ObservationState",
                        "gol_state_id": "state-one",
                        "gol_state_value": signed,
                        "gol_state_receipt": "signed-provenance",
                    },
                    "one",
                    event,
                )
            ]

    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            result = await super().execute(query, parameters)
            return result if "SELECT EXISTS" in query else Cursor()

    @asynccontextmanager
    async def authorize(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[None]]:
        (effect,) = effects
        assert tenant_id == "tenant-a"
        assert effect.receipt == "signed-provenance"
        assert effect.instance_id == "state-one"
        assert effect.proposal == signed
        assert effect.read_fields is not None
        assert "display_label" not in effect.read_fields
        yield (None,)

    client = _Client()
    client.connection = Connection()

    analysis = _ObservationCapture()

    @asynccontextmanager
    async def authorize_or_write(
        effects: Sequence[GolEffect], *, tenant_id: str
    ) -> AsyncGenerator[tuple[str | None]]:
        (effect,) = effects
        if effect.operation == "write":
            assert tenant_id == "tenant-a"
            yield ("unit-receipt",)
        else:
            async with authorize(effects, tenant_id=tenant_id) as receipts:
                yield receipts

    runner = _causal_runner(client)
    with (
        patch(
            "galadril_vision.causal.runner.protected_gol_effects",
            authorize_or_write,
        ),
        patch(
            "galadril_vision.causal.runner.AmarthRouter",
            return_value=analysis,
        ),
    ):
        if expected_error is not None:
            with pytest.raises(GolDenied, match=expected_error):
                await runner.run()
            assert not analysis.windows
        else:
            assert (await runner.run())["status"] == "success"
            (window,) = analysis.windows
            (observation,) = window.observations
            assert observation.graph_node_id == "one"
            assert observation.observation_type == "Trial"
            assert observation.observed_at == now
            assert observation.scalar_values == {
                "confidence": 0.95,
                "signal": 1.5,
            }


@pytest.mark.anyio
@pytest.mark.parametrize("authorized_read", [False, True])
@pytest.mark.parametrize("target", ["entity:one", "other"])
async def test_causal_cache_denial_performs_no_unauthorized_database_io(
    authorized_read: bool,
    target: str,
) -> None:
    """Checks that denial precedes the respective cache read or write."""
    client = _Client()
    runner = _causal_runner(client)
    spec = build_slice_spec_from_step_params(
        {"target": target, "k_min": 0, "k_max": 0}
    )
    if authorized_read:
        with (
            patch(
                "galadril_vision.causal.runner.active_gol_lease",
                return_value=_LEASE,
            ),
            pytest.raises(GolDenied),
        ):
            await runner.run(spec=spec)
    else:
        with (
            pytest.raises(GolDenied),
            patch(
                "galadril_vision.causal.runner.active_gol_lease",
                return_value=None,
            ),
        ):
            await runner.run(spec=spec)

    collected = authorized_read and target == "entity:one"
    assert client.connection.statements == 2 * int(collected)
    if collected:
        assert "FROM entity_states" in client.connection.calls[0][0]
        assert "SELECT result_summary" in client.connection.calls[1][0]
    assert all(
        "INSERT INTO causal_runs" not in query
        for query, _ in client.connection.calls
    )


@asynccontextmanager
async def _unit_scope(**_kwargs: object) -> AsyncGenerator[str]:
    """Supplies a unit transport scope without claiming an authorization decision."""
    yield "unit-receipt"


@asynccontextmanager
async def _unit_effects(
    effects: Sequence[GolEffect], *, tenant_id: str | None = None
) -> AsyncGenerator[tuple[str | None, ...]]:
    assert tenant_id == "tenant-a"
    yield tuple("unit-receipt" for _ in effects)


def _unit_state_effect(
    *, tenant_id: str, derived: bool = False, **kwargs: object
) -> GolEffect:
    assert tenant_id == "tenant-a"
    target = "test::CausalLink" if derived else "test::CausalRun"
    return GolEffect.model_validate({**kwargs, "target": target})


@pytest.fixture
def admitted_sql_transport() -> Iterator[None]:
    """Supply permits for tests that exercise the PostgreSQL boundary."""
    with (
        patch(
            "galadril_vision.causal.runner.protected_gol_state_effect",
            new=_unit_scope,
        ),
        patch(
            "galadril_vision.causal.runner.active_gol_lease",
            return_value=_LEASE,
        ),
        patch(
            "galadril_vision.causal.runner.scoped_instance_id", side_effect=str
        ),
        patch(
            "galadril_vision.causal.runner.make_gol_state_effect",
            new=_unit_state_effect,
        ),
        patch(
            "galadril_vision.causal.runner.protected_gol_effects",
            new=_unit_effects,
        ),
        patch(
            "galadril_vision.connectors.postgres.graph.scoped_instance_id",
            side_effect=str,
        ),
        patch(
            "galadril_vision.connectors.postgres.graph.make_gol_state_effect",
            new=_unit_state_effect,
        ),
    ):
        yield


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize("invalid", [float("nan"), float("inf"), -float("inf")])
async def test_nonfinite_edge_cannot_replay_a_null_property(
    invalid: float,
) -> None:
    """A malformed weight must fail before reading or writing a cache row."""
    client = _Client()
    analysis = _ObservationCapture()
    at = datetime(2026, 6, 1, 12, tzinfo=UTC)
    edge: dict[str, JsonValue] = {"timestamp": at.isoformat(), "weight": None}
    runner = _causal_runner(client, k_max=2)
    with (
        patch.object(
            runner,
            "_graph_window",
            return_value=(
                ("one", "two"),
                ("event",),
                ((at, "Trial", {"confidence": 0.9}, "one", "event"),),
                (),
                (),
                (("one", "two", "TRIGGERS", edge),),
            ),
        ),
        patch(
            "galadril_vision.causal.runner.AmarthRouter", return_value=analysis
        ),
    ):
        assert (await runner.run(at=at))["status"] == "success"
        count = client.connection.statements
        edge["weight"] = invalid
        with pytest.raises(GolDenied, match="Causal relationship unavailable"):
            await runner.run(at=at)
        assert client.connection.statements == count
        assert len(analysis.windows) == 1


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_relationship_replay_preserves_multiplicity_without_row_order() -> (
    None
):
    """AGE does not promise a common enumeration order across reads."""
    client = _Client()
    at = datetime(2026, 6, 1, 12, tzinfo=UTC)
    analysis = _ObservationCapture()
    edge = ("one", "two", "TRIGGERS", {"timestamp": at.isoformat()})
    other = ("two", "one", "TRIGGERS", {"timestamp": at.isoformat()})
    runner = _causal_runner(client, k_max=2)
    keys: list[object] = []
    for edges in ((edge, other), (other, edge), (other, edge, edge)):
        with (
            patch.object(
                runner,
                "_graph_window",
                return_value=(
                    ("one", "two"),
                    ("event",),
                    ((at, "Trial", {"confidence": 0.9}, "one", "event"),),
                    (),
                    (),
                    edges,
                ),
            ),
            patch(
                "galadril_vision.causal.runner.AmarthRouter",
                return_value=analysis,
            ),
        ):
            keys.append((await runner.run(at=at))["cache_key"])
    first, reversed_order, duplicate = keys
    assert first == reversed_order
    assert first != duplicate


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_discovery_replay_recollects_the_admitted_window() -> None:
    """Corrections within one lease must displace an earlier signed success."""
    at = datetime(2026, 6, 1, 12, tzinfo=UTC)
    observed = at - timedelta(seconds=1)
    signed: dict[str, JsonValue] = {
        "tenant_id": "tenant-a",
        "entity_id": "one",
        "event_id": "event-one",
        "state_type": "Trial",
        "event_time": observed.isoformat(),
        "confidence": 0.9,
    }
    metadata: dict[str, object] = {
        "gol_state_symbol_key": "test::ObservationState",
        "gol_state_id": "state-one",
        "gol_state_value": signed,
        "gol_state_receipt": "initial-receipt",
    }
    rows: list[tuple[object, ...]] = [
        (observed, "Trial", metadata, "one", "event-one")
    ]
    committed: dict[str, dict[str, JsonValue]] = {}

    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            result = await super().execute(query, parameters)
            if "FROM entity_states" in query:
                return _Cursor(rows)
            if "INSERT INTO causal_runs" in query:
                _, key, _, _, _, status, document = parameters
                assert isinstance(key, str) and isinstance(document, str)
                if status == "success":
                    assert key not in committed
                    committed[key] = _JSON_OBJECT.validate_json(document)
            if "SELECT result_summary" in query:
                key = parameters[1]
                assert isinstance(key, str)
                if key in committed:
                    return Mock(
                        spec=_Cursor,
                        fetchone=AsyncMock(return_value=(committed[key],)),
                    )
            return result

    client = _Client()
    client.connection = Connection()
    analysis = _ObservationCapture()
    edge: dict[str, JsonValue] = {"timestamp": observed.isoformat()}
    graph = _graph_scope((("one", "two", "TRIGGERS", edge),))
    runner = _causal_runner(client, graph=graph, k_max=2)
    with patch(
        "galadril_vision.causal.runner.AmarthRouter", return_value=analysis
    ):
        original = await runner.run(at=at)
        assert original["status"] == "success"
        signed["display_label"] = "excluded from the authorized projection"
        replay = await runner.run(at=at)
        assert replay["reason"] == "cache_hit"
        assert replay["cache_key"] == original["cache_key"]

        signed["confidence"] = 0.3
        metadata["gol_state_receipt"] = "corrected-receipt"
        corrected = await runner.run(at=at)
        assert corrected["status"] == "success"
        assert corrected["cache_key"] != original["cache_key"]
        edge["weight"] = 0.5
        revised = await runner.run(at=at)
        assert revised["status"] == "success"
        assert revised["cache_key"] != corrected["cache_key"]

        before = client.connection.statements
        metadata.pop("gol_state_receipt")
        with pytest.raises(GolDenied, match="Causal evidence unavailable"):
            await runner.run(at=at)
        assert all(
            "causal_runs" not in query
            for query, _ in client.connection.calls[before:]
        )
        rows.clear()
        removed = await runner.run(at=at)
        assert removed["reason"] == "empty_slice"
        removed_key = removed["cache_key"]
        assert isinstance(removed_key, str) and removed_key not in committed

    assert [
        window.observations[0].scalar_values["confidence"]
        for window in analysis.windows
    ] == [0.9, 0.3, 0.3]


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_unsigned_causal_cache_hit_is_never_returned() -> None:
    """A row indexed under the correct tenant and target still needs a receipt."""
    client = _Client()
    with patch.object(
        _Cursor, "fetchone", return_value=({"status": "success"},)
    ):
        with pytest.raises(GolDenied, match="Causal evidence unavailable"):
            await _causal_runner(client).run()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("target", "reason", "statements"),
    [("entity:one", "empty_slice", 5), ("other", "unsupported_target", 3)],
)
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_runner_records_skips_without_starting_analysis(
    target: str, reason: str, statements: int
) -> None:
    client = _Client()
    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=Mock(spec=GraphStore),
        tenant_id="tenant-a",
        spec=build_slice_spec_from_step_params(
            {"target": target, "k_min": 0, "k_max": 0}
        ),
        target_outcome="confidence",
    )

    with (
        patch(
            "galadril_vision.causal.runner.active_gol_lease",
            return_value=_LEASE,
        ),
        patch("galadril_vision.causal.runner.AmarthRouter") as router,
    ):
        result = await runner.run()

    assert result["status"] == "skipped"
    assert result["reason"] == reason
    assert client.connection.statements == statements
    router.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("fails", "target_node", "fenced", "rollback", "over_budget"),
    [
        (False, "one", False, False, False),
        (False, "other", False, False, False),
        (True, "one", False, False, False),
        (False, "one", True, False, False),
        (True, "one", True, False, False),
        (False, "one", True, True, False),
        (False, "one", True, False, True),
    ],
)
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_runner_records_native_outcome(
    fails: bool,
    target_node: str,
    fenced: bool,
    rollback: bool,
    over_budget: bool,
) -> None:

    upsert_link = AsyncMock()
    write_links = AsyncMock()
    graph: GraphStore = Mock(
        spec=GraphStore,
        upsert_causal_link=upsert_link,
        write_causal_links=write_links,
    )
    client = _Client()
    fence: ExecutionFence | None = None
    marker = AsyncMock()
    commits: list[str] = []
    if rollback:

        class FailingCache(_Connection):
            async def execute(
                self, query: str, parameters: tuple[object, ...]
            ) -> _Cursor:
                cursor = await super().execute(query, parameters)
                if "INSERT INTO causal_runs" in query:
                    raise RuntimeError("Cache unavailable")
                return cursor

        client.connection = FailingCache()
    fenced_transactions: list[str] = []
    committed_cache_writes: list[tuple[object, ...]] = []
    if fenced:
        fence = Mock(
            spec=ExecutionFence, tenant_id="tenant-a", record_result=marker
        )

        @asynccontextmanager
        async def tenant_connection(
            tenant_id: str,
            *,
            execution_fence: ExecutionFence | None = None,
            effect_deadline: float | None = None,
        ) -> AsyncGenerator[_Connection]:
            assert tenant_id == "tenant-a"
            if execution_fence is None:
                yield client.connection
                return
            assert execution_fence is fence
            assert effect_deadline is not None
            fenced_transactions.append(tenant_id)
            transaction_start = client.connection.statements
            try:
                yield client.connection
            except RuntimeError:
                commits.append("rolled back")
                raise
            else:
                marker.assert_awaited_once()
                committed_cache_writes.extend(
                    parameters
                    for query, parameters in client.connection.calls[
                        transaction_start:
                    ]
                    if "INSERT INTO causal_runs" in query
                )
                commits.append("committed")

        client.pg = Mock(
            spec=PostgresClient, tenant_connection=tenant_connection
        )
    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=graph,
        tenant_id="tenant-a",
        spec=build_slice_spec_from_step_params({"target": "entity:one"}),
        target_outcome="confidence",
    )

    async def graph_window(
        spec: CausalSliceSpec, entity_id: str, start: datetime, end: datetime
    ) -> tuple[object, ...]:
        assert spec.k_max == 2
        assert start < end
        states = ((end, "State", {"confidence": 0.9}, entity_id, "event"),)
        return (entity_id,), ("event",), states, (), (), ()

    link = CausalLink(
        source_feature="private-source::signal",
        target_feature="target",
        confidence_score=0.9,
        time_lag_seconds=1.0,
        lag_steps=1,
        effect_size=2.0,
        stability=0.95,
        method="granger",
        source_node_ids=("one",),
        target_node_ids=(target_node,),
        q_value=0.05,
        supports_counterfactual=True,
    )
    effect = SimpleNamespace(
        treatment="private-source::signal",
        outcome="target",
        ate=2.5,
        refutation_passed=True,
    )
    links = (
        tuple(
            link.model_copy(
                update={"source_feature": f"private-source::signal-{index}"}
            )
            for index in range(64)
        )
        if over_budget
        else (link,)
    )
    analyze = Mock(
        return_value={
            "causal_links": links,
            "causal_effects": (effect,),
            "metadata": {
                "samples_processed": 1,
                "counterfactual_ready": fenced,
            },
        },
        side_effect=ValueError("private native detail") if fails else None,
    )

    @asynccontextmanager
    async def protected(
        effects: Sequence[GolEffect], *, tenant_id: str | None = None
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        if fenced:
            assert fenced_transactions == ["tenant-a"]
        try:
            async with _unit_effects(effects, tenant_id=tenant_id) as receipts:
                yield receipts
        finally:
            if fenced:
                assert commits == ["rolled back" if rollback else "committed"]

    with (
        patch(
            "galadril_vision.causal.runner.protected_gol_effects", new=protected
        ),
        patch.object(runner, "_graph_window", side_effect=graph_window),
        patch(
            "galadril_vision.causal.runner.active_gol_lease",
            return_value=_LEASE,
        ),
        patch(
            "galadril_vision.causal.runner.AmarthRouter",
            return_value=SimpleNamespace(analyze_observation_window=analyze),
        ),
    ):
        occurred_at = datetime(2026, 6, 1, 12, tzinfo=UTC) if fenced else None
        if over_budget:
            with pytest.raises(GolDenied, match="Gateway batch limit"):
                await runner.run(at=occurred_at, execution_fence=fence)
        elif rollback:
            with pytest.raises(RuntimeError, match="Cache unavailable"):
                await runner.run(at=occurred_at, execution_fence=fence)
        elif fails:
            with pytest.raises(
                CausalJobError, match="Causal analysis unavailable"
            ):
                await runner.run(at=occurred_at, execution_fence=fence)
        else:
            output = await runner.run(at=occurred_at, execution_fence=fence)
            assert output["status"] == "success"

    analyze.assert_called_once()
    if rollback or over_budget:
        if over_budget:
            assert fenced_transactions == commits == []
        else:
            assert commits == ["rolled back"]
        write_links.assert_not_awaited()
        upsert_link.assert_not_awaited()
        marker.assert_not_awaited()
        attempts = [
            query
            for query, _ in client.connection.calls
            if "INSERT INTO causal_runs" in query
        ]
        assert len(attempts) == int(rollback)
        assert committed_cache_writes == []
        return
    (write,) = (
        parameters
        for query, parameters in client.connection.calls
        if "INSERT INTO causal_runs" in query
    )
    tenant, cache_key, target, _, _, status, stored = write
    assert tenant == "tenant-a"
    assert target == "entity:one"
    assert isinstance(stored, str)
    recorded = _JSON_OBJECT.validate_json(stored)
    assert recorded["gol_receipt"] == "unit-receipt"
    value = recorded["gol_value"]
    assert isinstance(value, dict)
    assert "private-source" not in str(value)
    assert "root_estimates" not in value

    if fenced:
        assert commits == ["committed"]
        assert committed_cache_writes == [write]
        marker.assert_awaited_once_with(
            client.connection, {"status": status, "cache_key": cache_key}
        )
        upsert_link.assert_not_awaited()
    else:
        write_links.assert_not_awaited()

    if fails:
        upsert_link.assert_not_awaited()
        write_links.assert_not_awaited()
        assert status == "failed"
        assert value["error"] == "causal_analysis_failed"
        assert "private native detail" not in str(value)
    else:
        write_links.assert_not_awaited()
        upsert_link.assert_not_awaited()
        assert value["validated_effects"] == "0"
        assert "average_treatment_effect" not in value
        assert status == "success"
        assert value["effect_sizes"] == ([2.0] if target_node == "one" else [])
        assert value["p_values"] == ([None] if target_node == "one" else [])
        assert value["q_values"] == ([0.05] if target_node == "one" else [])
        assert value["counterfactual_ready"] is False
        assert value["counterfactual_flags"] == (
            [False] if target_node == "one" else []
        )
        assert value["causal_links"] == "1"
        assert value["persisted_edges"] == "0"


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_multi_window_projection_preserves_only_descriptive_support() -> (
    None
):
    """The closed GOL link schema cannot carry the local evidence records."""
    start = datetime(2026, 9, 30, tzinfo=UTC)
    link = CausalLink(
        source_feature="signal",
        target_feature="target",
        target_node_ids=("one",),
        lag_steps=1,
        time_lag_seconds=1.0,
        effect_size=0.4,
        method="tigramite.pcmci",
        confidence_score=0.5,
        stability=0.5,
        score_kind="window_support_fraction",
        window_evidence=(
            WindowEvidence(
                first_sample=start,
                last_sample=start + timedelta(seconds=29),
                samples=30,
                supported=True,
                lag_steps=1,
                p_value=0.01,
                q_value=0.03,
            ),
            WindowEvidence(
                first_sample=start + timedelta(seconds=30),
                last_sample=start + timedelta(seconds=59),
                samples=30,
                supported=False,
            ),
        ),
    )
    client = _Client()
    upsert = AsyncMock()
    graph = Mock(spec=GraphStore, upsert_causal_link=upsert)
    runner = _causal_runner(client, graph=graph, k_max=2)
    spec = build_slice_spec_from_step_params(
        {"target": "entity:one", "lookback": "1m", "bucket": "1s", "k_max": 2}
    )
    states = ((start, "State", {"confidence": 0.9}, "one", "event"),)
    window = (("one",), ("event",), states, (), (), ())
    analysis = {
        "causal_links": [link],
        "causal_effects": [],
        "metadata": {"samples_processed": 60},
    }
    with (
        patch.object(runner, "_graph_window", return_value=window),
        patch("galadril_vision.causal.runner._analyze", return_value=analysis),
    ):
        result = await runner.run(spec=spec, at=start + timedelta(minutes=1))
    assert result["status"] == "success"
    upsert.assert_not_awaited()
    (summary,) = (
        params[-1]
        for query, params in client.connection.calls
        if "INSERT INTO causal_runs" in query
    )
    assert isinstance(summary, str)
    value = _JSON_OBJECT.validate_json(summary)["gol_value"]
    assert isinstance(value, dict)
    assert value["confidence_scores"] == value["stabilities"] == [0.5]
    assert value["p_values"] == value["q_values"] == [None]
    assert value["persisted_edges"] == "0"
    assert "window_evidence" not in value


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize("feedback", [False, True])
async def test_vision_persists_delayed_feedback_as_descriptive_only(
    feedback: bool,
) -> None:
    """Distinguish a periodic delay from explicitly injected feedback."""
    client = _Client()
    upsert = AsyncMock()
    graph = Mock(spec=GraphStore, upsert_causal_link=upsert)
    runner = _causal_runner(client, graph=graph, k_max=2)
    spec = build_slice_spec_from_step_params(
        {"target": "entity:one", "lookback": "30m", "bucket": "1s", "k_max": 2}
    )
    start = datetime(2026, 9, 30, tzinfo=UTC)
    if feedback:
        noise = Random(486)
        signal = outcome = 0.0
        samples: list[tuple[float, float]] = []
        for _ in range(300):
            signal, outcome = (
                0.7 * outcome + noise.gauss(0, 1),
                -0.75 * signal + noise.gauss(0, 1),
            )
            samples.append((signal, outcome))
    else:
        samples = [
            (((i * 7) % 13 + 1) / 14, (((i - 1) * 7) % 13 + 1) / 14)
            for i in range(30)
        ]
    rows = tuple(
        (
            start + timedelta(seconds=index + 10),
            "State",
            {"signal": signal, "confidence": outcome},
            "one",
            f"event-{index}",
        )
        for index, (signal, outcome) in enumerate(samples)
    )
    window = (("one",), tuple(row[4] for row in rows), rows, (), (), ())
    found: list[CausalLink] = []
    analyze = AmarthRouter.analyze_observation_window

    def observe(
        router: AmarthRouter,
        observations: ObservationWindow,
        outcome: str,
        *,
        analysis_window_size: str | None,
    ) -> AnalysisResult:
        report = analyze(
            router,
            observations,
            outcome,
            analysis_window_size=analysis_window_size,
        )
        found.extend(report["causal_links"])
        return report

    with (
        patch.object(runner, "_graph_window", return_value=window),
        patch.object(AmarthRouter, "analyze_observation_window", new=observe),
        patch("amarth.router.DowhyEstimator") as estimator,
    ):
        result = await runner.run(
            spec=spec,
            at=start + timedelta(minutes=30),
            window_size="30m",
            target_outcome="State.confidence",
        )

    assert result["status"] == "success"
    estimator.assert_not_called()
    expected = {("State.signal", "State.confidence")}
    if feedback:
        expected.add(("State.confidence", "State.signal"))
    upsert.assert_not_awaited()
    assert {
        (link.source_feature, link.target_feature) for link in found
    } == expected
    for link in found:
        assert link.method == "tigramite.pcmci"
        assert link.score_kind == "window_support_fraction"
        assert link.window_evidence
        assert link.time_lag_seconds == 1
        assert link.supports_counterfactual is False
    (summary,) = (
        params[-1]
        for query, params in client.connection.calls
        if "INSERT INTO causal_runs" in query
    )
    assert isinstance(summary, str)
    value = _JSON_OBJECT.validate_json(summary)["gol_value"]
    assert isinstance(value, dict)
    assert value["validated_effects"] == "0"
    assert value["counterfactual_ready"] is False
    assert value["counterfactual_flags"] == [False] * len(expected)
    assert value["persisted_edges"] == "0"
    assert value["causal_links"] == str(len(expected))
    assert value["confidence_scores"] == value["stabilities"]


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_temporal_abstention_does_not_cache_a_negative_result() -> None:
    """A missing grid cannot be recorded as a successful independence test."""
    client = _Client()
    runner = _causal_runner(client, k_max=2)
    start = datetime(2026, 9, 30, tzinfo=UTC)
    rows = tuple(
        (
            start + timedelta(seconds=i * 2),
            "State",
            {"signal": i, "confidence": i * 0.1},
            "one",
            f"event-{i}",
        )
        for i in range(30)
    )
    window = (("one",), tuple(row[4] for row in rows), rows, (), (), ())
    spec = build_slice_spec_from_step_params(
        {"target": "entity:one", "lookback": "30m", "bucket": "1s", "k_max": 2}
    )
    with patch.object(runner, "_graph_window", return_value=window):
        response = await runner.run(
            spec=spec,
            at=start + timedelta(minutes=30),
            target_outcome="State.confidence",
        )
    assert response["status"] == "skipped"
    assert response["reason"] == "insufficient_temporal_support"
    assert [
        args[-2]
        for query, args in client.connection.calls
        if "INSERT INTO causal_runs" in query
    ] == ["skipped"]


def _cache_revision(payload: dict[str, object]) -> str:
    """Expose the evidence generation used for the real cache lookup."""
    if payload["k_max"] == 0:
        assert "graph_selection" not in payload
    else:
        assert payload["graph_selection"] == "event-cut/v1"
        assert payload["entity_scope_size"] == 1
        assert payload["event_scope_size"] == 256
        assert payload["relationship_count"] == 0
    return f"revision-{payload['v']}"


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_legacy_router_uses_distinct_cache_revision() -> None:
    """A legacy summary without a joint lag witness cannot bypass discovery."""
    client = _Client()

    async def prior_success(
        _pg: PostgresClient, _tenant: str, key: str, _target: str
    ) -> GolEffect | None:
        if key in {f"revision-{version}" for version in range(9, 17)}:
            return Mock(spec=GolEffect)
        return None

    with (
        patch(
            "galadril_vision.causal.runner._make_cache_key", new=_cache_revision
        ),
        patch(
            "galadril_vision.causal.runner._successful_run", new=prior_success
        ),
    ):
        result = await _causal_runner(client).run()
    assert result["reason"] == "empty_slice"
    assert result["cache_key"] == "revision-19"


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize("year", [1969, 2026, 2300, 2600])
async def test_causal_cutoff_never_rounds_up_by_one_microsecond(
    year: int,
) -> None:
    """The last microsecond belongs to the preceding bucket even far from epoch."""
    boundary = datetime(year, 1, 1, tzinfo=UTC)
    at = boundary - timedelta(microseconds=1)

    def report_end(payload: dict[str, object]) -> str:
        return str(payload["window_end"])

    with patch("galadril_vision.causal.runner._make_cache_key", new=report_end):
        run = await _causal_runner(_Client()).run(at=at)
    assert run["cache_key"] == (boundary - timedelta(seconds=1)).isoformat()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize(
    "at",
    [
        datetime.min.replace(tzinfo=UTC),
        datetime.max.replace(tzinfo=timezone(-timedelta(hours=1))),
    ],
)
async def test_unrepresentable_causal_window_stops_before_io(
    at: datetime,
) -> None:
    """Out-of-range UTC instants and lookbacks fail before consulting storage."""
    client = _Client()
    with pytest.raises(CausalJobError, match="UTC range"):
        await _causal_runner(client).run(at=at)
    assert client.connection.statements == 0


@pytest.mark.anyio
async def test_causal_admission_rejects_unpinned_or_foreign_occurrences() -> (
    None
):
    """A worker cannot substitute its local clock for the authorized occurrence."""
    client = _Client()
    runner = _causal_runner(client)
    with pytest.raises(ExecutionFenceLost):
        await runner.run(
            execution_fence=Mock(spec=ExecutionFence, tenant_id="tenant-a")
        )
    with pytest.raises(ExecutionFenceLost):
        await runner.run(
            at=datetime(2026, 1, 1, tzinfo=UTC),
            execution_fence=Mock(spec=ExecutionFence, tenant_id="tenant-b"),
        )
    with pytest.raises(CausalJobError, match="UTC offset"):
        await runner.run(at=datetime(2026, 1, 1))
    with (
        patch(
            "galadril_vision.causal.runner.active_gol_lease", return_value=None
        ),
        pytest.raises(GolDenied, match="admitted generation"),
    ):
        await runner.run()
    assert client.connection.statements == 0


@pytest.mark.anyio
async def test_causal_runner_rejects_another_tenants_admission_before_io() -> (
    None
):
    client = _Client()
    foreign_lease = _LEASE.model_copy(update={"tenant_id": "tenant-b"})
    with (
        patch(
            "galadril_vision.causal.runner.active_gol_lease",
            return_value=foreign_lease,
        ),
        patch("galadril_vision.causal.runner.AmarthRouter") as analyze,
        pytest.raises(GolDenied, match="admission tenant"),
    ):
        await _causal_runner(client).run()

    assert client.connection.statements == 0
    analyze.assert_not_called()


@pytest.mark.anyio
async def test_causal_runner_rejects_incomplete_configuration_without_io() -> (
    None
):
    client = _Client()
    runner = AmarthCausalRunner(client.pg, _graph_scope(), "tenant-a")
    with pytest.raises(CausalJobError, match="configuration"):
        await runner.run()

    assert client.connection.statements == 0


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize(
    "signed_scope", ["exact", "failed", "other_key", "other_target"]
)
async def test_causal_replay_uses_only_admitted_cache_scope(
    signed_scope: str,
) -> None:
    class CacheConnection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            result = await super().execute(query, parameters)
            if "SELECT result_summary" not in query:
                return result
            tenant, key, target = parameters
            assert tenant == "tenant-a"
            assert isinstance(key, str)
            assert target == "entity:one"

            class Cursor(_Cursor):
                async def fetchone(self) -> tuple[dict[str, object]]:
                    return (
                        {
                            "gol_id": "cache-entry",
                            "gol_symbol_key": "test::CausalRun",
                            "gol_receipt": "signed-cache",
                            "gol_value": {
                                "cache_key": "other"
                                if signed_scope == "other_key"
                                else key,
                                "target": "entity:other"
                                if signed_scope == "other_target"
                                else target,
                                "status": "failed"
                                if signed_scope == "failed"
                                else "success",
                            },
                        },
                    )

            return Cursor()

    client = _Client()
    client.connection = CacheConnection()
    with patch("galadril_vision.causal.runner.AmarthRouter") as analysis:
        if signed_scope == "exact":
            result = await _causal_runner(client).run()
            assert result["status"] == "skipped"
            assert result["reason"] == "cache_hit"
            assert result["cache_key"] == client.connection.calls[1][1][1]
        elif signed_scope == "failed":
            result = await _causal_runner(client).run()
            assert result["status"] == "skipped"
            assert result["reason"] == "empty_slice"
        else:
            with pytest.raises(GolDenied, match="cache scope changed"):
                await _causal_runner(client).run()

    assert "FROM entity_states" in client.connection.calls[0][0]
    assert "SELECT result_summary" in client.connection.calls[1][0]
    assert client.connection.statements == (
        5 if signed_scope == "failed" else 2
    )
    analysis.assert_not_called()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize("budget", ["state", "event"])
async def test_causal_root_evidence_enforces_the_requested_budget(
    budget: str,
) -> None:
    observed = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    rows: list[tuple[object, ...]] = [
        (
            observed,
            "Trial",
            {
                "gol_state_symbol_key": "test::ObservationState",
                "gol_state_id": event,
                "gol_state_receipt": "signed-provenance",
                "gol_state_value": {
                    "tenant_id": "tenant-a",
                    "entity_id": "one",
                    "event_id": event,
                    "state_type": "Trial",
                    "event_time": observed.isoformat(),
                },
            },
            "one",
            event,
        )
        for event in ("event-one", "event-two")
    ]

    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            await super().execute(query, parameters)
            if "FROM entity_states" in query:
                assert parameters[-1] == (2 if budget == "state" else 3)
                return _Cursor(rows)
            return _Cursor()

    client = _Client()
    client.connection = Connection()
    spec = build_slice_spec_from_step_params(
        {
            "target": "entity:one",
            "k_min": 0,
            "k_max": 0,
            "max_states": 1 if budget == "state" else 2,
            "max_events": 1,
        }
    )
    message = "evidence exceeds" if budget == "state" else "event scope exceeds"
    with (
        patch("galadril_vision.causal.runner.AmarthRouter") as analysis,
        pytest.raises(GolDenied, match=message),
    ):
        await _causal_runner(client).run(spec=spec)

    assert client.connection.statements == 1
    assert "FROM entity_states" in client.connection.calls[0][0]
    analysis.assert_not_called()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_causal_graph_failure_joins_pending_evidence_reads() -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    joined = asyncio.Event()

    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            if "FROM entity_states" in query:
                started.set()
                try:
                    await release.wait()
                finally:
                    joined.set()
            return await super().execute(query, parameters)

    async def deny_relationships(**_kwargs: object) -> Never:
        await started.wait()
        raise GolDenied("Relationship evidence denied")

    client = _Client()
    client.connection = Connection()
    graph: GraphStore = Mock(
        spec=GraphStore,
        get_entity_k_hop_neighbors=AsyncMock(return_value=["two"]),
        get_event_ids_for_entities=AsyncMock(return_value=["event-one"]),
        get_relationship_observations=AsyncMock(side_effect=deny_relationships),
    )
    runner = _causal_runner(client, graph=graph, k_max=2)
    try:
        with (
            patch("galadril_vision.causal.runner.AmarthRouter") as analyze,
            pytest.raises(GolDenied, match="Relationship evidence denied"),
        ):
            await asyncio.wait_for(runner.run(), timeout=2)

        assert joined.is_set()
        analyze.assert_not_called()
        assert all(
            "INSERT INTO causal_runs" not in query
            for query, _ in client.connection.calls
        )
    finally:
        release.set()


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize("native_failure", [False, True])
async def test_cancelled_analysis_drains_native_work_before_releasing_admission(
    native_failure: bool,
) -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    finished = Event()
    release = Event()
    client = _Client()
    runner = _causal_runner(client, k_max=2)

    async def graph_window(
        _spec: CausalSliceSpec, entity_id: str, start: datetime, _end: datetime
    ) -> tuple[object, ...]:
        states = ((start, "Trial", {"confidence": 0.9}, entity_id, "event"),)
        return (entity_id,), ("event",), states, (), (), ()

    def analyze(
        _window: ObservationWindow, _outcome: str, **_kwargs: object
    ) -> dict[str, object]:
        loop.call_soon_threadsafe(started.set)
        try:
            assert release.wait(timeout=5)
            if native_failure:
                raise RuntimeError("private native detail")
            return {
                "causal_links": [],
                "causal_effects": [],
                "metadata": {
                    "samples_processed": 1,
                    "counterfactual_ready": False,
                },
            }
        finally:
            finished.set()

    with (
        patch.object(runner, "_graph_window", side_effect=graph_window),
        patch(
            "galadril_vision.causal.runner.AmarthRouter",
            return_value=SimpleNamespace(analyze_observation_window=analyze),
        ),
    ):
        task = asyncio.create_task(runner.run())
        try:
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            assert not finished.is_set()
        finally:
            release.set()

        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)

    assert finished.is_set()
    assert client.connection.statements == 1


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_repeated_cancellation_does_not_interrupt_evidence_cleanup() -> (
    None
):
    reading = asyncio.Event()
    cleaning = asyncio.Event()
    release = asyncio.Event()
    completed = asyncio.Event()

    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            if "FROM entity_states" in query:
                reading.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cleaning.set()
                    await release.wait()
                    completed.set()
            return await super().execute(query, parameters)

    client = _Client()
    client.connection = Connection()
    task = asyncio.create_task(
        _causal_runner(client, graph=_graph_scope(), k_max=2).run()
    )

    try:
        await asyncio.wait_for(reading.wait(), timeout=2)
        task.cancel()
        await asyncio.wait_for(cleaning.wait(), timeout=2)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
    finally:
        release.set()

    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=2)

    assert completed.is_set()
    assert all(
        "INSERT INTO causal_runs" not in query
        for query, _ in client.connection.calls
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_malformed_relational_state_is_rejected_before_authorization() -> (
    None
):
    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            await super().execute(query, parameters)
            if "FROM entity_states" in query:
                return _Cursor(
                    [("unexpected timestamp", "Trial", {}, "one", "event")]
                )
            return _Cursor()

    client = _Client()
    client.connection = Connection()
    with (
        patch(
            "galadril_vision.causal.runner.protected_gol_effects"
        ) as authorize,
        patch("galadril_vision.causal.runner.AmarthRouter") as analyze,
        pytest.raises(GolDenied, match="state rows unavailable"),
    ):
        await _causal_runner(client).run()

    authorize.assert_not_called()
    analyze.assert_not_called()
    assert client.connection.statements == 1
    assert "FROM entity_states" in client.connection.calls[0][0]


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_fenced_skip_persists_exact_result_in_one_authorized_transaction() -> (
    None
):
    """Use the trigger time and persist cache plus replay data under one lease."""
    client = _Client()
    record_result = AsyncMock()
    fence: ExecutionFence = Mock(
        spec=ExecutionFence, tenant_id="tenant-a", record_result=record_result
    )
    transaction_events: list[str] = []

    @asynccontextmanager
    async def tenant_connection(
        tenant_id: str,
        *,
        execution_fence: object | None = None,
        effect_deadline: float | None = None,
    ) -> AsyncGenerator[_Connection]:
        assert tenant_id == "tenant-a"
        if execution_fence is None:
            yield client.connection
            return
        assert execution_fence is fence
        assert effect_deadline is not None
        transaction_events.append("fence")
        yield client.connection
        record_result.assert_awaited_once()
        transaction_events.append("commit")

    client.pg = Mock(spec=PostgresClient, tenant_connection=tenant_connection)
    runner = _causal_runner(client)
    scheduled_at = datetime(2026, 6, 1, 12, 0, 0, 123, tzinfo=UTC)
    result = await runner.run(at=scheduled_at, execution_fence=fence)

    assert result["status"] == "skipped"
    assert result["reason"] == "empty_slice"
    assert transaction_events == ["fence", "commit"]
    record_result.assert_awaited_once_with(client.connection, result)
    (write,) = (
        parameters
        for query, parameters in client.connection.calls
        if "INSERT INTO causal_runs" in query
    )
    assert write[4] == datetime(2026, 6, 1, 12, tzinfo=UTC)


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize(
    ("analysis_fails", "revoked", "outside_writer"),
    [
        (False, False, False),
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ],
)
async def test_lost_causal_cache_race_rolls_back_before_reusing_signed_success(
    analysis_fails: bool, revoked: bool, outside_writer: bool
) -> None:
    """A competing winner keeps its graph and requires fresh read authority."""
    transactions: list[str] = []
    read_permits: list[GolEffect] = []
    write_permits: list[GolEffect] = []
    completions: list[bool] = []
    poisoned = False
    key_held = False
    lock_acquisitions = 0
    active_permit: str | None = None
    gateway = GatewayGolClient("http://gateway")
    request = GolRequest(
        tenantId="tenant-a",
        pipelineId="pipeline",
        pipelineRevisionId="revision",
        blockId="causal",
        sourceObjectId="raw:tenant-a/fixture",
    )
    graph_write = AsyncMock()
    marker = AsyncMock()
    fence: ExecutionFence = Mock(
        spec=ExecutionFence, tenant_id="tenant-a", record_result=marker
    )
    client = _Client()
    winning_key: str | None = None

    class Connection(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            nonlocal key_held, lock_acquisitions, winning_key
            result = await super().execute(query, parameters)
            if "pg_advisory_xact_lock(" in query:
                assert not key_held
                assert not completions
                key_held = True
                lock_acquisitions += 1
            if "SELECT EXISTS" in query:
                assert key_held
                key = parameters[1]
                assert isinstance(key, str)
                winning_key = key
                return Mock(
                    spec=_Cursor,
                    fetchone=AsyncMock(return_value=(not outside_writer,)),
                )
            if "INSERT INTO causal_runs" in query:
                key = parameters[1]
                assert isinstance(key, str)
                winning_key = key
                if "WHERE causal_runs.status <> 'success'" in query:
                    return _Cursor(rowcount=0)
            if "FROM causal_runs" in query and winning_key is not None:
                assert transactions == ["rollback"]
                signed = {
                    "gol_symbol_key": "test::CausalRun",
                    "gol_id": "winner",
                    "gol_receipt": "winner-receipt",
                    "gol_value": {
                        "cache_key": winning_key,
                        "target": "entity:one",
                        "status": "success",
                    },
                }
                return Mock(
                    spec=_Cursor, fetchone=AsyncMock(return_value=(signed,))
                )
            return result

    client.connection = Connection()

    @asynccontextmanager
    async def tenant_connection(
        tenant_id: str,
        *,
        execution_fence: ExecutionFence | None = None,
        effect_deadline: float | None = None,
    ) -> AsyncGenerator[_Connection]:
        nonlocal key_held
        assert tenant_id == "tenant-a"
        if execution_fence is None:
            yield client.connection
            return
        assert execution_fence is fence
        assert effect_deadline is not None
        try:
            yield client.connection
        except Exception:
            marker.assert_not_awaited()
            transactions.append("rollback")
            raise
        else:
            transactions.append("commit")
        finally:
            key_held = False

    async def post(
        _client: GatewayGolClient, path: str, payload: bytes, *, phase: str
    ) -> bytes:
        nonlocal active_permit, poisoned
        assert path == "/internal/gol/effect"
        wire = _JSON_OBJECT.validate_json(payload)
        assert wire["contextId"] == _LEASE.context_id
        if phase == "finish":
            assert active_permit is not None
            assert wire["completion"] == active_permit
            active_permit = None
            succeeded = wire["succeeded"]
            assert isinstance(succeeded, bool)
            if write_permits:
                assert transactions == ["rollback"]
                assert not key_held
            elif len(read_permits) == 2:
                assert transactions == ["rollback", "commit"]
            completions.append(succeeded)
            poisoned = not succeeded
            return b'{"allowed":true}'

        assert phase == "begin"
        assert active_permit is None
        if poisoned:
            raise GolDenied("Gateway invalidated the failed calculation")
        effects = TypeAdapter(list[GolEffect]).validate_python(wire["effects"])
        for effect in effects:
            if effect.operation == "read":
                assert transactions == ["rollback"]
                assert not key_held
                read_permits.append(effect)
                if revoked and len(read_permits) == 2:
                    raise GolDenied("Causal cache authorization was revoked")
            else:
                write_permits.append(effect)
        active_permit = f"permit-{len(completions)}"
        return json.dumps(
            {
                "allowed": True,
                "permit": active_permit,
                "receipts": [
                    None if effect.operation == "read" else "unit-receipt"
                    for effect in effects
                ],
            }
        ).encode()

    @asynccontextmanager
    async def protected(
        effects: Sequence[GolEffect], *, tenant_id: str | None = None
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        assert tenant_id == "tenant-a"
        async with gateway.protected(
            request, _LEASE, "test-admission", effects=effects
        ) as receipts:
            yield receipts

    client.pg = Mock(spec=PostgresClient, tenant_connection=tenant_connection)
    graph: GraphStore = Mock(spec=GraphStore, write_causal_links=graph_write)
    runner = _causal_runner(client, graph=graph, k_max=2)
    at = datetime(2026, 6, 1, 12, tzinfo=UTC)
    graph_window = (
        ("one",),
        ("event",),
        ((at, "State", {"confidence": 0.9}, "one", "event"),),
        (),
        (),
        (),
    )
    link = CausalLink(
        source_feature="source",
        target_feature="target",
        confidence_score=0.9,
        time_lag_seconds=1.0,
        lag_steps=1,
        effect_size=2.0,
        stability=0.95,
        method="granger",
        source_node_ids=("one",),
        target_node_ids=("one",),
    )
    analyze = Mock(
        return_value={
            "causal_links": (link,),
            "causal_effects": (),
            "metadata": {"samples_processed": 1, "counterfactual_ready": False},
        },
        side_effect=ValueError("native failure") if analysis_fails else None,
    )
    with (
        patch.object(GatewayGolClient, "_post", new=post),
        patch.object(runner, "_graph_window", return_value=graph_window),
        patch(
            "galadril_vision.causal.runner.AmarthRouter",
            return_value=SimpleNamespace(analyze_observation_window=analyze),
        ),
        patch(
            "galadril_vision.causal.runner.protected_gol_effects", new=protected
        ),
    ):
        if outside_writer:
            with pytest.raises(
                GolDenied, match="cache changed during publication"
            ):
                await runner.run(at=at, execution_fence=fence)
            marker.assert_not_awaited()
            assert transactions == ["rollback"]
        elif revoked:
            with pytest.raises(GolDenied, match="authorization was revoked"):
                await runner.run(at=at, execution_fence=fence)
            marker.assert_not_awaited()
            assert transactions == ["rollback"]
        else:
            result = await runner.run(at=at, execution_fence=fence)
            assert result == {
                "status": "skipped",
                "cache_key": winning_key,
                "reason": "cache_hit",
            }
            marker.assert_awaited_once_with(client.connection, result)
            assert transactions == ["rollback", "commit"]

    assert lock_acquisitions == 1
    assert not key_held
    graph_write.assert_not_awaited()
    if outside_writer:
        assert [effect.target for effect in write_permits] == [
            "test::CausalRun"
        ]
        assert completions == [False]
        assert poisoned
        assert read_permits == []
        return
    assert not write_permits
    assert completions == ([True] if revoked else [True, True])
    assert not poisoned
    assert len(read_permits) == 2
    assert all(effect.receipt == "winner-receipt" for effect in read_permits)


_PARTITION_INPUT = {
    "pipeline": "source",
    "step": "estimate",
    "revision": "b" * 40,
    "run_id": "c" * 64,
    "node": "d" * 32,
    "alias": "forecast",
    "tick_unit": "s",
}


def _partition_report() -> dict[str, object]:
    return {
        **{
            k: _PARTITION_INPUT[k]
            for k in ("pipeline", "revision", "step", "run_id")
        },
        "observed_ms": 1000,
        "event_id": "event",
        "nodes": [
            {
                "key": "d" * 32,
                "estimate": {
                    "values": {
                        "level": 1.5,
                        "detail": {
                            "fields": {"values": [7, 8], "name": "category"}
                        },
                        "trend": {
                            "origin": 1,
                            "step": 1,
                            "point": [3, 4, 99],
                            "quantiles": [
                                {"probability": 0.5, "values": [2, 3, 101]}
                            ],
                        },
                    }
                },
            },
        ],
    }


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_partition_forecast_rejects_excessive_dense_grid() -> None:
    client = _Client()
    spec = build_slice_spec_from_step_params(
        {"partition_input": _PARTITION_INPUT, "lookback": "60d", "bucket": "1s"}
    )
    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=Mock(spec=GraphStore),
        tenant_id="tenant-a",
        spec=spec,
        target_outcome="forecast.trend",
    )
    with (
        patch(
            "galadril_vision.causal.runner.read_partition_result",
            return_value=_partition_report(),
        ),
        pytest.raises(GolDenied, match="dense grid"),
    ):
        await runner.run(at=datetime.fromtimestamp(3, UTC))
    assert client.connection.statements == 0


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize("with_entity", [False, True])
async def test_partition_forecast_reaches_amarth_and_rechecks_before_cache(
    with_entity: bool,
) -> None:
    from amarth.observations import prepare_observation_window

    client = _Client()
    spec = build_slice_spec_from_step_params(
        {
            "partition_input": _PARTITION_INPUT,
            "bucket": "1s",
            "lookback": "3s",
            "target": "entity:e" if with_entity else None,
        }
    )
    assert spec.target == ("entity:e" if with_entity else "partition:forecast")
    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=Mock(spec=GraphStore),
        tenant_id="tenant-a",
        spec=spec,
        target_outcome="forecast.trend",
    )
    windows: list[ObservationWindow] = []

    def analyze(
        window: ObservationWindow, *_args: object, **_kwargs: object
    ) -> dict[str, object]:
        windows.append(window)
        return {
            "causal_links": (),
            "causal_effects": (),
            "metadata": {"counterfactual_ready": False},
        }

    at = datetime.fromtimestamp(3, UTC)
    graph_window = AsyncMock(
        return_value=(
            ("e",),
            ("obs",),
            ((at, "observed", {"measure": 5}, "e", "obs"),),
            (),
            (),
            (),
        )
    )
    with (
        patch.object(runner, "_graph_window", graph_window),
        patch(
            "galadril_vision.causal.runner.read_partition_result",
            side_effect=[_partition_report(), GolDenied("revoked")],
        ),
        patch(
            "galadril_vision.causal.runner.AmarthRouter",
            return_value=SimpleNamespace(analyze_observation_window=analyze),
        ),
    ):
        result = await runner.run(at=at)
        assert result["status"] == "success"
        before = client.connection.statements
        with pytest.raises(GolDenied, match="revoked"):
            await runner.run(at=at)
        assert client.connection.statements == before
    (window,) = windows
    assert graph_window.await_count == int(with_entity)
    forecasts = tuple(
        ob for ob in window.observations if ob.observation_type == "forecast"
    )
    assert [ob.observed_at.timestamp() for ob in forecasts] == [
        1,
        2,
        3,
    ]
    assert [ob.scalar_values.get("trend") for ob in forecasts] == [
        None,
        3,
        4,
    ]
    assert forecasts[0].embeddings == {"detail.values": (7.0, 8.0)}
    assert forecasts[1].scalar_values["trend.q0.5"] == 2
    prepared = prepare_observation_window(window)
    assert prepared.feature_node_ids["forecast"] == ("event",)
    if with_entity:
        assert prepared.feature_node_ids["observed"] == ("e",)


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize(
    "key", ["pipeline", "revision", "step", "run_id", "nodes", "observed_ms"]
)
async def test_stale_partition_input_never_reaches_cache(key: str) -> None:
    client = _Client()
    spec = build_slice_spec_from_step_params(
        {"partition_input": _PARTITION_INPUT}
    )
    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=Mock(spec=GraphStore),
        tenant_id="tenant-a",
        spec=spec,
        target_outcome="forecast.level",
    )
    with (
        patch(
            "galadril_vision.causal.runner.read_partition_result",
            return_value={**_partition_report(), key: "wrong"},
        ),
        pytest.raises(GolDenied),
    ):
        await runner.run()
    assert client.connection.statements == 0


def test_admitted_measurements_require_single_rows_and_exact_numbers() -> None:
    """A signed sample contributes one scalar row per run, with no synthetic times."""
    from galadril_vision.causal.partition import PartitionInput, project_result

    measurement = {"table": "summary", "columns": ["total", "rate"]}
    source = PartitionInput.model_validate(
        {
            **_PARTITION_INPUT,
            "measurement": measurement,
            "previous_runs": ["e" * 64],
        }
    )
    start, end = datetime.fromtimestamp(0, UTC), datetime.fromtimestamp(3, UTC)
    old: dict[str, object] = {
        **_partition_report(),
        "run_id": "e" * 64,
        "event_id": "first",
        "nodes": [{"key": "d" * 32, "estimate": {"values": {"value": 3.0}}}],
        "discovery": {
            "series": "window",
            "findings": [{"node": "d" * 32, "key": "f" * 32}],
        },
        "tables": {"summary": [{"total": 7, "rate": 0.4, "extra": "x"}]},
    }
    new: dict[str, object] = {
        **old,
        "run_id": "c" * 64,
        "event_id": "last",
        "observed_ms": 2000,
        "tables": {"summary": [{"total": 4, "rate": 0.25}]},
        "previous": [old],
    }
    rows = project_result(source, new, start, end)
    assert [row.graph_node_id for row in rows] == ["first", "last"]
    assert [row.scalar_values for row in rows] == [
        {"total": 7.0, "rate": 0.4},
        {"total": 4.0, "rate": 0.25},
    ]
    for invalid in [
        [],
        [{"total": 0}],
        [{"total": 2, "rate": 1}] * 2,
        [{"total": True, "rate": 1.0}],
        [{"total": 9007199254740993, "rate": 0.5}],
        [{"total": 1, "rate": "0.4"}],
    ]:
        with pytest.raises(GolDenied):
            project_result(
                source, {**new, "tables": {"summary": invalid}}, start, end
            )
    root = {"key": "b" * 32, "estimate": {"values": {"value": 9.0}}}
    child = {"key": "d" * 32, "estimate": {"values": {"value": 2.0}}}
    local = {
        **old,
        "nodes": [
            root,
            {**child, "tables": {"summary": [{"total": 2, "rate": 0.5}]}},
        ],
    }
    selection = source.model_copy(
        update={"run_id": "e" * 64, "previous_runs": ()}
    )
    (observed,) = project_result(selection, local, start, end)
    assert observed.scalar_values == {"total": 2.0, "rate": 0.5}
    with pytest.raises(GolDenied):
        project_result(selection, {**local, "nodes": [root, child]}, start, end)
    for columns in [[], ["rate", "rate"], ["bad.field"]]:
        with pytest.raises(ValueError):
            PartitionInput.model_validate(
                {
                    **_PARTITION_INPUT,
                    "measurement": {"table": "summary", "columns": columns},
                }
            )


def test_discovery_history_requires_exact_observations_and_identity() -> None:
    """A missing evaluation cannot create a zero, trend or resolution."""
    from galadril_vision.causal.partition import PartitionInput, project_result

    selector = PartitionInput.model_validate(
        {**_PARTITION_INPUT, "previous_runs": ["e" * 64]}
    )
    old: dict[str, object] = {
        **_partition_report(),
        "run_id": "e" * 64,
        "event_id": "first",
        "nodes": [{"key": "d" * 32, "estimate": {"values": {"value": 4.0}}}],
        "discovery": {
            "series": "pressure",
            "findings": [{"key": "f" * 32, "node": "d" * 32}],
        },
    }
    new: dict[str, object] = {
        **old,
        "run_id": "c" * 64,
        "event_id": "last",
        "observed_ms": 2000,
        "nodes": [{"key": "d" * 32, "estimate": {"values": {"value": 1.0}}}],
        "previous": [old],
    }
    start, end = datetime.fromtimestamp(0, UTC), datetime.fromtimestamp(3, UTC)
    observations = project_result(selector, new, start, end)
    assert [row.graph_node_id for row in observations] == ["first", "last"]
    assert [row.scalar_values["value"] for row in observations] == [4.0, 1.0]
    invalid_histories: tuple[list[dict[str, object]], ...] = (
        [],
        [{**old, "observed_ms": 2000}],
        [{**old, "run_id": "b" * 64}],
        [{**old, "discovery": {"series": "pressure", "findings": []}}],
        [{**old, "discovery": {"series": "different", "findings": []}}],
        [{**old, "parent_run": "a" * 64}],
    )
    for invalid in invalid_histories:
        with pytest.raises(GolDenied):
            project_result(selector, {**new, "previous": invalid}, start, end)
    for previous in [["e" * 64] * 2, ["c" * 64], ["bad"]]:
        with pytest.raises(ValueError):
            PartitionInput.model_validate(
                {**_PARTITION_INPUT, "previous_runs": previous}
            )


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize(
    ("times_ms", "lookback"),
    [
        ([0, 31_000], "31s"),
        ([i * 1000 for i in range(3, 32)], "28s"),
        ([*range(31), 31_000], "31s"),
        ([i * 1000 for i in range(32) if i != 16], "31s"),
        ([i * 1000 for i in range(32)], "32s"),
        ([i * 1000 for i in range(31)] + [30_500], "31s"),
    ],
)
async def test_discovery_grid_rejects_imputed_samples_before_cache(
    times_ms: list[int], lookback: str
) -> None:
    """Neither bucket averaging nor padding may create discovery samples."""
    client = _Client()
    ids = [f"{i:064x}" for i in range(len(times_ms))]
    spec = build_slice_spec_from_step_params(
        {
            "partition_input": {
                **_PARTITION_INPUT,
                "run_id": ids[-1],
                "previous_runs": ids[:-1],
            },
            "bucket": "1s",
            "lookback": lookback,
        }
    )
    rows = [
        {
            **_partition_report(),
            "run_id": identifier,
            "observed_ms": at,
            "event_id": f"event-{i}",
            "nodes": [
                {"key": "d" * 32, "estimate": {"values": {"value": float(i)}}}
            ],
            "discovery": {
                "series": "pressure",
                "findings": [{"key": "f" * 32, "node": "d" * 32}],
            },
        }
        for i, (identifier, at) in enumerate(zip(ids, times_ms, strict=True))
    ]
    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=Mock(spec=GraphStore),
        tenant_id="tenant-a",
        spec=spec,
        target_outcome="forecast.value",
    )
    with (
        patch(
            "galadril_vision.causal.runner.read_partition_result",
            return_value={**rows[-1], "previous": rows[:-1]},
        ),
        pytest.raises(GolDenied, match="discovery grid"),
    ):
        await runner.run(at=datetime.fromtimestamp(31, UTC))
    assert client.connection.statements == 0


def test_detected_series_reaches_temporal_discovery() -> None:
    """Reach the actual temporal search threshold with independently measured runs."""
    from random import Random

    from amarth.router import AmarthRouter
    from galadril_inference.models.discovery import RobustOutlier
    from galadril_inference.partition.contracts import Plan, Snapshot
    from galadril_inference.partition.execution import execute
    from galadril_vision.causal.partition import PartitionInput, project_result

    rng = Random(1138)
    plan = Plan.model_validate(
        {
            "features": ["x"],
            "version": "1.0.0",
            "axes": [{"field": "region", "kind": "category"}],
            "discovery": {"series": "screen"},
        }
    )
    model = RobustOutlier()
    rows: list[dict[str, object]] = []
    ids = [f"{i:064x}" for i in range(32)]
    nodes: set[str] = set()
    for i, identifier in enumerate(ids):
        sample = Snapshot.model_validate(
            [
                {"x": rng.gauss(0, 1), "region": "center"}
                for _ in range(rng.randrange(16, 64))
            ]
        )
        result = execute(model, plan, sample)
        nodes.add(result.nodes[0].key)
        rows.append(
            {
                **result.model_dump(mode="json"),
                "pipeline": "source",
                "step": "estimate",
                "revision": "b" * 40,
                "run_id": identifier,
                "observed_ms": i * 1000,
                "event_id": f"observed-{i}",
            }
        )
    assert len(nodes) == 1
    selector = PartitionInput.model_validate(
        {
            **_PARTITION_INPUT,
            "alias": "screen",
            "node": nodes.pop(),
            "run_id": ids[-1],
            "previous_runs": ids[:-1],
        }
    )
    start, end = datetime.fromtimestamp(0, UTC), datetime.fromtimestamp(31, UTC)
    minimum = project_result(
        selector,
        {**rows[-1], "previous": rows[:-1]},
        datetime.fromtimestamp(2, UTC),
        end,
        analysis_bucket=timedelta(seconds=1),
    )
    assert len(minimum) == 30
    missing_support = {
        **rows[0],
        "nodes": [
            {"key": selector.node, "estimate": {"values": {"value": 1.0}}}
        ],
    }
    with pytest.raises(GolDenied, match="discovery grid"):
        project_result(
            selector,
            {**rows[-1], "previous": [missing_support, *rows[1:-1]]},
            start,
            end,
            analysis_bucket=timedelta(seconds=1),
        )
    observations = project_result(
        selector,
        {**rows[-1], "previous": rows[:-1]},
        start,
        end,
        analysis_bucket=timedelta(seconds=1),
    )
    assert len(observations) == 32
    assert all(
        set(row.scalar_values) == {"support", "value"} for row in observations
    )
    window = ObservationWindow(
        start=start,
        end=end,
        bucket=timedelta(seconds=1),
        observations=observations,
    )
    analysis = AmarthRouter(strict_dag=True).analyze_observation_window(
        window, "screen.value", analysis_window_size="32s"
    )
    metadata = analysis["metadata"]
    assert (
        metadata["is_temporal"] and metadata["target_outcome"] == "screen.value"
    )
    assert metadata["samples_processed"] >= 30
    assert metadata["sampling_interval_seconds"] == 1


def test_investigation_is_bound_to_step_outcome() -> None:
    params: dict[str, object] = {
        "amarth_target_outcome": "State.y",
        "investigation": {
            "version": 1,
            "treatment": "x",
            "outcome": "y",
            "control": 0,
            "intervention": 1,
            "graphs": [],
            "variables": [
                {"name": "x", "feature": "State.x"},
                {"name": "y", "feature": "State.y"},
            ],
        },
    }
    spec = build_slice_spec_from_step_params(params)
    assert spec.investigation is not None
    assert spec.investigation.outcome_feature == "State.y"
    with pytest.raises(ValueError):
        build_slice_spec_from_step_params(
            {**params, "amarth_target_outcome": "other"}
        )
    with pytest.raises(ValueError):
        build_slice_spec_from_step_params(
            {**params, "investigation": {"version": 999}}
        )


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
async def test_predictions_are_not_accepted_as_factual_intervention_evidence() -> (
    None
):
    params = {
        "partition_input": _PARTITION_INPUT,
        "amarth_target_outcome": "State.y",
        "investigation": {
            "version": 1,
            "treatment": "x",
            "outcome": "y",
            "control": 0,
            "intervention": 1,
            "graphs": [],
            "variables": [
                {"name": "x", "feature": "State.x"},
                {"name": "y", "feature": "State.y"},
            ],
        },
    }
    with pytest.raises(ValueError, match="entity target"):
        build_slice_spec_from_step_params(params)
    params["target"] = "entity:one"
    client = _Client()
    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=_graph_scope(),
        tenant_id="tenant-a",
        spec=build_slice_spec_from_step_params(params),
        target_outcome="State.y",
    )
    with (
        patch(
            "galadril_vision.causal.runner.read_partition_result",
            return_value=_partition_report(),
        ),
        pytest.raises(GolDenied, match="measured"),
    ):
        await runner.run(at=datetime.fromtimestamp(3, UTC))
    assert client.connection.statements == 0


@pytest.mark.anyio
@pytest.mark.usefixtures("admitted_sql_transport")
@pytest.mark.parametrize(
    "scope",
    [
        "ok",
        "different",
        "unsigned",
        "revoked",
        "question",
        "legacy",
        "duration",
        "context",
        "profile",
        "modified_guide",
        "withdrawn_at_write",
    ],
)
async def test_causal_revision_checks_predecessor_before_writing(
    scope: str,
) -> None:
    key = "1" * 64

    class Parent(_Connection):
        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> _Cursor:
            cursor = await super().execute(query, parameters)
            if "SELECT result_summary" not in query or parameters[-1] != key:
                return cursor
            assert parameters == ("tenant-a", "entity:one", key)
            signed = {
                "gol_symbol_key": "test::CausalRun",
                "gol_id": "old",
                "gol_receipt": "" if scope == "unsigned" else "signed",
                "gol_value": {
                    "cache_key": key,
                    "target": "entity:other"
                    if scope == "different"
                    else "entity:one",
                    "status": "success",
                    "investigation": '{"version":1}'
                    if scope == "legacy"
                    else parent,
                },
            }
            return Mock(
                spec=_Cursor, fetchone=AsyncMock(return_value=(signed,))
            )

    @asynccontextmanager
    async def authorize(
        effects: Sequence[GolEffect], *, tenant_id: str | None = None
    ) -> AsyncGenerator[tuple[str | None, ...]]:
        if any(effect.operation == "write" for effect in effects):
            dependency, output = effects
            assert (
                dependency.operation == "read"
                and dependency.receipt == "signed"
            )
            assert output.operation == "write"
            if scope == "withdrawn_at_write":
                raise GolDenied("revoked at commit")
        for effect in effects:
            if effect.operation == "read":
                assert (
                    effect.read_fields and "investigation" in effect.read_fields
                )
                if scope == "revoked":
                    raise GolDenied("revoked")
        async with _unit_effects(effects, tenant_id=tenant_id) as receipts:
            yield receipts

    client = _Client()
    client.connection = Parent()
    params = {
        "target": "entity:one",
        "amarth_target_outcome": "State.y",
        "investigation": {
            "version": 1,
            "previous_run": key,
            "treatment": "x",
            "outcome": "y",
            "control": 0,
            "intervention": 1,
            "graphs": [],
            "variables": [
                {"name": "x", "feature": "State.x"},
                {"name": "y", "feature": "State.y"},
            ],
        },
    }
    plan = Investigation.model_validate(params["investigation"])
    previous = plan.model_copy(
        update={
            "previous_run": None,
            "control": -1.0 if scope == "question" else 0.0,
        }
    )
    previous_result = investigate(
        previous,
        ObservationWindow(
            start=datetime(2026, 1, 1, tzinfo=UTC),
            end=datetime(2026, 1, 2, tzinfo=UTC),
            bucket=timedelta(hours=2 if scope == "duration" else 1),
            observations=(),
        ),
    )
    if scope in ("context", "profile"):
        previous_result = _recommit_invalid_claim(previous_result, scope)
    parent = previous_result.model_dump_json()

    def execute_study(
        plan: Investigation,
        inputs: ObservationWindow,
        *,
        predecessor: str,
        revision_plan: RevisionPlan,
    ) -> Report:
        if scope == "modified_guide":
            # Rebuild a self-consistent child with a false decision. The
            # authorized parent, run, method and child digest all still match.
            revision_plan = revision_plan.model_copy(
                update={"criterion": "declared_modifier"}
            )
        return investigate(
            plan, inputs, predecessor=predecessor, revision_plan=revision_plan
        )

    runner = AmarthCausalRunner(
        pg=client.pg,
        graph=_graph_scope(),
        tenant_id="tenant-a",
        spec=build_slice_spec_from_step_params(params),
        target_outcome="State.y",
    )

    async def graph_window(
        spec: CausalSliceSpec, entity_id: str, start: datetime, end: datetime
    ) -> tuple[object, ...]:
        states = ((end, "State", {"x": 0.1, "y": 0.4}, entity_id, "event"),)
        return (entity_id,), ("event",), states, (), (), ()

    with (
        patch(
            "galadril_vision.causal.runner.protected_gol_effects", new=authorize
        ),
        patch("galadril_vision.causal.runner.investigate", new=execute_study),
        patch(
            "galadril_vision.causal.runner._partition_evidence", return_value=()
        ) as source,
        patch.object(runner, "_graph_window", new=graph_window),
    ):
        if scope != "ok":
            with pytest.raises(GolDenied):
                await runner.run()
            if scope in ("withdrawn_at_write", "modified_guide"):
                assert not any(
                    "INSERT INTO causal_runs" in query
                    for query, _ in client.connection.calls
                )
            else:
                source.assert_not_called()
                assert client.connection.statements == 1
            return
        response = await runner.run()
    assert response["status"] == "success" and response["cache_key"] != key
    (stored,) = (
        args[-1]
        for query, args in client.connection.calls
        if "INSERT INTO causal_runs" in query
    )
    assert isinstance(stored, str)
    value = _JSON_OBJECT.validate_json(stored)["gol_value"]
    assert isinstance(value, dict) and isinstance(value["investigation"], str)
    assert (
        key in value["investigation"] and "abstained" in value["investigation"]
    )
    report = Report.model_validate_json(value["investigation"])
    assert (
        report.dossier.predecessor
        == hashlib.sha256(parent.encode()).hexdigest()
    )
    guide = report.dossier.revision_plan
    assert guide is not None
    assert guide.predecessor == report.dossier.predecessor
    assert guide.selected == "amarth.additive"
    assert guide.probes == ()
    assert value["persisted_edges"] == "0"
    assert value["validated_effects"] == value["causal_links"] == "0"
    assert value["entity_scope_size"] == value["event_scope_size"] == "1"
    assert value["observation_count"] == "1"
    assert value["relationship_count"] == "0"
    assert value["counterfactual_ready"] is False
    assert value["effect_sizes"] == [] and value["counterfactual_flags"] == []


def test_process_observations_drive_study_at_two_resolutions() -> None:
    """Recover a measured process mechanism over pinned discovery snapshots."""
    from amarth.study import Investigation, investigate
    from galadril_inference.models.process import ObjectCentricProcess
    from galadril_inference.partition.contracts import Plan, Snapshot
    from galadril_inference.partition.execution import execute
    from galadril_vision.causal.partition import PartitionInput, project_result

    plan = Plan.model_validate(
        {
            "features": [
                "event",
                "activity",
                "objects",
                "end_ms",
                "start_ms",
                "ready_ms",
            ],
            "version": "1.0.0",
            "axes": [{"field": "region", "kind": "category"}],
            "discovery": {
                "series": "production",
                "parameters": {"optional": "start_ms,ready_ms"},
            },
        }
    )
    model = ObjectCentricProcess()
    rows: list[dict[str, object]] = []
    nodes: set[str] = set()
    ids = [f"{i:064x}" for i in range(32)]
    for i, identifier in enumerate(ids):
        wait = 2 + i % 8
        duration = 3 * wait + (i // 8) % 2
        report = execute(
            model,
            plan,
            Snapshot.model_validate(
                [
                    {
                        "event": str(j),
                        "objects": [f"object-{j}"],
                        "activity": "A",
                        "region": "north",
                        "ready_ms": 0,
                        "start_ms": wait,
                        "end_ms": wait + duration,
                    }
                    for j in range(10)
                ]
            ),
        )
        nodes.add(report.nodes[0].key)
        rows.append(
            {
                **report.model_dump(mode="json"),
                "pipeline": "source",
                "step": "estimate",
                "revision": "b" * 40,
                "run_id": identifier,
                "event_id": f"process-{i}",
                "observed_ms": i * 1000,
            }
        )
    assert len(nodes) == 1
    selector = PartitionInput.model_validate(
        {
            **_PARTITION_INPUT,
            "node": nodes.pop(),
            "alias": "flow",
            "run_id": ids[-1],
            "previous_runs": ids[:-1],
            "measurement": {
                "table": "summary",
                "columns": ["waiting_ms", "processing_ms"],
            },
        }
    )
    start = datetime.fromtimestamp(0, UTC)
    end = datetime.fromtimestamp(31, UTC)
    step = timedelta(seconds=1)
    series = project_result(
        selector,
        {**rows[-1], "previous": rows[:-1]},
        start,
        end,
        analysis_bucket=step,
        require_measurements=True,
    )
    spec = Investigation.model_validate(
        {
            "version": 1,
            "control": 40,
            "intervention": 50,
            "treatment": "wait",
            "outcome": "duration",
            "variables": [
                {"name": "wait", "feature": "flow.waiting_ms"},
                {"name": "duration", "feature": "flow.processing_ms"},
            ],
            "graphs": [
                {
                    "name": "effect",
                    "edges": [{"source": "wait", "target": "duration"}],
                    "assumptions": [
                        "causal_sufficiency",
                        "linear_additive",
                        "independent_errors",
                    ],
                }
            ],
            "scales": [1, 2],
        }
    )
    result = investigate(
        spec,
        ObservationWindow(
            start=start, end=end, bucket=step, observations=series
        ),
    )
    assert {
        row.scale: row.samples for row in result.records if row.kind == "total"
    } == {1: 32, 2: 16}
    assert all(
        row.value == pytest.approx(30)
        for row in result.records
        if row.kind == "total"
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
