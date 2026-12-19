"""No inference input can leave the worker outside a matching transfer."""

import asyncio
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import galadril_ontology
import httpx
import pytest
from galadril_model_client import ModelClient
from galadril_ontology import GolEffect
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_REQUEST_HEADER,
    RemoteEffect,
)
from galadril_pipeline.config import PipelineStep, StepType
from galadril_vision.adapters import logical_model
from galadril_vision.application.errors import CommandProcessingError
from pydantic import JsonValue, TypeAdapter
from vision_scribe_fixtures import scribe_command, scribe_lease


@pytest.mark.parametrize(
    ("context", "budget"), ((512, 256), (1024, 512), (4096, 1024))
)
def test_generation_is_fenced_and_projects_only_approved_input(
    tmp_path: Path,
    context: int,
    budget: int,
) -> None:
    key = tmp_path / "key"
    key.write_bytes(bytes.fromhex("a" * 64))
    command = scribe_command().model_copy(
        update={"step": "answer", "step_type": StepType.INFERENCE}
    )
    step = PipelineStep.model_validate(
        {
            "step": "answer",
            "type": "inference",
            "ontology_required": True,
            "input_from": ["source"],
            "model_requirement": {
                "slot": "summary",
                "capability": "generation",
            },
            "params": {
                "retry_policy": {"max_retries": 0},
                "gol_transfer_symbol_key": "communication.mail::Message",
            },
        }
    )
    events: list[str] = []
    execution = {
        "tenant": "tenant_a",
        "slot": "summary",
        "capability": "generation",
        "model": "gen",
        "adapter": "openai",
        "deployment": "api",
        "revision": "r1",
        "profile_revision": "a" * 32,
        "provider": "vendor",
        "remote_weights_unverified": True,
        "origin": "tenant_default",
        "execution_id": "bd4c7996-71be-4b13-bb54-72960ba7f99a",
        "contract_sha256": "a" * 64,
    }

    @asynccontextmanager
    async def hold(
        effects: Sequence[GolEffect],
        *,
        tenant_id: str,
        remote_effect: RemoteEffect,
    ) -> AsyncGenerator[tuple[str, ...]]:
        assert tenant_id == command.tenant_id
        (effect,) = effects
        assert effect.operation == "transfer"
        assert effect.target == "communication.mail::Message"
        events.append("admitted")
        yield ()
        assert remote_effect.settled
        events.append("completed")

    def transport(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/resolve"):
            events.append("resolve")
            assert b"Hello" not in request.content
            return httpx.Response(
                200,
                json={
                    "execution": execution,
                    "target": {"kind": "remote"},
                    "definition": {
                        "id": "gen",
                        "model": "gen",
                        "capabilities": ["generation"],
                        "modalities": ["text"],
                        "input_schema": "text",
                        "output_schema": "text",
                        "max_batch": 1,
                        "context": context,
                        "streaming": False,
                        "partition": "none",
                        "composition": "single",
                    },
                },
            )
        events.append("execute")
        body = TypeAdapter(dict[str, JsonValue]).validate_json(request.content)
        assert body["input"] == {
            "messages": [{"role": "user", "content": "Hello"}],
            "max_tokens": budget,
            "temperature": 0.0,
        }
        assert b"alice@example.org" not in request.content
        return httpx.Response(
            200,
            headers={
                EFFECT_COMPLETE_HEADER: request.headers[EFFECT_REQUEST_HEADER]
            },
            json={"execution": execution, "output": {"text": "answer"}},
        )

    async def run() -> None:
        client = ModelClient(
            "http://gateway", key, httpx.MockTransport(transport)
        )
        with (
            patch.object(
                logical_model,
                "active_gol_source_object_id",
                return_value="source",
            ),
            patch.object(
                logical_model, "active_gol_lease", return_value=scribe_lease()
            ) as lease,
            patch.object(logical_model, "protected_gol_effects", new=hold),
            patch.object(ModelClient, "configured", return_value=client),
        ):
            adapter = logical_model.LogicalModelStep()
            result = await adapter.execute(command, step)
            data = result["data"]
            assert isinstance(data, dict)
            assert data["prediction"] == {"text": "answer"}
            assert data["model_execution"] == execution
            lease.return_value = scribe_lease("tenant_b")
            with pytest.raises(CommandProcessingError):
                await adapter.execute(command, step)

    asyncio.run(run())
    assert events == ["resolve", "admitted", "execute", "completed"]


def test_authenticated_client_refuses_a_foreign_active_calculation(
    tmp_path: Path,
) -> None:
    key = tmp_path / "key"
    key.write_bytes(b"a" * 32)

    def unexpected(request: httpx.Request) -> httpx.Response:
        pytest.fail("A foreign tenant reached admission")

    client = ModelClient("http://gateway", key, httpx.MockTransport(unexpected))
    with (
        patch.object(
            galadril_ontology,
            "active_gol_lease",
            return_value=scribe_lease("tenant_a"),
        ),
        pytest.raises(ValueError, match="unavailable"),
    ):
        asyncio.run(client.resolve("tenant_b", "generation", "summary"))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
