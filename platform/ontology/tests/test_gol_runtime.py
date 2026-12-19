"""Runtime projections require a server-admitted calculation for every effect."""

import asyncio
import json
import unittest
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
from galadril_ontology import (
    GatewayGolClient,
    GolBlockContract,
    GolDenied,
    GolEffect,
    GolLease,
    GolRequest,
    GolRuntimeManager,
    GolSymbolKind,
    GolUnavailable,
    active_gol_lease,
    authorized_gol_reads,
    make_gol_state_effect,
    protected_gol_effects,
    read_partition_result,
    read_partition_scope,
)
from galadril_ontology.effect_deadline import (
    EFFECT_REQUEST_HEADER,
    RemoteEffect,
)
from pydantic import JsonValue, TypeAdapter, ValidationError

_WIRE_OBJECT = TypeAdapter(dict[str, JsonValue])


@asynccontextmanager
async def mock_gateway(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    worker_key_path: Path | None = None,
) -> AsyncGenerator[GatewayGolClient, None]:
    """Intercept the HTTP transport and close the owning Gateway client."""
    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient

    def connect(
        *, timeout: httpx.Timeout, follow_redirects: bool, trust_env: bool
    ) -> httpx.AsyncClient:
        return original_client(
            timeout=timeout,
            follow_redirects=follow_redirects,
            trust_env=trust_env,
            transport=transport,
        )

    client = GatewayGolClient(
        "http://api-proxy:8082", worker_key_path=worker_key_path
    )
    with patch.object(httpx, "AsyncClient", side_effect=connect):
        try:
            yield client
        finally:
            await client.close()


def lease(tenant: str = "tenant-a") -> GolLease:
    return GolLease.model_validate(
        {
            "tenantId": tenant,
            "ontologyId": "communication.mail",
            "ontologyVersion": "1.0.0",
            "sourceRevision": "source-revision",
            "generationId": "generation-one",
            "contextId": "admitted-context",
            "symbols": [
                {
                    "key": "communication.mail::Message",
                    "name": "Message",
                    "kind": "entity",
                    "version": "1.0.0",
                    "references": [],
                    "properties": {},
                    "roles": {},
                }
            ],
            "schemas": {},
        }
    )


