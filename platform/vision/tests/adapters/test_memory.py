"""Parallel memory writes remain idempotent and cannot invent source bindings."""

import asyncio
import hashlib
import json
import pickle
from collections.abc import AsyncGenerator, Callable, Coroutine, Sequence
from contextlib import asynccontextmanager, nullcontext
from typing import cast
from unittest.mock import MagicMock, patch
from uuid import uuid4

import httpx
import pytest
from galadril_ontology import (
    AuthorizedSymbol,
    GolEffect,
    GolLease,
    GolSymbolKind,
)
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_REQUEST_HEADER,
    RemoteEffect,
)
from galadril_ontology.errors import GolUnavailable
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_vision.adapters.memory import MemorySink, evidence_units
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.config import VisionConfig
from galadril_vision.connectors.postgres.fence import (
    ExecutionFence,
    ExecutionFenceLost,
)
from pydantic import JsonValue


def _memory_config() -> VisionConfig:
    return VisionConfig.model_validate(
        {
            "name": "mail",
            "runtime_revision_id": "a" * 32,
            "connectors": {
                "kafka": {
                    "brokers": ["kafka:9092"],
                    "schema_registry": "http://schema-registry:8081",
                    "consumer_group": "vision-test",
                },
                "s3": {
                    "endpoint": "http://storage:9000",
                    "access_key": "test",
                    "secret_key": "test",
                    "region": "us-east-1",
                    "bucket": "raw",
                },
                "postgres": {
                    "database": "test",
                    "host": "postgres:5432",
                    "user": "test",
                    "password": "test",
                },
                "spicedb": {"endpoint": "spicedb:50051", "token": "test"},
                "scribe_endpoint": "http://scribe:8090",
            },
        }
    )


def test_memory_sink_is_transportable_before_the_first_command() -> None:
    encoded = pickle.dumps(MemorySink(_memory_config()))
    assert isinstance(cast(object, pickle.loads(encoded)), MemorySink)


def _memory_command(
    content: str = "Hello", *, timestamp: str = "2026-10-26T00:00:00Z"
) -> PipelineCommand:
    return PipelineCommand(
        correlation_id=uuid4(),
        pipeline="mail",
        tenant_id="tenant_a",
        step="memory",
        step_type=StepType.SINK,
        resource_class=ResourceClass.CPU,
        payload={
            "record": {
                "record_id": "record",
                "timestamp": timestamp,
                "raw_payload": {
                    "content": content,
                    "metadata": {
                        "evidence_v1": {
                            "originator": "alice@example.org",
                            "title": "Meeting",
                        },
                    },
                },
            }
        },
    )


def _memory_lease(tenant_id: str = "tenant_a") -> GolLease:
    return GolLease(
        tenantId=tenant_id,
        ontologyId="communication.mail",
        ontologyVersion="1.0.0",
        sourceRevision="s",
        generationId="g",
        contextId="server-context",
        symbols=(
            AuthorizedSymbol(
                key="communication.mail::Message",
                name="Message",
                kind=GolSymbolKind.ENTITY,
                version="1.0.0",
            ),
        ),
    )


def _memory_step() -> PipelineStep:
    return PipelineStep.model_validate(
        {
            "step": "memory",
            "type": "sink",
            "input_from": ["source"],
            "capability_id": "core.output.hipporag2",
            "params": {"gol_derived_symbol_key": "communication.mail::Message"},
        }
    )


class _TrackingTransport(httpx.MockTransport):
    """Records when the owning actor releases a pool and its idle connections."""

    def __init__(
        self,
        respond: Callable[
            [httpx.Request], Coroutine[None, None, httpx.Response]
        ],
        *,
        allow_close: asyncio.Event | None = None,
    ) -> None:
        super().__init__(respond)
        self._allow_close = allow_close
        self.closing = asyncio.Event()
        self.closed = asyncio.Event()

    async def aclose(self) -> None:
        self.closing.set()
        if self._allow_close is not None:
            await self._allow_close.wait()
        self.closed.set()


