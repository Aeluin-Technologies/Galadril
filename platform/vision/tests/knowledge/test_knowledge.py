"""Authenticated host transport for approved Vision observations."""

from unittest import IsolatedAsyncioTestCase, main

import httpx
from galadril_pipeline.events import StepResult
from galadril_plugin_runtime.instances import (
    GatewayInstances,
    InstanceRejected,
    InstanceSettings,
)
from galadril_plugin_sdk.frontend import BusinessContext
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceCommit,
    InstanceProposal,
)
from galadril_plugin_sdk.knowledge import (
    KnowledgeQuery,
    KnowledgeResult,
    Observation,
    Observations,
)
from galadril_vision.knowledge import Capture, certify_capture, certify_proposal
from pydantic import JsonValue, TypeAdapter, ValidationError

_OBJECT = TypeAdapter(dict[str, JsonValue])
_EDGE = Observation(predicate="Edge", arguments=("A", "B"), refuted=False)
_QUERY = KnowledgeQuery(
    program="Paths", predicate="Reach", arguments=("A", "B")
)
_PROOF = "cHJvb2Y"
_NEXT = "bmV4dA"
_CERT = "Y2VydA"


def _answer(revision: str, *, proof: str = _PROOF) -> dict[str, str]:
    return {
        "status": "supported",
        "revision": revision,
        "proof": proof,
        "certificate": _CERT,
    }


def _row() -> Instance:
    return Instance(
        tenant_id="tenant",
        actor_id="actor",
        workspace_id="bee44112-2646-4bc8-ac87-ebd615cdf541",
        installation_id="bee44112-2646-4bc8-ac87-ebd615cdf542",
        instance_id="bee44112-2646-4bc8-ac87-ebd615cdf540",
        revision=1,
        definition=DefinitionPin(
            ontology_id="neutral.inventory",
            module_version="1.0.0",
            source_revision="rev1",
            generation="a" * 32,
            sha256="b" * 64,
            symbol="Graph",
            kind="entity",
        ),
        body=InstanceBody(
            fields={"observations": Observations(rows=(_EDGE,)).field_value()}
        ),
        state="active",
    )


def _approval(row: Instance) -> InstanceCommit:
    return InstanceCommit(
        request_id="bee44112-2646-4bc8-ac87-ebd615cdf543",
        instance_id=row.instance_id,
        expected_revision=row.revision - 1,
        definition=row.definition,
        body=row.body,
    )


def _output(row: Instance) -> dict[str, JsonValue]:
    proposal = InstanceProposal(symbol=row.definition.symbol, body=row.body)
    return {
        "algorithm_results": {
            "graph": _OBJECT.validate_json(proposal.model_dump_json())
        }
    }