class Gateway:
    def __init__(self) -> None:
        self.allowed = True
        self.calls = 0

    async def open(self, request: GolRequest, admission: str) -> GolLease:
        if admission != "server-admission":
            raise GolDenied("GOL runtime unavailable")
        return lease(request.tenant_id)

    async def resume(
        self, request: GolRequest, lineage: str, command_id: UUID
    ) -> str:
        raise AssertionError("This runtime fixture must not resume a lease")

    def authorized_reads(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AbstractAsyncContextManager[tuple[bool, ...]]:
        raise AssertionError("This runtime fixture must not authorize reads")

    @asynccontextmanager
    async def protected(
        self,
        request: GolRequest,
        selected: GolLease,
        admission: str,
        *,
        effects: Sequence[GolEffect],
    ) -> AsyncGenerator[tuple[str, ...], None]:
        self.calls += 1
        if not self.allowed or admission != "server-admission":
            raise GolDenied("GOL effect unavailable")
        yield tuple("signed-receipt" for _ in effects)


class Runtime(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.worker_key_path = Path(directory.name) / "worker-key"
        self.worker_key_path.write_bytes(b"t" * 32)

    def test_computation_scope_never_leaves_the_lease(self) -> None:
        scope = "f" * 64
        payload = {
            **lease().model_dump(),
            "contextId": "private",
            "computationScope": scope,
        }
        bound = GolLease.model_validate(payload)
        self.assertEqual(bound.computation_scope, scope)
        self.assertNotIn(scope, repr(bound))
        self.assertNotIn(scope, bound.model_dump_json())
        self.assertNotIn(scope, bound.projection().model_dump_json())
        with self.assertRaises(ValidationError):
            GolLease.model_validate({**payload, "computationScope": "invalid"})

    async def test_scope_read_is_bound_to_the_active_lease(self) -> None:
        async def late_read() -> None:
            with self.assertRaises(GolDenied):
                await read_partition_scope()

        def transport(outgoing: httpx.Request) -> httpx.Response:
            body = _WIRE_OBJECT.validate_json(outgoing.content)
            self.assertEqual(body["admission"], "opaque")
            if "partitionRead" in body:
                self.assertEqual(body["contextId"], "admitted-context")
                self.assertNotIn("inputs", body)
                return httpx.Response(200, json={"kind": body["partitionRead"]})
            return httpx.Response(
                200,
                json=lease().model_dump(by_alias=True)
                | {"contextId": "admitted-context"},
            )

        async with mock_gateway(
            transport, worker_key_path=self.worker_key_path
        ) as client:
            manager = GolRuntimeManager(client)
            async with manager.bind(
                WorkerCredential.request(), admission="opaque"
            ):
                self.assertEqual(
                    await read_partition_scope(), {"kind": "scope"}
                )
                self.assertEqual(
                    await read_partition_result(), {"kind": "result"}
                )
                late = asyncio.create_task(late_read())
            await late

    async def test_embedding_requires_a_correlated_remote_profile(self) -> None:
        wire: dict[str, JsonValue] = {
            "operation": "transfer",
            "target": "samples.files::Report",
            "destination": "llm",
            "purpose": "extraction",
            "embeddingSpaceId": "a" * 64,
        }
        effect = GolEffect.model_validate(wire)
        for invalid in (
            {"embeddingSpaceId": "A" * 64},
            {"destination": "kafka"},
            {"instanceId": "other"},
        ):
            with self.assertRaises(ValidationError):
                GolEffect.model_validate({**wire, **invalid})

        receipt: str | None = None

        def exchange(outgoing: httpx.Request) -> httpx.Response:
            body = _WIRE_OBJECT.validate_json(outgoing.content)
            if "effects" in body:
                self.assertEqual(body["effects"], [wire])
            return httpx.Response(
                200,
                json={
                    "allowed": True,
                    "permit": "held",
                    "receipts": [receipt],
                },
            )

        async with mock_gateway(
            exchange, worker_key_path=self.worker_key_path
        ) as client:
            for remote, response_receipt in (
                (None, None),
                (RemoteEffect(), None),
                (RemoteEffect(), '{"space_id":"other"}'),
                (RemoteEffect(), "malformed"),
            ):
                receipt = response_receipt
                with self.assertRaises(GolDenied):
                    async with client.protected(
                        WorkerCredential.request(),
                        lease(),
                        "private admission",
                        effects=(effect,),
                        remote_effect=remote,
                    ):
                        self.fail("An unbound encoder cannot enter the scope")

            receipt = json.dumps({"space_id": effect.embedding_space_id})
            remote = RemoteEffect()
            async with client.protected(
                WorkerCredential.request(),
                lease(),
                "private admission",
                effects=(effect,),
                remote_effect=remote,
            ) as receipts:
                self.assertEqual(receipts, (receipt,))
                proof = remote.request_headers(
                    asyncio.get_running_loop().time() + 10
                )
                remote.confirm([proof[EFFECT_REQUEST_HEADER]])

    async def test_related_resource_uses_its_exact_private_transfer_wire(
        self,
    ) -> None:
        sent: list[dict[str, JsonValue]] = []

        def exchange(outgoing: httpx.Request) -> httpx.Response:
            sent.append(_WIRE_OBJECT.validate_json(outgoing.content))
            return httpx.Response(
                200,
                json={"allowed": True, "permit": "held", "receipts": [None]},
            )

        reference: dict[str, JsonValue] = {
            "symbol": "samples.files::Report",
            "index": 1,
            "sourceKey": "tenant-a/raw/email/immutable/attachment",
            "sha256": "a" * 64,
        }
        wire: dict[str, JsonValue] = {
            "operation": "transfer",
            "target": "samples.files::Report",
            "destination": "llm",
            "purpose": "extraction",
            "relatedResource": reference,
        }
        effect = GolEffect.model_validate(wire)
        remote = RemoteEffect()
        async with mock_gateway(
            exchange, worker_key_path=self.worker_key_path
        ) as client:
            with self.assertRaises(GolDenied):
                async with client.protected(
                    WorkerCredential.request(),
                    lease(),
                    "private admission",
                    effects=(effect,),
                ):
                    self.fail(
                        "An untracked attachment cannot enter its effect scope"
                    )
            self.assertEqual(sent, [])

            async with client.protected(
                WorkerCredential.request(),
                lease(),
                "private admission",
                effects=(effect,),
                remote_effect=remote,
            ) as receipts:
                self.assertEqual(receipts, (None,))
                (begin,) = sent
                self.assertEqual(begin["effects"], [wire])
                proof = remote.request_headers(
                    asyncio.get_running_loop().time() + 10
                )
                remote.confirm([proof[EFFECT_REQUEST_HEADER]])
            self.assertEqual(len(sent), 2)
            self.assertEqual(sent[-1]["completion"], "held")

        for invalid in (
            {**wire, "target": "communication.mail::Message"},
            {**wire, "destination": "kafka"},
            {**wire, "purpose": "pipeline_dispatch"},
            {**wire, "receipt": "some-other-value"},
            {**wire, "relatedResource": {**reference, "index": True}},
            {**wire, "relatedResource": {**reference, "sha256": "f" * 63}},
        ):
            with self.assertRaises(ValidationError):
                GolEffect.model_validate(invalid)

    async def test_lost_remote_response_keeps_gateway_permit_unfinished(
        self,
    ) -> None:
        sent: list[dict[str, JsonValue]] = []

        def transport(outgoing: httpx.Request) -> httpx.Response:
            sent.append(_WIRE_OBJECT.validate_json(outgoing.content))
            return httpx.Response(
                200,
                json={
                    "allowed": True,
                    "permit": "retained",
                    "receipts": [None],
                },
            )

        remote = RemoteEffect()
        async with mock_gateway(
            transport, worker_key_path=self.worker_key_path
        ) as client:
            with self.assertRaises(RuntimeError):
                async with client.protected(
                    WorkerCredential.request(),
                    lease(),
                    "private admission",
                    effects=(
                        GolEffect(
                            operation="transfer",
                            target="communication.mail::Message",
                            destination="llm",
                            purpose="extraction",
                        ),
                    ),
                    remote_effect=remote,
                ):
                    remote.request_headers(
                        asyncio.get_running_loop().time() + 10
                    )
                    raise RuntimeError("response connection lost")
        self.assertEqual(len(sent), 1)
        self.assertNotIn("completion", sent[0])

    async def test_only_exact_remote_completion_releases_the_permit(
        self,
    ) -> None:
        sent: list[dict[str, JsonValue]] = []

        def transport(outgoing: httpx.Request) -> httpx.Response:
            body = _WIRE_OBJECT.validate_json(outgoing.content)
            sent.append(body)
            return httpx.Response(
                200,
                json={
                    "allowed": True,
                    "permit": "retained",
                    "receipts": [None],
                },
            )

        async with mock_gateway(
            transport, worker_key_path=self.worker_key_path
        ) as client:
            for confirmed in (False, True):
                remote = RemoteEffect()

                async def publish(
                    remote: RemoteEffect, confirmed: bool
                ) -> None:
                    async with client.protected(
                        WorkerCredential.request(),
                        lease(),
                        "private admission",
                        effects=(
                            GolEffect(
                                operation="transfer",
                                target="communication.mail::Message",
                                destination="llm",
                                purpose="extraction",
                            ),
                        ),
                        remote_effect=remote,
                    ):
                        headers = remote.request_headers(
                            asyncio.get_running_loop().time() + 10
                        )
                        if confirmed:
                            remote.confirm((headers[EFFECT_REQUEST_HEADER],))

                if confirmed:
                    await publish(remote, confirmed)
                else:
                    with self.assertRaises(GolUnavailable):
                        await publish(remote, confirmed)

        self.assertEqual(len(sent), 3)
        self.assertEqual(sent[-1]["completion"], "retained")
        self.assertIs(sent[-1]["succeeded"], True)

    def test_projected_read_keeps_the_full_signed_value_on_the_wire(
        self,
    ) -> None:
        effect = GolEffect(
            operation="read",
            target="communication.mail::Message",
            destination="causal_state",
            purpose="causal_analysis",
            instanceId="message-one",
            proposal={"length": 12, "body": "signed value"},
            receipt="receipt",
            readFields=("length",),
        )
        wire = effect.model_dump(mode="json", by_alias=True, exclude_none=True)
        self.assertEqual(wire["readFields"], ["length"])
        self.assertEqual(
            wire["proposal"], {"length": 12, "body": "signed value"}
        )

    async def test_selected_reads_keep_masks_bound_to_a_live_permit(
        self,
    ) -> None:
        request = WorkerCredential.request()
        effects = tuple(
            GolEffect(
                operation="read",
                target="communication.mail::Message",
                destination="identity_state",
                purpose="identity_resolution",
                instanceId=f"message-{index}",
                proposal={"length": index},
                receipt="signed-value",
            )
            for index in range(2)
        )
        completions: list[bool] = []
        calls = 0

        def transport(outgoing: httpx.Request) -> httpx.Response:
            nonlocal calls
            body = _WIRE_OBJECT.validate_json(outgoing.content)
            if outgoing.url.path.endswith("/runtime"):
                return httpx.Response(
                    200,
                    json=lease().model_dump(mode="json", by_alias=True)
                    | {"contextId": "admitted-context"},
                )
            if "completion" in body:
                self.assertEqual(body["completion"], "read-permit")
                succeeded = body["succeeded"]
                assert isinstance(succeeded, bool)
                completions.append(succeeded)
                return httpx.Response(200, json={"allowed": True})
            calls += 1
            self.assertIs(body["selectReadable"], True)
            requested_effects = body["effects"]
            assert isinstance(requested_effects, list)
            self.assertEqual(len(requested_effects), 2)
            mask = [True, False] if calls == 1 else [False, False]
            return httpx.Response(
                200,
                json={
                    "allowed": True,
                    "allowedReads": mask,
                    "permit": "read-permit",
                    "receipts": [None, None],
                },
            )

        async with mock_gateway(
            transport, worker_key_path=self.worker_key_path
        ) as client:
            manager = GolRuntimeManager(client)
            async with manager.bind(request, admission="server-admission"):
                async with authorized_gol_reads(
                    effects, tenant_id=request.tenant_id
                ) as mask:
                    self.assertEqual(mask, (True, False))
                    self.assertEqual(completions, [])
                    with self.assertRaises(GolDenied):
                        async with protected_gol_effects(effects):
                            self.fail("Nested read scope obtained a permit")
                async with authorized_gol_reads(
                    effects, tenant_id=request.tenant_id
                ) as mask:
                    self.assertEqual(mask, (False, False))
        self.assertEqual(completions, [True, True])
        self.assertEqual(calls, 2)

    async def test_transport_read_budget_allows_gateway_to_finish(self) -> None:
        """The worker can receive the result of live checks within the proxy budget."""
        target = "communication.mail::Message"
        request = WorkerCredential.request().model_copy(
            update={"metadata_target": target}
        )

        def transport(outgoing: httpx.Request) -> httpx.Response:
            self.assertEqual(
                _WIRE_OBJECT.validate_json(outgoing.content)["metadataTarget"],
                target,
            )
            self.assertEqual(
                outgoing.extensions["timeout"],
                {"connect": 10.0, "read": 35.0, "write": 10.0, "pool": 10.0},
            )
            return httpx.Response(
                200,
                json=lease(request.tenant_id).model_dump(by_alias=True)
                | {"contextId": "admitted-context"},
            )

        async with mock_gateway(
            transport, worker_key_path=self.worker_key_path
        ) as client:
            self.assertEqual(
                await client.open(request, "private admission"), lease()
            )

    async def test_transport_failure_reports_only_operation_and_category(
        self,
    ) -> None:
        occurrence = uuid4()

        def transport(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/internal/gol/runtime":
                return httpx.Response(
                    403,
                    headers={
                        "x-galadril-error-code": "access_denied",
                        "x-galadril-error-occurrence-id": str(occurrence),
                    },
                    text="protected response",
                )
            self.assertNotIn(
                "metadataTarget", _WIRE_OBJECT.validate_json(request.content)
            )
            raise httpx.ReadTimeout(
                "protected transport details", request=request
            )

        request = WorkerCredential.request().model_copy(
            update={"metadata_target": "communication.mail::Message"}
        )
        async with mock_gateway(
            transport,
            worker_key_path=self.worker_key_path,
        ) as client:
            with self.assertLogs("galadril_ontology.client", "WARNING") as logs:
                with self.assertRaises(GolDenied) as denied:
                    await client.open(request, "private admission")
                self.assertEqual(
                    denied.exception.diagnostic_code, "access_denied"
                )
                self.assertEqual(denied.exception.occurrence_id, occurrence)
                with self.assertRaises(GolUnavailable):
                    async with client.protected(
                        request,
                        lease(),
                        "private admission",
                        effects=(
                            GolEffect(
                                operation="transfer",
                                target="communication.mail::Message",
                                destination="kafka",
                                purpose="pipeline_dispatch",
                            ),
                        ),
                    ):
                        self.fail("An unavailable permit cannot reach I/O")
        self.assertEqual(
            [
                (
                    record.__dict__["event.name"],
                    record.__dict__["phase"],
                    record.__dict__["reason"],
                )
                for record in logs.records
            ],
            [
                ("pipeline.gol.rpc.failed", "open", "http_403"),
                ("pipeline.gol.rpc.failed", "begin", "ReadTimeout"),
            ],
        )
        self.assertNotIn("protected", " ".join(logs.output))
        self.assertNotIn("private admission", " ".join(logs.output))

    async def test_runtime_open_rechecks_the_same_scope_after_a_503(
        self,
    ) -> None:
        bodies: list[bytes] = []

        def transport(outgoing: httpx.Request) -> httpx.Response:
            self.assertEqual(outgoing.url.path, "/internal/gol/runtime")
            bodies.append(outgoing.content)
            if len(bodies) == 1:
                return httpx.Response(503)
            return httpx.Response(
                200,
                json=lease().model_dump(by_alias=True)
                | {"contextId": "admitted-context"},
            )

        async with mock_gateway(
            transport,
            worker_key_path=self.worker_key_path,
        ) as client:
            self.assertEqual(
                await client.open(
                    WorkerCredential.request(), "private admission"
                ),
                lease(),
            )
        first, second = bodies
        self.assertEqual(first, second)

    async def test_gateway_error_correlates_only_valid_paired_headers(
        self,
    ) -> None:
        code = "x-galadril-error-code"
        occurrence = "x-galadril-error-occurrence-id"
        identifier = str(uuid4())
        cases = (
            {code: "access_denied"},
            {occurrence: identifier},
            {code: "Access denied", occurrence: identifier},
            {code: "access_denied", occurrence: "z" * 36},
        )
        for headers in cases:
            with self.subTest(headers=headers):
                async with mock_gateway(
                    lambda _, headers=headers: httpx.Response(
                        403, headers=headers
                    ),
                    worker_key_path=self.worker_key_path,
                ) as client:
                    with self.assertRaises(GolDenied) as failure:
                        await client.open(
                            WorkerCredential.request(), "private admission"
                        )
                self.assertIsNone(failure.exception.diagnostic_code)
                self.assertIsNone(failure.exception.occurrence_id)

    async def test_resume_requires_lineage_and_runs_outside_a_bound_scope(
        self,
    ) -> None:
        command = uuid4()
        request = WorkerCredential.request()
        resume_requests: list[dict[str, JsonValue]] = []

        def transport(outgoing: httpx.Request) -> httpx.Response:
            self.assertEqual(outgoing.url.path, "/internal/gol/runtime")
            body = _WIRE_OBJECT.validate_json(outgoing.content)
            if "lineage" not in body:
                return httpx.Response(
                    200,
                    json=lease().model_dump(mode="json", by_alias=True)
                    | {"contextId": "admitted-context"},
                )

            resume_requests.append(body)
            admission = "a" * 32 if len(resume_requests) == 1 else "incomplete"
            return httpx.Response(200, json={"admission": admission})

        async with mock_gateway(
            transport, worker_key_path=self.worker_key_path
        ) as client:
            manager = GolRuntimeManager(client)
            with self.assertRaises(GolDenied):
                await manager.resume(request, "", command)
            async with manager.bind(request, admission="server-admission"):
                with self.assertRaises(GolDenied):
                    await manager.resume(request, "lineage", command)
            self.assertEqual(resume_requests, [])

            self.assertEqual(
                await manager.resume(request, "lineage", command), "a" * 32
            )
            with self.assertRaises(GolUnavailable):
                await manager.resume(request, "lineage", command)

        scoped_resume = {
            "tenantId": "tenant-a",
            "pipelineId": "p",
            "pipelineRevisionId": "r",
            "blockId": "b",
            "sourceObjectId": "raw:tenant-a/source/object",
            "lineage": "lineage",
            "commandId": str(command),
        }
        self.assertEqual(resume_requests, [scoped_resume, scoped_resume])

    async def test_new_instance_ids_are_bound_to_the_admitted_source(
        self,
    ) -> None:
        import hashlib

        import galadril_ontology

        manager = GolRuntimeManager(Gateway())
        request = WorkerCredential.request()
        with self.assertRaises(GolDenied):
            galadril_ontology.scoped_instance_id("evt-one")
        async with manager.bind(request, admission="server-admission"):
            self.assertEqual(
                galadril_ontology.scoped_instance_id("evt-one"),
                "gol:"
                + hashlib.sha256(request.source_object_id.encode()).hexdigest()
                + ":"
                + hashlib.sha256(b"evt-one").hexdigest(),
            )
            with self.assertRaises(GolDenied):
                galadril_ontology.scoped_instance_id("")

    async def test_missing_admission_never_opens_a_calculation(self) -> None:
        manager = GolRuntimeManager(Gateway())
        request = GolRequest(
            sourceObjectId="raw:tenant-a/source/object",
            tenantId="tenant-a",
            pipelineId="mail",
            pipelineRevisionId="revision",
            blockId="sink",
        )
        with self.assertRaises(GolDenied):
            async with manager.bind(request, admission=None):
                self.fail("Missing admission must not reach a handler")

    async def test_revocation_is_checked_for_each_actual_effect(self) -> None:
        gateway = Gateway()
        manager = GolRuntimeManager(gateway)
        request = GolRequest(
            sourceObjectId="raw:tenant-a/source/object",
            tenantId="tenant-a",
            pipelineId="mail",
            pipelineRevisionId="revision",
            blockId="sink",
        )
        writes: list[str] = []
        async with manager.bind(request, admission="server-admission"):
            selected = active_gol_lease()
            assert selected is not None
            self.assertEqual(selected.symbols[0].kind, GolSymbolKind.ENTITY)
            async with manager.protected(
                (
                    GolEffect(
                        operation="write",
                        target="communication.mail::Message",
                        destination="eskg",
                        purpose="persistence",
                        proposal={"subject": "approved"},
                        instanceId="message-one",
                    ),
                )
            ):
                writes.append("committed")
            gateway.allowed = False
            with self.assertRaises(GolDenied):
                async with manager.protected(
                    (
                        GolEffect(
                            operation="write",
                            target="communication.mail::Message",
                            destination="eskg",
                            purpose="persistence",
                            proposal={"subject": "approved"},
                            instanceId="message-one",
                        ),
                    )
                ):
                    writes.append("forbidden")
        self.assertEqual(writes, ["committed"])
        self.assertEqual(gateway.calls, 2)
        self.assertIsNone(active_gol_lease())

    async def test_inherited_child_cannot_reuse_a_completed_effect_scope(
        self,
    ) -> None:
        import asyncio

        gateway = Gateway()
        manager = GolRuntimeManager(gateway)
        request = WorkerCredential.request()
        resume = asyncio.Event()
        effects = (
            GolEffect(
                operation="write",
                target="communication.mail::Message",
                destination="eskg",
                purpose="persistence",
                proposal={"subject": "approved"},
                instanceId="message-one",
            ),
        )
        writes: list[str] = []

        async def child() -> None:
            await resume.wait()
            with self.assertRaises(GolDenied):
                async with manager.protected(effects):
                    writes.append("forbidden")

        async with manager.bind(request, admission="server-admission"):
            async with manager.protected(effects):
                task = asyncio.create_task(child())
            resume.set()
            await task
        self.assertEqual(writes, [])
        self.assertEqual(gateway.calls, 1)

    async def test_inherited_calculation_expires_when_its_owner_exits(
        self,
    ) -> None:
        import asyncio

        gateway = Gateway()
        manager = GolRuntimeManager(gateway)
        effect = GolEffect(
            operation="write",
            target="communication.mail::Message",
            destination="eskg",
            purpose="persistence",
            proposal={"subject": "approved"},
            instanceId="message-one",
        )
        owner_exited = asyncio.Event()

        async def structured_child() -> None:
            self.assertEqual(active_gol_lease(), lease())
            async with protected_gol_effects((effect,)) as receipts:
                self.assertEqual(receipts, ("signed-receipt",))

        async def delayed_child() -> None:
            await owner_exited.wait()
            self.assertIsNone(active_gol_lease())
            with self.assertRaises(GolDenied):
                async with manager.protected((effect,)):
                    self.fail("An expired calculation cannot start a write")

        async with manager.bind(
            WorkerCredential.request(), admission="server-admission"
        ):
            async with asyncio.TaskGroup() as group:
                group.create_task(structured_child())
            delayed = asyncio.create_task(delayed_child())
        owner_exited.set()
        await delayed
        self.assertEqual(gateway.calls, 1)

    async def test_inherited_calculation_expires_while_awaiting_an_effect(
        self,
    ) -> None:
        import asyncio

        async def verify_expiration(*, read: bool) -> None:
            waiting, release = asyncio.Event(), asyncio.Event()

            async def wait_for_owner() -> None:
                waiting.set()
                await release.wait()

            class DelayedGateway(Gateway):
                @asynccontextmanager
                async def protected(
                    self,
                    request: GolRequest,
                    selected: GolLease,
                    admission: str,
                    *,
                    effects: Sequence[GolEffect],
                ) -> AsyncGenerator[tuple[str, ...], None]:
                    async with super().protected(
                        request, selected, admission, effects=effects
                    ) as receipts:
                        await wait_for_owner()
                        yield receipts

                @asynccontextmanager
                async def authorized_reads(
                    self,
                    request: GolRequest,
                    selected: GolLease,
                    admission: str,
                    *,
                    effects: Sequence[GolEffect],
                ) -> AsyncGenerator[tuple[bool, ...], None]:
                    await wait_for_owner()
                    yield (True,)

            manager = GolRuntimeManager(DelayedGateway())
            effects = (
                GolEffect(
                    operation="read" if read else "write",
                    target="communication.mail::Message",
                    destination="identity_state" if read else "eskg",
                    purpose="identity_resolution" if read else "persistence",
                    proposal={"subject": "approved"},
                    instanceId="message-one",
                    receipt="signed-value" if read else None,
                ),
            )

            async def child() -> None:
                effect_scope = (
                    manager.authorized_reads(effects)
                    if read
                    else manager.protected(effects)
                )
                with self.assertRaises(GolDenied):
                    async with effect_scope:
                        self.fail(
                            "Only a live calculation can enter an effect scope"
                        )

            try:
                async with manager.bind(
                    WorkerCredential.request(), admission="server-admission"
                ):
                    pending = asyncio.create_task(child())
                    await asyncio.wait_for(waiting.wait(), timeout=5)
            finally:
                release.set()
            await pending

        for read in (False, True):
            with self.subTest(read=read):
                await verify_expiration(read=read)

    async def test_projection_contains_no_admission_or_runtime_context(
        self,
    ) -> None:
        selected = lease()
        self.assertNotIn(
            "contextId", selected.projection().model_dump(by_alias=True)
        )

    async def test_cross_tenant_and_missing_target_never_enter_scope(
        self,
    ) -> None:
        class WrongTenant(Gateway):
            async def open(
                self, request: GolRequest, admission: str
            ) -> GolLease:
                return lease("tenant-b")

        request = GolRequest(
            sourceObjectId="raw:tenant-a/source/object",
            tenantId="tenant-a",
            pipelineId="p",
            pipelineRevisionId="r",
            blockId="b",
        )
        for manager, contract in (
            (GolRuntimeManager(WrongTenant()), GolBlockContract()),
            (
                GolRuntimeManager(Gateway()),
                GolBlockContract(
                    required_symbol_keys=("communication.mail::Hidden",)
                ),
            ),
        ):
            with self.assertRaises(GolDenied):
                async with manager.bind(
                    request, contract, admission="server-admission"
                ):
                    self.fail(
                        "Unavailable projections must never reach consumers"
                    )
            self.assertIsNone(active_gol_lease())

    async def test_client_bounds_response_and_hides_invalid_metadata(
        self,
    ) -> None:
        request = GolRequest(
            sourceObjectId="raw:tenant-a/source/object",
            tenantId="tenant-a",
            pipelineId="p",
            pipelineRevisionId="r",
            blockId="b",
        )
        for response in (
            httpx.Response(200, content=b"x" * (2 * 1024 * 1024 + 1)),
            httpx.Response(200, json={"secret_field_name": "hidden"}),
            httpx.Response(403, text="secret_field_name"),
        ):
            async with mock_gateway(
                lambda _, selected=response: selected,
                worker_key_path=self.worker_key_path,
            ) as client:
                with self.assertRaises((GolDenied, GolUnavailable)) as failure:
                    await client.open(request, "server-admission")
                self.assertNotIn("secret_field_name", str(failure.exception))

    async def test_legacy_symbol_identifiers_are_rejected(self) -> None:
        invalid = lease().model_dump()
        invalid["symbols"][0]["key"] = "legacy.object"
        with self.assertRaises(ValidationError):
            GolLease.model_validate({**invalid, "contextId": "server-context"})

    async def test_runtime_requests_require_an_exact_source_scope(self) -> None:
        with self.assertRaises(ValidationError):
            GolRequest.model_validate(
                {
                    "tenantId": "tenant-a",
                    "pipelineId": "p",
                    "pipelineRevisionId": "r",
                    "blockId": "b",
                }
            )

    async def test_writes_require_a_business_proposal(self) -> None:
        manager = GolRuntimeManager(Gateway())
        request = GolRequest(
            tenantId="tenant-a",
            pipelineId="p",
            pipelineRevisionId="r",
            blockId="b",
            sourceObjectId="raw:tenant-a/source/object",
        )
        async with manager.bind(request, admission="server-admission"):
            with self.assertRaises(GolDenied):
                async with manager.protected(
                    (
                        GolEffect(
                            operation="write",
                            target="communication.mail::Message",
                            destination="eskg",
                            purpose="persistence",
                            instanceId="message-one",
                        ),
                    )
                ):
                    self.fail("A missing proposal cannot reach I/O")

    async def test_state_effect_requires_a_live_matching_ontology_selector(
        self,
    ) -> None:
        gateway = Gateway()
        manager = GolRuntimeManager(gateway)
        request = WorkerCredential.request()
        target = "communication.mail::Message"

        def state_effect(tenant: str, *, derived: bool = False) -> GolEffect:
            return make_gol_state_effect(
                operation="write",
                tenant_id=tenant,
                destination="eskg",
                purpose="persistence",
                proposal={"length": 12},
                instance_id="message",
                derived=derived,
            )

        with self.assertRaises(GolDenied):
            state_effect(request.tenant_id)
        async with manager.bind(
            request,
            GolBlockContract(state_symbol_key=target),
            admission="server-admission",
        ):
            self.assertEqual(state_effect(request.tenant_id).target, target)
            with self.assertRaises(GolDenied):
                state_effect("tenant-b")
            with self.assertRaises(GolDenied):
                state_effect(request.tenant_id, derived=True)
        self.assertEqual(gateway.calls, 0)

    async def test_proposals_reject_non_json_or_excessive_values_before_network(
        self,
    ) -> None:
        request = GolRequest(
            tenantId="tenant-a",
            pipelineId="p",
            pipelineRevisionId="r",
            blockId="b",
            sourceObjectId="raw:tenant-a/source/object",
        )
        calls: list[str] = []

        def reject(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            raise AssertionError(
                "Invalid business values must not reach transport"
            )

        invalid_proposals: tuple[dict[str, JsonValue], ...] = (
            {"value": float("nan")},
            {"value": 1 << 128},
            {"value": "x" * (128 * 1024)},
        )
        for proposal in invalid_proposals:
            async with mock_gateway(
                reject,
                worker_key_path=self.worker_key_path,
            ) as client:
                with self.assertRaises(GolDenied):
                    async with client.protected(
                        request,
                        lease(),
                        "server-admission",
                        effects=(
                            GolEffect(
                                operation="write",
                                target="communication.mail::Message",
                                destination="eskg",
                                purpose="persistence",
                                proposal=proposal,
                                instanceId="message-one",
                            ),
                        ),
                    ):
                        self.fail("Invalid proposals cannot reach I/O")
        self.assertEqual(calls, [])

    async def test_missing_write_receipt_finishes_the_permit_as_a_failure(
        self,
    ) -> None:
        request = GolRequest(
            tenantId="tenant-a",
            pipelineId="p",
            pipelineRevisionId="r",
            blockId="b",
            sourceObjectId="raw:tenant-a/source/object",
        )
        effect = GolEffect(
            operation="write",
            target="communication.mail::Message",
            destination="eskg",
            purpose="persistence",
            proposal={"subject": "approved"},
            instanceId="message-one",
        )
        for finish_status in (200, 503):
            with self.subTest(finish_status=finish_status):
                requests: list[dict[str, JsonValue]] = []

                def transport(
                    outgoing: httpx.Request,
                    *,
                    requests: list[dict[str, JsonValue]] = requests,
                    finish_status: int = finish_status,
                ) -> httpx.Response:
                    self.assertEqual(outgoing.url.path, "/internal/gol/effect")
                    document = _WIRE_OBJECT.validate_json(outgoing.content)
                    requests.append(document)
                    if "completion" in document:
                        return httpx.Response(
                            finish_status, json={"allowed": True}
                        )
                    return httpx.Response(
                        200,
                        json={
                            "allowed": True,
                            "permit": "held",
                            "receipts": [None],
                        },
                    )

                async with mock_gateway(
                    transport, worker_key_path=self.worker_key_path
                ) as client:
                    with self.assertRaisesRegex(
                        GolDenied, "permit unavailable"
                    ):
                        async with client.protected(
                            request,
                            lease(),
                            "server-admission",
                            effects=(effect,),
                        ):
                            self.fail(
                                "An incomplete permit cannot authorize a write"
                            )

                self.assertEqual(len(requests), 2)
                begin, finish = requests
                scope = {
                    "tenantId": "tenant-a",
                    "pipelineId": "p",
                    "pipelineRevisionId": "r",
                    "blockId": "b",
                    "sourceObjectId": "raw:tenant-a/source/object",
                    "admission": "server-admission",
                    "contextId": "admitted-context",
                    "generationId": "generation-one",
                }
                self.assertEqual(
                    begin,
                    {
                        **scope,
                        "effects": [
                            effect.model_dump(
                                mode="json", by_alias=True, exclude_none=True
                            )
                        ],
                    },
                )
                self.assertEqual(
                    finish, {**scope, "completion": "held", "succeeded": False}
                )

    async def test_effect_batch_enforces_the_exact_encoded_byte_budget(
        self,
    ) -> None:
        request = WorkerCredential.request()
        selected = lease()

        def batch(first: str, second: str) -> tuple[GolEffect, ...]:
            return tuple(
                GolEffect(
                    operation="write",
                    target="communication.mail::Message",
                    destination="eskg",
                    purpose="persistence",
                    instanceId=f"message-{index}",
                    proposal={"text": value},
                )
                for index, value in enumerate((first, second))
            )

        empty_body = {
            **request.model_dump(by_alias=True),
            "admission": "server-admission",
            "contextId": selected.context_id,
            "generationId": selected.generation_id,
            "effects": [
                effect.model_dump(mode="json", by_alias=True, exclude_none=True)
                for effect in batch("", "")
            ],
        }
        overhead = len(
            json.dumps(
                empty_body, ensure_ascii=False, separators=(",", ":")
            ).encode()
        )
        remaining = 160 * 1024 - overhead
        first = "é" * (remaining // 4)
        second = "x" * (remaining - len(first.encode()))
        begin_lengths: list[int] = []

        def transport(outgoing: httpx.Request) -> httpx.Response:
            body = _WIRE_OBJECT.validate_json(outgoing.content)
            if "completion" in body:
                self.assertIs(body["succeeded"], True)
                return httpx.Response(200, json={"allowed": True})

            begin_lengths.append(len(outgoing.content))
            return httpx.Response(
                200,
                json={
                    "allowed": True,
                    "permit": "held",
                    "receipts": ["first-receipt", "second-receipt"],
                },
            )

        async with mock_gateway(
            transport, worker_key_path=self.worker_key_path
        ) as client:
            async with client.protected(
                request,
                selected,
                "server-admission",
                effects=batch(first, second),
            ) as receipts:
                self.assertEqual(receipts, ("first-receipt", "second-receipt"))
            with self.assertRaisesRegex(GolDenied, "batch exceeds limit"):
                async with client.protected(
                    request,
                    selected,
                    "server-admission",
                    effects=batch(first, second + "x"),
                ):
                    self.fail("An oversized batch cannot reach the Gateway")
        self.assertEqual(begin_lengths, [160 * 1024])

    async def test_mixed_effects_keep_receipts_in_request_order(self) -> None:
        effects = (
            GolEffect(
                operation="read",
                target="communication.mail::Message",
                destination="identity_state",
                purpose="identity_resolution",
                instanceId="message-one",
                proposal={"subject": "existing"},
                receipt="read-receipt",
            ),
            GolEffect(
                operation="write",
                target="communication.mail::Message",
                destination="eskg",
                purpose="persistence",
                instanceId="message-one",
                proposal={"subject": "approved"},
            ),
        )
        completions: list[JsonValue] = []

        def transport(outgoing: httpx.Request) -> httpx.Response:
            body = _WIRE_OBJECT.validate_json(outgoing.content)
            if "completion" in body:
                completions.append(body["succeeded"])
                return httpx.Response(200, json={"allowed": True})

            receipts = (
                [None, "write-receipt"]
                if not completions
                else ["read-receipt", None]
            )
            return httpx.Response(
                200,
                json={"allowed": True, "permit": "held", "receipts": receipts},
            )

        async with mock_gateway(
            transport, worker_key_path=self.worker_key_path
        ) as client:
            request = WorkerCredential.request()
            async with client.protected(
                request, lease(), "server-admission", effects=effects
            ) as receipts:
                self.assertEqual(receipts, (None, "write-receipt"))
            with self.assertRaises(GolDenied):
                async with client.protected(
                    request, lease(), "server-admission", effects=effects
                ):
                    self.fail(
                        "A receipt for the read does not authorize the write"
                    )
        self.assertEqual(completions, [True, False])

    async def test_misaligned_read_mask_finishes_without_releasing_values(
        self,
    ) -> None:
        effect = GolEffect(
            operation="read",
            target="communication.mail::Message",
            destination="identity_state",
            purpose="identity_resolution",
            instanceId="message-one",
            proposal={"length": 12},
            receipt="signed-value",
        )
        mismatched_masks: tuple[list[bool], ...] = ([], [True, False])
        for allowed_reads in mismatched_masks:
            with self.subTest(allowed_reads=allowed_reads):
                completions: list[JsonValue] = []

                def transport(
                    outgoing: httpx.Request,
                    *,
                    completions: list[JsonValue] = completions,
                    allowed_reads: list[bool] = allowed_reads,
                ) -> httpx.Response:
                    body = _WIRE_OBJECT.validate_json(outgoing.content)
                    if "completion" in body:
                        self.assertEqual(body["completion"], "read-permit")
                        completions.append(body["succeeded"])
                        return httpx.Response(200, json={"allowed": True})
                    self.assertIs(body["selectReadable"], True)
                    return httpx.Response(
                        200,
                        json={
                            "allowed": True,
                            "permit": "read-permit",
                            "receipts": [None],
                            "allowedReads": allowed_reads,
                        },
                    )

                async with mock_gateway(
                    transport, worker_key_path=self.worker_key_path
                ) as client:
                    with self.assertRaisesRegex(
                        GolDenied, "read selection unavailable"
                    ):
                        async with client.authorized_reads(
                            WorkerCredential.request(),
                            lease(),
                            "server-admission",
                            effects=(effect,),
                        ):
                            self.fail(
                                "A misaligned mask cannot authorize a read"
                            )
                self.assertEqual(completions, [False])


class WorkerCredential(unittest.IsolatedAsyncioTestCase):
    """Opaque job admission is insufficient without the trusted worker channel."""

    async def test_missing_worker_key_denies_before_network(self) -> None:
        calls: list[str] = []
        async with mock_gateway(
            lambda request: (
                calls.append(request.url.path) or httpx.Response(200)
            ),
        ) as client:
            with self.assertRaises(GolDenied):
                await client.open(self.request(), "server-admission")
        self.assertEqual(calls, [])

    async def test_invalid_worker_key_is_bounded_and_not_disclosed(
        self,
    ) -> None:
        for value in (b"", b"private-key", b"x" * 33, b"x" * 4096):
            with TemporaryDirectory() as directory:
                path = Path(directory) / "worker-key"
                path.write_bytes(value)
                calls: list[str] = []
                async with mock_gateway(
                    lambda request, calls=calls: (
                        calls.append(request.url.path) or httpx.Response(200)
                    ),
                    worker_key_path=path,
                ) as client:
                    with self.assertRaises(GolDenied) as failure:
                        await client.open(self.request(), "server-admission")
                    self.assertNotIn(directory, str(failure.exception))
                    self.assertNotIn("private-key", str(failure.exception))
                self.assertEqual(calls, [])

    async def test_both_routes_authenticate_and_refresh_the_operator_key(
        self,
    ) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "worker-key"
            path.write_bytes(bytes(range(32)))
            calls: list[tuple[str, str]] = []

            def response(request: httpx.Request) -> httpx.Response:
                calls.append(
                    (
                        request.url.path,
                        request.headers.get("x-galadril-gol-worker-key", ""),
                    )
                )
                if request.url.path.endswith("runtime"):
                    return httpx.Response(
                        200,
                        json={
                            **lease().model_dump(mode="json", by_alias=True),
                            "contextId": "admitted-context",
                        },
                    )
                if "effects" in _WIRE_OBJECT.validate_json(request.content):
                    return httpx.Response(
                        200,
                        json={
                            "allowed": True,
                            "permit": "held",
                            "receipts": [None],
                        },
                    )
                return httpx.Response(200, json={"allowed": True})

            async with mock_gateway(
                response,
                worker_key_path=path,
            ) as client:
                await client.open(self.request(), "server-admission")
                path.write_bytes(b"r" * 32)
                async with client.protected(
                    self.request(),
                    lease(),
                    "server-admission",
                    effects=(
                        GolEffect(
                            operation="transfer",
                            target="communication.mail::Message",
                            destination="kafka",
                            purpose="pipeline_dispatch",
                        ),
                    ),
                ):
                    pass
            self.assertEqual(
                calls,
                [
                    ("/internal/gol/runtime", bytes(range(32)).hex()),
                    ("/internal/gol/effect", (b"r" * 32).hex()),
                    ("/internal/gol/effect", (b"r" * 32).hex()),
                ],
            )
            self.assertNotIn((b"r" * 32).hex(), repr(client))

    async def test_gateway_unavailability_remains_retryable(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "worker-key"
            path.write_bytes(b"r" * 32)
            async with mock_gateway(
                lambda _: httpx.Response(503, text="private-backend-error"),
                worker_key_path=path,
            ) as client:
                with self.assertRaises(GolUnavailable) as failure:
                    await client.open(self.request(), "server-admission")
                self.assertNotIn(
                    "private-backend-error", str(failure.exception)
                )

    async def test_batch_permit_encloses_actual_io_and_completes_on_failure(
        self,
    ) -> None:
        async def run_case(fail: bool) -> None:
            with TemporaryDirectory() as directory:
                path = Path(directory) / "worker-key"
                path.write_bytes(b"t" * 32)
                messages: list[dict[str, JsonValue]] = []
                held = False

                def response(request: httpx.Request) -> httpx.Response:
                    nonlocal held
                    body = _WIRE_OBJECT.validate_json(request.content)
                    messages.append(body)
                    if "effects" in body:
                        held = True
                        return httpx.Response(
                            200,
                            json={
                                "allowed": True,
                                "permit": "opaque-permit",
                                "receipts": ["signed-receipt"],
                            },
                        )
                    self.assertEqual(body["completion"], "opaque-permit")
                    self.assertEqual(body["succeeded"], not fail)
                    held = False
                    return httpx.Response(200, json={"allowed": True})

                async with mock_gateway(
                    response,
                    worker_key_path=path,
                ) as client:
                    io: list[str] = []

                    async def perform() -> None:
                        async with client.protected(
                            self.request(),
                            lease(),
                            "server-admission",
                            effects=(
                                {
                                    "operation": "write",
                                    "target": "communication.mail::Message",
                                    "destination": "eskg",
                                    "purpose": "persistence",
                                    "instanceId": "message-one",
                                    "proposal": {"subject": "approved"},
                                },
                            ),
                        ) as receipts:
                            self.assertTrue(held)
                            self.assertEqual(receipts, ("signed-receipt",))
                            io.append("actual-write")
                            if fail:
                                raise RuntimeError("private-database-failure")

                    if fail:
                        with self.assertRaises(RuntimeError):
                            await perform()
                    else:
                        await perform()
                self.assertFalse(held)
                self.assertEqual(io, ["actual-write"])
                self.assertEqual(len(messages), 2)
                self.assertNotIn("private-database-failure", repr(messages))

        await run_case(False)
        await run_case(True)

    async def test_allow_without_permit_never_reaches_io(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "worker-key"
            path.write_bytes(b"t" * 32)
            async with mock_gateway(
                lambda _: httpx.Response(
                    200, json={"allowed": True, "receipts": ["signed"]}
                ),
                worker_key_path=path,
            ) as client:
                io: list[str] = []
                with self.assertRaises(GolDenied):
                    async with client.protected(
                        self.request(),
                        lease(),
                        "server-admission",
                        effects=(
                            {
                                "operation": "write",
                                "target": "communication.mail::Message",
                                "destination": "eskg",
                                "purpose": "persistence",
                                "instanceId": "message-one",
                                "proposal": {"subject": "approved"},
                            },
                        ),
                    ):
                        io.append("forbidden")
            self.assertEqual(io, [])

    async def test_cancellation_reports_failure_before_releasing_the_permit(
        self,
    ) -> None:
        import asyncio

        with TemporaryDirectory() as directory:
            path = Path(directory) / "worker-key"
            path.write_bytes(b"t" * 32)
            started = asyncio.Event()
            blocked = asyncio.Event()
            completed: list[bool] = []

            def response(request: httpx.Request) -> httpx.Response:
                body = _WIRE_OBJECT.validate_json(request.content)
                if "effects" in body:
                    return httpx.Response(
                        200,
                        json={
                            "allowed": True,
                            "permit": "held",
                            "receipts": [None],
                        },
                    )
                succeeded = body["succeeded"]
                assert isinstance(succeeded, bool)
                completed.append(succeeded)
                return httpx.Response(200, json={"allowed": True})

            async with mock_gateway(
                response,
                worker_key_path=path,
            ) as client:

                async def run() -> None:
                    async with client.protected(
                        self.request(),
                        lease(),
                        "server-admission",
                        effects=(
                            {
                                "operation": "transfer",
                                "target": "communication.mail::Message",
                                "destination": "kafka",
                                "purpose": "pipeline_dispatch",
                            },
                        ),
                    ):
                        started.set()
                        await blocked.wait()

                task = asyncio.create_task(run())
                await started.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertEqual(completed, [False])

    @staticmethod
    def request() -> GolRequest:
        return GolRequest(
            tenantId="tenant-a",
            pipelineId="p",
            pipelineRevisionId="r",
            blockId="b",
            sourceObjectId="raw:tenant-a/source/object",
        )


if __name__ == "__main__":
    unittest.main()