@pytest.fixture
def admitted_memory_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """Admit extraction without involving the real Gateway or Scribe."""

    @asynccontextmanager
    async def protected(
        _effects: Sequence[GolEffect], **_kwargs: object
    ) -> AsyncGenerator[tuple[str, ...]]:
        yield ("test-receipt",)

    monkeypatch.setattr(
        "galadril_vision.adapters.memory.active_gol_lease", _memory_lease
    )
    monkeypatch.setattr(
        "galadril_vision.adapters.memory.protected_gol_effects", protected
    )


@pytest.mark.usefixtures("admitted_memory_transport")
def test_actor_reuses_owned_http_until_idle_and_then_opens_another_pool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        opened: list[_TrackingTransport] = []
        client_type = httpx.AsyncClient
        allow_close = asyncio.Event()

        async def respond(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(503)

        def open_client(
            *, timeout: httpx.Timeout, follow_redirects: bool, trust_env: bool
        ) -> httpx.AsyncClient:
            assert not trust_env
            transport = _TrackingTransport(
                respond, allow_close=allow_close if not opened else None
            )
            opened.append(transport)
            return client_type(
                timeout=timeout,
                follow_redirects=follow_redirects,
                transport=transport,
            )

        monkeypatch.setattr(
            "galadril_vision.adapters.memory.httpx.AsyncClient", open_client
        )
        monkeypatch.setattr(
            "galadril_vision.adapters.memory._HTTP_IDLE_SECONDS", 0.01
        )
        sink = MemorySink(_memory_config())
        assert opened == []
        step = _memory_step()

        for _ in range(2):
            with pytest.raises(CommandProcessingError):
                await sink.execute(_memory_command(), step)
        (first,) = opened
        await asyncio.wait_for(first.closing.wait(), timeout=1.0)
        waiting = asyncio.create_task(sink.execute(_memory_command(), step))
        try:
            await asyncio.sleep(0)
            assert opened == [first]
            assert not waiting.done()
        finally:
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
            allow_close.set()
        await asyncio.wait_for(first.closed.wait(), timeout=1.0)

        with pytest.raises(CommandProcessingError):
            await sink.execute(_memory_command(), step)
        (previous, replacement) = opened
        assert previous is first
        await asyncio.wait_for(replacement.closed.wait(), timeout=1.0)

    asyncio.run(run())


@pytest.mark.usefixtures("admitted_memory_transport")
def test_cancellation_releases_only_the_last_http_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> None:
        started = asyncio.Event()
        held = asyncio.Event()
        client_type = httpx.AsyncClient
        opens = 0

        async def respond(_request: httpx.Request) -> httpx.Response:
            if not started.is_set():
                started.set()
                await held.wait()
            return httpx.Response(503)

        transport = _TrackingTransport(respond)

        def open_client(
            *, timeout: httpx.Timeout, follow_redirects: bool, trust_env: bool
        ) -> httpx.AsyncClient:
            nonlocal opens
            assert not trust_env
            opens += 1
            return client_type(
                timeout=timeout,
                follow_redirects=follow_redirects,
                transport=transport,
            )

        monkeypatch.setattr(
            "galadril_vision.adapters.memory.httpx.AsyncClient", open_client
        )
        monkeypatch.setattr(
            "galadril_vision.adapters.memory._HTTP_IDLE_SECONDS", 0
        )
        sink = MemorySink(_memory_config())
        step = _memory_step()
        task = asyncio.create_task(sink.execute(_memory_command(), step))
        try:
            await asyncio.wait_for(started.wait(), timeout=1.0)
            with pytest.raises(CommandProcessingError):
                await sink.execute(_memory_command(), step)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert opens == 1
            assert not transport.closed.is_set()
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

        await asyncio.wait_for(transport.closed.wait(), timeout=1.0)

    asyncio.run(run())


def test_units_are_bounded_stable_and_tenant_qualified() -> None:
    raw: dict[str, JsonValue] = {
        "content": "Résumé " * 1000,
        "metadata": {
            "evidence_v1": {
                "title": "Meeting",
                "originator": "alice@example.org",
            },
            "password": "hidden",
        },
    }
    first = evidence_units("tenant_a", "record", raw)
    assert "Meeting" in first[0]["text"] and "hidden" not in first[0]["text"]
    assert first == evidence_units("tenant_a", "record", raw)
    assert first[0]["id"] != evidence_units("tenant_b", "record", raw)[0]["id"]
    assert all(len(unit["text"]) <= 2048 for unit in first)
    with pytest.raises(ValueError):
        evidence_units("tenant_a", "record", {"content": "x" * 300000})


@pytest.mark.parametrize(
    ("stale_claim", "confirmed"), [(False, True), (True, True), (False, False)]
)
def test_native_memory_commits_a_replay_receipt_with_evidence(
    monkeypatch: pytest.MonkeyPatch, stale_claim: bool, confirmed: bool
) -> None:
    async def run() -> None:
        command = _memory_command().model_copy(
            update={"pipeline": "tenant_a/mail/" + "a" * 32}
        )
        fence = ExecutionFence.for_command(
            tenant_id=command.tenant_id,
            pipeline_identity=command.pipeline,
            publication_revision="a" * 32,
            step=command.step,
            command_id=command.event_id,
            attempt=command.attempt,
            lease_token=uuid4(),
            admission="accepted",
        )
        stages: list[str] = []
        active: GolEffect | None = None

        @asynccontextmanager
        async def hold(
            effects: Sequence[GolEffect],
            *,
            tenant_id: str,
            remote_effect: RemoteEffect | None = None,
        ) -> AsyncGenerator[tuple[str, ...]]:
            nonlocal active
            assert tenant_id == command.tenant_id
            assert active is None
            (active,) = effects
            stages.append(active.operation)
            assert (remote_effect is not None) == (
                active.operation == "transfer"
            )
            try:
                yield ("receipt",)
            finally:
                active = None

        def respond(request: httpx.Request) -> httpx.Response:
            assert active is not None and active.operation == "transfer"
            assert request.headers.get("x-galadril-effect-deadline")
            assert request.url.host == "scribe"
            proof = (
                {EFFECT_COMPLETE_HEADER: request.headers[EFFECT_REQUEST_HEADER]}
                if confirmed
                else {}
            )
            if request.url.path == "/documents/extract":
                data = cast("dict[str, JsonValue]", json.loads(request.content))
                passages = cast("list[dict[str, JsonValue]]", data["passages"])
                return httpx.Response(
                    200,
                    headers=proof,
                    json={
                        "passages": [
                            {"id": passage["id"]} for passage in passages
                        ]
                    },
                )
            assert request.url.path == "/documents/embed"
            return httpx.Response(
                200,
                headers=proof,
                json={"profile_id": "a" * 64, "vectors": [[0.1, 0.2]]},
            )

        async def write(
            _statement: str, rows: list[tuple[object, ...]]
        ) -> None:
            assert active is not None and active.operation == "write"
            assert len(rows) == 1
            stages.append("rows")

        cursor = MagicMock(executemany=write)
        connection = MagicMock(
            cursor=MagicMock(return_value=nullcontext(cursor))
        )

        @asynccontextmanager
        async def tenant_connection(
            tenant_id: str,
            *,
            execution_fence: ExecutionFence,
            effect_deadline: float,
        ) -> AsyncGenerator[MagicMock]:
            assert active is not None and active.operation == "write"
            assert tenant_id == command.tenant_id
            assert execution_fence == fence
            remaining = effect_deadline - asyncio.get_running_loop().time()
            assert 0 < remaining <= 20
            if stale_claim:
                raise ExecutionFenceLost()
            yield connection
            assert active is not None and active.operation == "write"
            stages.append("commit")

        async def record_result(
            self: ExecutionFence, conn: object, result: dict[str, JsonValue]
        ) -> None:
            assert self == fence and conn is connection
            assert active is not None and active.operation == "write"
            assert result == {"indexed_units": 1}
            stages.append("receipt")

        monkeypatch.setattr(ExecutionFence, "record_result", record_result)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as http:
            sink = MemorySink(_memory_config(), http=http)
            with (
                patch(
                    "galadril_vision.adapters.memory.active_gol_lease",
                    _memory_lease,
                ),
                patch(
                    "galadril_vision.adapters.memory.protected_gol_effects",
                    hold,
                ),
                patch(
                    "galadril_vision.adapters.memory.scoped_instance_id",
                    side_effect=str,
                ),
                patch(
                    "galadril_vision.adapters.memory.get_pg_stores",
                    return_value=(
                        MagicMock(tenant_connection=tenant_connection),
                        None,
                        None,
                    ),
                ),
            ):
                if not confirmed:
                    with pytest.raises(GolUnavailable):
                        await sink.execute(
                            command, _memory_step(), execution_fence=fence
                        )
                    assert stages == ["transfer"]
                elif stale_claim:
                    with pytest.raises(ExecutionFenceLost):
                        await sink.execute(
                            command, _memory_step(), execution_fence=fence
                        )
                    assert stages == ["transfer", "transfer", "write"]
                else:
                    output = await sink.execute(
                        command, _memory_step(), execution_fence=fence
                    )
                    assert output == {"indexed_units": 1}
                    assert stages == [
                        "transfer",
                        "transfer",
                        "write",
                        "rows",
                        "receipt",
                        "commit",
                    ]
            await sink.close()
            assert not http.is_closed

    asyncio.run(run())


@pytest.mark.parametrize(
    "scenario",
    [
        "valid",
        "published-origin",
        "forged",
        "duplicate",
        "duplicate-later-batch",
        "missing-target",
        "missing-receipt",
        "missing-revision",
        "sql-retry",
        "missing-admission",
        "foreign-admission",
        "unscoped-time",
    ],
)
def test_memory_persists_only_after_complete_bound_extraction(
    scenario: str,
) -> None:
    async def run() -> None:
        held = False
        requests: list[str] = []
        saved_rows: list[tuple[object, ...]] = []
        staged_rows: list[tuple[object, ...]] = []
        writes: list[list[tuple[object, ...]]] = []
        transaction_outcomes: list[str] = []
        facts = [
            {"subject": "Alice", "predicate": "attended", "object": "Meeting"}
        ]

        @asynccontextmanager
        async def protected(
            effects: Sequence[GolEffect], **_kwargs: object
        ) -> AsyncGenerator[tuple[str, ...]]:
            nonlocal held
            held = True
            try:
                if (
                    scenario == "missing-receipt"
                    and effects[0].operation == "write"
                ):
                    yield ("",)
                else:
                    yield tuple("signed-receipt" for _ in effects)
            finally:
                held = False

        def respond(request: httpx.Request) -> httpx.Response:
            operation = request.url.path.rsplit("/", 1)[-1]
            requests.append(operation)
            assert held, "LLM I/O escaped its effect boundary"
            data = cast("dict[str, JsonValue]", json.loads(request.content))
            if operation == "extract":
                passages = cast("list[dict[str, JsonValue]]", data["passages"])
                response_passages = [
                    {
                        "id": "f" * 64
                        if scenario == "forged"
                        else passage["id"],
                        "facts": facts,
                    }
                    for passage in passages
                ]
                if scenario == "duplicate" or (
                    scenario == "duplicate-later-batch" and len(passages) == 1
                ):
                    response_passages.extend(response_passages[:1])
                return httpx.Response(200, json={"passages": response_passages})
            texts = data["texts"]
            assert isinstance(texts, list)
            return httpx.Response(
                200,
                json={
                    "profile_id": "a" * 64,
                    "vectors": [[0.1, 0.2] for _ in texts],
                },
            )

        config = _memory_config()
        if scenario == "missing-revision":
            config = config.model_copy(update={"runtime_revision_id": None})

        async def write(
            _statement: str, rows: list[tuple[object, ...]]
        ) -> None:
            assert held, "SQL I/O escaped its effect boundary"
            writes.append(rows)
            if scenario == "sql-retry" and len(writes) == 1:
                staged_rows.extend(rows[:1])
                raise RuntimeError("Storage write interrupted")
            staged_rows.extend(rows)

        cursor = MagicMock(executemany=write)
        connection = MagicMock(
            cursor=MagicMock(return_value=nullcontext(cursor))
        )

        @asynccontextmanager
        async def tenant_connection(
            tenant_id: str,
        ) -> AsyncGenerator[MagicMock]:
            assert tenant_id == "tenant_a"
            try:
                yield connection
            except RuntimeError as error:
                assert str(error) == "Storage write interrupted"
                assert held and len(staged_rows) == 1
                transaction_outcomes.append("rollback")
                raise
            else:
                assert held, "Commit escaped its effect boundary"
                saved_rows.extend(staged_rows)
                transaction_outcomes.append("commit")
            finally:
                staged_rows.clear()

        client = MagicMock(tenant_connection=tenant_connection)
        step = PipelineStep.model_validate(
            {
                "step": "memory",
                "type": "sink",
                "input_from": ["source"],
                "capability_id": "core.output.hipporag2",
                "origin": {
                    "pipeline_id": "published-mail",
                    "revision_id": "b" * 32,
                    "block_id": "memory",
                }
                if scenario == "published-origin"
                else None,
                "params": {}
                if scenario == "missing-target"
                else {"gol_derived_symbol_key": "communication.mail::Message"},
            }
        )
        content = "Hello"
        if scenario == "duplicate-later-batch":
            content = "x" * (2048 * 8)
        elif scenario == "sql-retry":
            content = "x" * 2048
        command = _memory_command(
            content,
            timestamp="2026-10-26T00:00:00"
            if scenario == "unscoped-time"
            else "2026-10-26T00:00:00Z",
        )
        projection = _memory_lease(
            "tenant_b" if scenario == "foreign-admission" else "tenant_a",
        )

        def scope_id(value: str) -> str:
            return f"scoped-{value}"

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as http:
            sink = MemorySink(config, http=http)

            with (
                patch(
                    "galadril_vision.adapters.memory.protected_gol_effects",
                    side_effect=protected,
                    create=True,
                ),
                patch(
                    "galadril_vision.adapters.memory.active_gol_lease",
                    return_value=None
                    if scenario == "missing-admission"
                    else projection,
                ),
                patch(
                    "galadril_vision.adapters.memory.scoped_instance_id",
                    new=scope_id,
                ),
                patch(
                    "galadril_vision.adapters.memory.get_pg_stores",
                    return_value=(client, None, None),
                ),
            ):
                if scenario == "sql-retry":
                    with pytest.raises(
                        CommandProcessingError,
                        match="Evidence indexing unavailable",
                    ):
                        await sink.execute(command, step)
                    assert not held
                    assert saved_rows == []
                    assert transaction_outcomes == ["rollback"]

                    result = await sink.execute(command, step)
                    assert not held
                    assert result["indexed_units"] == 2
                    assert transaction_outcomes == ["rollback", "commit"]
                    assert len(writes) == 2
                    assert saved_rows == writes[0] == writes[1]
                elif scenario not in {"valid", "published-origin"}:
                    with pytest.raises(CommandProcessingError):
                        await sink.execute(command, step)
                    assert saved_rows == []
                    if scenario in {
                        "missing-target",
                        "missing-admission",
                        "missing-revision",
                        "foreign-admission",
                        "unscoped-time",
                    }:
                        assert requests == []
                    if scenario in {"forged", "duplicate"}:
                        assert requests == ["extract"]
                    if scenario == "duplicate-later-batch":
                        assert requests == ["extract", "embed", "extract"]
                else:
                    result = await sink.execute(command, step)
                    assert result["indexed_units"] == 1
                    (saved,) = saved_rows
                    assert saved[0] == "tenant_a"
                    assert saved[3] == "scoped-evt_record"
                    if scenario == "published-origin":
                        assert saved[-2:] == ("published-mail", "b" * 32)
                    else:
                        assert saved[-2:] == ("mail", "a" * 32)
                    metadata, facts_json = saved[7], saved[8]
                    assert isinstance(metadata, str)
                    assert isinstance(facts_json, str)
                    provenance = cast(
                        "dict[str, JsonValue]", json.loads(metadata)
                    )
                    value = provenance["gol_value"]
                    assert isinstance(value, dict)
                    assert value["facts"] == facts
                    assert cast(object, json.loads(facts_json)) == facts
                    instance_id = provenance["gol_instance_id"]
                    assert isinstance(instance_id, str)
                    assert instance_id.startswith("scoped-memory:")
                    assert (
                        saved[2]
                        == hashlib.sha256(instance_id.encode()).hexdigest()
                    )
                    assert not held
            assert not http.is_closed

    asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