class KnowledgeTests(IsolatedAsyncioTestCase):
    """Use the production host and client, replacing only the HTTP transport."""

    async def asyncSetUp(self) -> None:
        self.row = _row()
        self.requests: list[dict[str, JsonValue]] = []
        self.credentials = 0
        self.answer = _answer("1")
        self.denied = False
        self.settings = InstanceSettings(
            gateway_url="https://gateway/graphql",
            tenant_id=self.row.tenant_id,
            actor_id=self.row.actor_id,
            capability_id="neutral.algorithm.sample",
            version="1.0.0",
            installation_id=self.row.installation_id,
            workspace_id=self.row.workspace_id,
            context=BusinessContext(
                version=1,
                ontology_id=self.row.definition.ontology_id,
                roots=("Graph",),
                documents=False,
                max_nodes=2,
            ),
        )
        self.http = httpx.AsyncClient(
            transport=httpx.MockTransport(self.dispatch)
        )
        self.addAsyncCleanup(self.http.aclose)
        self.client = GatewayInstances(self.settings, self.http, self.token)

    async def token(self) -> str:
        self.credentials += 1
        return f"current-{self.credentials}"

    async def dispatch(self, request: httpx.Request) -> httpx.Response:
        self.assertEqual(request.headers["cache-control"], "no-store")
        self.assertEqual(
            request.headers["authorization"],
            f"Bearer current-{self.credentials}",
        )
        data = _OBJECT.validate_json(request.content)
        variables = data["variables"]
        assert isinstance(variables, dict)
        self.assertEqual(variables["revision"], self.settings.current_revision)
        self.assertEqual(variables["workspaceId"], self.row.workspace_id)
        payload = variables["request"]
        assert isinstance(payload, str)
        self.requests.append(_OBJECT.validate_json(payload))
        if self.denied and "pluginContext" in str(data["query"]):
            return httpx.Response(
                200, json={"errors": [{"message": "sensitive"}]}
            )
        if "commitPluginInstance" in str(data["query"]):
            result = {"commitPluginInstance": self.row.model_dump_json()}
        else:
            self.assertIn("pluginContext", str(data["query"]))
            result = {
                "pluginContext": TypeAdapter(dict[str, str])
                .dump_json(self.answer)
                .decode()
            }
        return httpx.Response(200, json={"data": result})

    async def test_capture_is_bound_to_the_authorized_event_and_review(
        self,
    ) -> None:
        approved = _approval(self.row)
        event = StepResult.model_validate(
            {
                "tenant_id": "tenant",
                "pipeline": "tenant/route/published",
                "step": "infer",
                "step_type": "inference",
                "resource_class": "cpu",
                "duration_seconds": 0.1,
                "event_id": approved.request_id,
                "command_id": self.row.instance_id,
                "correlation_id": self.row.workspace_id,
                "status": "completed",
                "output": {
                    "record": {
                        "tenant_id": "tenant",
                        "storage_path": "s3://lake/private",
                    },
                    "data": {
                        "model_name": "reviewed",
                        "prediction": {"label": "A", "confidence": 0.1},
                    },
                },
            }
        )
        capture = Capture.review(event, approved)
        self.assertNotIn("private", repr(capture))
        current = event
        reads = 0

        async def resolve() -> StepResult:
            nonlocal reads
            reads += 1
            return current

        async def submit() -> KnowledgeResult:
            return await certify_capture(
                self.client,
                capture,
                resolve,
                _output(self.row),
                output_key="graph",
                approved=approved,
                query=_QUERY,
            )

        changes: tuple[dict[str, object], ...] = (
            {"tenant_id": "other"},
            {"pipeline": "tenant/route/other"},
            {"status": "failed"},
            {"admission": "transient-authority"},
            {"output": {}},
            {"event_id": self.row.instance_id},
        )
        for change in changes:
            current = StepResult.model_validate(
                {**event.model_dump(), **change}
            )
            with self.assertRaises(InstanceRejected):
                await submit()
        self.assertEqual(self.requests, [])
        reads = 0
        current = event
        self.assertEqual((await submit()).status, "supported")
        self.assertGreaterEqual(reads, 2)
        event.output.clear()
        with self.assertRaises(InstanceRejected):
            await submit()
        self.assertEqual(len(self.requests), 2)

    async def test_exact_approval_query_recovery_and_revocation(self) -> None:
        answer = await certify_proposal(
            self.client,
            _output(self.row),
            output_key="graph",
            approved=_approval(self.row),
            query=_QUERY,
        )
        self.assertEqual(answer.status, "supported")
        self.assertEqual(
            InstanceCommit.model_validate_json(
                _OBJECT.dump_json(self.requests[0])
            ),
            _approval(self.row),
        )
        expected = {
            "operation": "knowledge",
            "expected_revision": str(self.row.revision),
            "instance_id": self.row.instance_id,
            "program": "Paths",
            "predicate": "Reach",
            "arguments": ["A", "B"],
        }
        self.assertEqual(self.requests[1], expected)
        self.assertEqual(
            await self.client.knowledge(self.row, _QUERY, proof=answer.proof),
            answer,
        )
        self.assertEqual(self.requests[2], {**expected, "proof": _PROOF})
        self.denied = True
        with self.assertRaises(InstanceRejected) as denied:
            await self.client.knowledge(self.row, _QUERY, proof=answer.proof)
        self.assertNotIn("sensitive", str(denied.exception))
        self.assertEqual(self.credentials, 4)

    async def test_correction_uses_predecessor_and_explicit_retraction(
        self,
    ) -> None:
        self.row = self.row.model_copy(
            update={
                "revision": 2,
                "body": InstanceBody(fields={"observations": "[]"}),
            }
        )
        self.answer = {**_answer("2", proof=_NEXT), "status": "unknown"}
        result = await certify_proposal(
            self.client,
            _output(self.row),
            output_key="graph",
            approved=_approval(self.row),
            query=_QUERY,
            previous_proof=_PROOF,
        )
        self.assertEqual(result.status, "unknown")
        self.assertEqual(self.requests[1]["previous_proof"], _PROOF)
        self.assertNotIn("proof", self.requests[1])

    async def test_denial_after_commit_stops_without_a_second_write_or_fallback(
        self,
    ) -> None:
        self.row = self.row.model_copy(update={"revision": 2})
        self.denied = True
        with self.assertRaises(InstanceRejected):
            await certify_proposal(
                self.client,
                _output(self.row),
                output_key="graph",
                approved=_approval(self.row),
                query=_QUERY,
                previous_proof=_PROOF,
            )
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[0]["expected_revision"], 1)
        self.assertEqual(self.requests[1]["previous_proof"], _PROOF)

    async def test_incremental_recovery_rejects_repeated_receipt(self) -> None:
        self.answer = _answer("2")
        with self.assertRaises(InstanceRejected):
            await self.client.knowledge(
                self.row.model_copy(update={"revision": 2}),
                _QUERY,
                previous_proof=_PROOF,
            )
        self.assertEqual(len(self.requests), 1)

    def test_receipt_spelling_and_size_are_bounded(self) -> None:
        for bad in ("", "A", "AB", "AA=", "a a", "AA/", "a" * 1025):
            with self.assertRaises(ValidationError):
                KnowledgeResult.model_validate(_answer("1", proof=bad))
        with self.assertRaises(ValidationError):
            KnowledgeResult.model_validate(
                {**_answer("1"), "certificate": "X" * 10973}
            )

    def test_invalid_fields_never_materialize_premises(self) -> None:
        for invalid in (
            None,
            "[] " + " " * 65536,
            '[{"predicate":"Edge","arguments":["A"]}]',
            '[{"predicate":"Edge","arguments":["A"],"refuted":0}]',
            '[{"predicate":"Edge","arguments":["A"],"refuted":true,"tenant":"hidden"}]',
        ):
            with self.assertRaises(ValueError):
                Observations.from_field(invalid)
        with self.assertRaises(ValidationError):
            Observations(
                rows=tuple(
                    Observation(
                        predicate=f"P{i}", arguments=("X" * 64,), refuted=False
                    )
                    for i in range(1024)
                )
            )

    async def test_invalid_review_rejected_before_commit(self) -> None:
        for body in (
            InstanceBody(),
            InstanceBody(fields={"observations": "[{}]"}),
            InstanceBody(fields={"observations": "[]"}),
        ):
            with self.assertRaises(InstanceRejected):
                await certify_proposal(
                    self.client,
                    _output(self.row),
                    output_key="graph",
                    approved=_approval(
                        self.row.model_copy(update={"body": body})
                    ),
                    query=_QUERY,
                )
        with self.assertRaises(InstanceRejected):
            await certify_proposal(
                self.client,
                _output(self.row),
                output_key="graph",
                approved=_approval(self.row),
                query=_QUERY,
                previous_proof=_PROOF,
            )
        self.assertFalse(self.requests)

    async def test_confused_replay_and_foreign_scope_never_dispatch(
        self,
    ) -> None:
        for updates in ({"tenant_id": "other"}, {"state": "retired"}):
            with self.assertRaises(InstanceRejected):
                await self.client.knowledge(
                    self.row.model_copy(update=updates), _QUERY
                )
        with self.assertRaises(InstanceRejected):
            await self.client.knowledge(
                self.row, _QUERY, proof=_PROOF, previous_proof=_PROOF
            )
        with self.assertRaises(InstanceRejected):
            await self.client.knowledge(self.row, _QUERY, proof="A")
        self.assertFalse(self.requests)

    async def test_stale_malformed_or_changed_evidence_is_unavailable(
        self,
    ) -> None:
        for field, value in (
            ("revision", "2"),
            ("proof", _NEXT),
            ("status", "denied"),
            ("certificate", "a="),
            ("extra", "observations"),
        ):
            self.answer = {**_answer("1"), field: value}
            with self.assertRaises(InstanceRejected):
                await self.client.knowledge(self.row, _QUERY, proof=_PROOF)

    def test_strict_wire_and_distinct_polarities(self) -> None:
        opposed = Observation(
            predicate="Edge", arguments=("A", "B"), refuted=True
        )
        both = Observations(rows=(_EDGE, opposed))
        self.assertEqual(Observations.from_field(both.field_value()), both)
        with self.assertRaises(ValidationError):
            Observations(rows=(_EDGE, _EDGE))
        for arity in range(1, 9):
            args = ("A",) * arity
            self.assertEqual(
                KnowledgeQuery(
                    program="Paths", predicate="Reach", arguments=args
                ).arguments,
                args,
            )
        for bad in ((), ("A",) * 9, ("\n",), ("X" * 65,), ("é",)):
            with self.assertRaises(ValidationError):
                KnowledgeQuery(
                    program="Paths", predicate="Reach", arguments=bad
                )
        for invalid in ("0", "01", "-1", "18446744073709551616"):
            with self.assertRaises(ValidationError):
                KnowledgeResult.model_validate(_answer(invalid))
        for status in ("supported", "refuted", "conflicting", "unknown"):
            result = KnowledgeResult.model_validate(
                {**_answer("1"), "status": status}
            )
            self.assertEqual(result.status, status)
            self.assertNotIn(_CERT, repr(result))
            self.assertNotIn(_PROOF, repr(result))


if __name__ == "__main__":
    main()
