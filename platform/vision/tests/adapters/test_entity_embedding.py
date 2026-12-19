"""Characterize the exact transfer and the observed index role."""

import asyncio
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx
import pytest
from galadril_ontology import GolEffect
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_REQUEST_HEADER,
    RemoteEffect,
)
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from galadril_vision.adapters.entity_embedding import EntityEmbeddingStep
from galadril_vision.application.errors import CommandProcessingError
from pydantic import JsonValue, TypeAdapter
from vision_scribe_fixtures import (
    broker,
    local_plan,
    scribe_command,
    scribe_config,
    scribe_lease,
)


def _profile(*, artifact: str = "b") -> EmbeddingProfile:
    """Use distinct query and index models in one approved space."""
    index = Encoder.observe(
        model="fixture/index",
        revision="1.0",
        artifact_sha256=artifact * 64,
        modalities=("image", "text"),
        preprocessing="resize",
        tokenizer="tokens",
        pooling="last",
        normalization="l2",
        parameters={},
        instruction="index",
    )
    query = Encoder.observe(
        model="fixture/query",
        revision="1.0",
        artifact_sha256="c" * 64,
        modalities=("text",),
        preprocessing="trim",
        tokenizer="tokens",
        pooling="mean",
        normalization="l2",
        parameters={},
        instruction="query",
    )
    return EmbeddingProfile.create(
        query=query, index=index, dimension=1024, metric="cosine"
    )


def test_entity_profile_is_owned_by_authorized_broker_transfer() -> None:
    """The worker forwards only inline text and never trusts caller profiles."""
    profile = _profile()
    index, query = profile.index, profile.query
    command = scribe_command().model_copy(
        update={"step": "embed", "step_type": StepType.INFERENCE}
    )
    command.payload["embedding_profile"] = "b" * 64
    step = PipelineStep.model_validate(
        {
            "step": "embed",
            "type": "inference",
            "model": "galadril_scribe.retrieval_models.ProfiledEmbeddings",
            "capability_id": "core.model.entity_embedding",
            "params": {
                "embedding_space_id": profile.space_id,
                "gol_transfer_symbol_key": "communication.mail::Message",
            },
            "input_from": ["source"],
            "ontology_required": True,
        }
    )
    calls = 0
    receipt = profile.model_dump_json()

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
        assert effect.destination == "llm"
        assert effect.purpose == "extraction"
        assert remote_effect is not None
        assert effect.embedding_space_id == profile.space_id
        yield (receipt,)

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        body = TypeAdapter(dict[str, JsonValue]).validate_json(request.content)
        assert body["tenant"] == command.tenant_id
        assert body["slot"] == "entity.embedding"
        if request.url.path == "/internal/models/resolve":
            assert "input" not in body
            return httpx.Response(
                200, json=local_plan(profile, command.tenant_id)
            )
        calls += 1
        assert request.url.path == "/internal/models/execute"
        assert body["input"] == {
            "images": [],
            "execution_id": index.execution_id,
            "texts": ["Hello"],
            "query": False,
            "purpose": "entity",
        }
        encoder = {3: query, 4: _profile(artifact="d").index}.get(calls, index)
        return httpx.Response(
            200,
            headers={
                EFFECT_COMPLETE_HEADER: request.headers[EFFECT_REQUEST_HEADER]
            },
            json={
                "execution": body["execution"],
                "output": {
                    "profile_id": encoder.execution_id,
                    "encoder": encoder.model_dump(mode="json"),
                    "vectors": [[1.0] + [0.0] * (2 if calls == 2 else 1023)],
                },
            },
        )

    async def run() -> None:
        nonlocal receipt
        with (
            patch(
                "galadril_vision.adapters.logical_model.active_gol_source_object_id",
                return_value="source",
            ),
            patch(
                "galadril_vision.adapters.logical_model.protected_gol_effects",
                new=hold,
            ),
            patch(
                "galadril_vision.adapters.logical_model.active_gol_lease",
                return_value=scribe_lease(),
            ) as lease,
        ):
            with broker(respond):
                adapter = EntityEmbeddingStep(scribe_config())
                with pytest.raises(CommandProcessingError):
                    await adapter.execute(
                        command,
                        step.model_copy(
                            update={
                                "params": step.params.model_copy(
                                    update={"embedding_space_id": "e" * 64}
                                )
                            }
                        ),
                    )
                result = await adapter.execute(command, step)
                data = result["data"]
                assert isinstance(data, dict)
                assert data["embedding_profile"] == profile.space_id
                assert data["embedding_execution_id"] == index.execution_id
                assert (
                    data["embedding_artifact_sha256"] == index.artifact_sha256
                )
                assert data["model_name"] == index.model
                assert data["model_version"] == index.revision
                # Wrong width, query role and a different loaded artifact.
                for _ in range(3):
                    with pytest.raises(CommandProcessingError):
                        await adapter.execute(command, step)
                receipt = EmbeddingProfile.create(
                    query=query, index=index, dimension=1024, metric="l2"
                ).model_dump_json()
                with pytest.raises(CommandProcessingError):
                    await adapter.execute(command, step)
                receipt = ""
                with pytest.raises(CommandProcessingError):
                    await adapter.execute(command, step)
                receipt = profile.model_dump_json()
                lease.return_value = scribe_lease("other")
                with pytest.raises(CommandProcessingError):
                    await adapter.execute(command, step)
                lease.return_value = scribe_lease()
                with pytest.raises(CommandProcessingError):
                    await adapter.execute(
                        command,
                        step.model_copy(update={"ontology_required": False}),
                    )
                for timestamp in ("", "unknown", "2026-10-01T00:00:00"):
                    malformed = scribe_command(timestamp=timestamp)
                    with pytest.raises(CommandProcessingError, match="input"):
                        await adapter.execute(
                            command.model_copy(
                                update={"payload": malformed.payload}
                            ),
                            step,
                        )
                assert calls == 4
                await adapter.close()

    asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
