"""Parallel memory writes remain idempotent and cannot invent source bindings."""

import asyncio
import hashlib
import json
from collections.abc import AsyncGenerator, Sequence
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
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand, ResourceClass
from galadril_vision.adapters.memory import MemorySink, evidence_units
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.config import VisionConfig
from pydantic import JsonValue


def test_units_are_bounded_stable_and_tenant_qualified() -> None:
    raw: dict[str, JsonValue] = {
        "content": "Résumé " * 1000,
        "metadata": {
            "subject": "Meeting",
            "sender": "alice@example.org",
            "password": "hidden",
        },
    }
    first = evidence_units("tenant_a", "record", raw)
    assert first == evidence_units("tenant_a", "record", raw)
    assert first[0]["id"] != evidence_units("tenant_b", "record", raw)[0]["id"]
    assert all(len(unit["text"]) <= 2048 for unit in first)
    with pytest.raises(ValueError):
        evidence_units("tenant_a", "record", {"content": "x" * 300000})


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

        config = MagicMock(
            spec=VisionConfig,
            connectors=MagicMock(scribe_endpoint="http://scribe:8090"),
            ontology_pipeline_id="mail",
            runtime_revision_id=(
                None if scenario == "missing-revision" else "a" * 32
            ),
        )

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
        command = PipelineCommand(
            correlation_id=uuid4(),
            pipeline="mail",
            tenant_id="tenant_a",
            step="memory",
            step_type=StepType.SINK,
            resource_class=ResourceClass.CPU,
            payload={
                "record": {
                    "record_id": "record",
                    "timestamp": "2026-10-26T00:00:00"
                    if scenario == "unscoped-time"
                    else "2026-10-26T00:00:00Z",
                    "raw_payload": {
                        "content": content,
                        "metadata": {
                            "sender": "alice@example.org",
                            "subject": "Meeting",
                        },
                    },
                }
            },
        )
        projection = GolLease(
            tenantId="tenant_b"
            if scenario == "foreign-admission"
            else "tenant_a",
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

    asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
