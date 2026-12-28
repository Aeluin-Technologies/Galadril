"""A requested encoder never substitutes for the observed native execution."""

import time
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from galadril_inference.models.embedding.qwen_vl import (
    Qwen3VLEmbeddingModel,
    QwenObservation,
)
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from galadril_scribe.retrieval_api import install_documents
from galadril_scribe.retrieval_benchmarks import (
    LocalEmbeddings,
    ProfiledEmbeddings,
    observed_encoder,
)
from galadril_scribe.retrieval_contracts import EmbeddedTexts, EmbedTexts
from galadril_scribe.retrieval_runtime import DocumentRuntime


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def observation(instruction: str) -> QwenObservation:
    return QwenObservation(
        model="fixture",
        revision="v1",
        artifact_sha256="b" * 64,
        processor="fixture-processor",
        image_processor="fixture-images",
        torch_version="1",
        transformers_version="1",
        tokenizer="fixture-tokenizer",
        precision="bf16",
        dimensions=1024,
        instruction=instruction,
    )


type Calls = list[tuple[str, bool, bytes | None]]


@pytest.fixture
def native_calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    """Replace the heavyweight native boundary while retaining the real dispatcher."""
    calls: Calls = []

    def load(_model: Qwen3VLEmbeddingModel, _path: str) -> None:
        """Avoid native model downloads."""

    def observed(model: Qwen3VLEmbeddingModel) -> QwenObservation:
        return observation(model.instruction)

    def embed(
        _model: Qwen3VLEmbeddingModel,
        text: str,
        *,
        query: bool,
        image: bytes | None,
    ) -> tuple[float, ...]:
        calls.append((text, query, image))
        return (1.0,) + (0.0,) * 1023

    monkeypatch.setattr(Qwen3VLEmbeddingModel, "load", load)
    monkeypatch.setattr(
        Qwen3VLEmbeddingModel, "observation", property(observed)
    )
    monkeypatch.setattr(Qwen3VLEmbeddingModel, "embed", embed)
    return calls


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = FastAPI()
    role_instructions = {
        "query": "query",
        "index": "index",
        "stale": "replacement",
    }
    runtime = DocumentRuntime(
        embedder=ProfiledEmbeddings(
            LocalEmbeddings("unused"),
            {
                observed_encoder(
                    observation(role)
                ).execution_id: LocalEmbeddings(
                    "unused", instruction=instruction
                )
                for role, instruction in role_instructions.items()
            },
        )
    )
    install_documents(app, runtime)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://scribe"
        ) as session:
            yield session
    finally:
        await runtime.close()


@pytest.mark.anyio
@pytest.mark.parametrize("purpose", ["document", "entity"])
async def test_asymmetric_approved_executions(
    client: httpx.AsyncClient, native_calls: Calls, purpose: str
) -> None:
    for is_query, role in ((False, "index"), (True, "query")):
        actual = observed_encoder(observation(role))
        response = await client.post(
            "/documents/embed",
            json={
                "texts": ["synthetic input"],
                "purpose": purpose,
                "query": is_query,
                "execution_id": actual.execution_id,
            },
        )
        response.raise_for_status()
        result = EmbeddedTexts.model_validate_json(response.content)
        assert result.encoder == actual
        assert result.profile_id == actual.execution_id
        assert len(result.vectors[0]) == 1024
    assert native_calls == [
        ("synthetic input", False, None),
        ("synthetic input", True, None),
    ]


@pytest.mark.anyio
async def test_entity_input_rejected_before_execution(
    client: httpx.AsyncClient, native_calls: Calls
) -> None:
    index = observed_encoder(observation("index"))
    for extra in (
        {},
        {"execution_id": None},
        {"execution_id": "A" * 64},
        {"execution_id": index.execution_id, "profile_id": "a" * 64},
        {"execution_id": index.execution_id, "texts": ["one", "two"]},
        {"execution_id": index.execution_id, "query": "false"},
        {"execution_id": index.execution_id, "images": ["YQ=="]},
    ):
        rejected = await client.post(
            "/documents/embed",
            json={"texts": ["synthetic input"], "purpose": "entity", **extra},
        )
        assert rejected.status_code == 422
        assert "synthetic input" not in rejected.text
    assert not native_calls


@pytest.mark.anyio
async def test_stale_or_unknown_execution_never_uses_legacy_model(
    client: httpx.AsyncClient, native_calls: Calls
) -> None:
    for execution_id in (
        "f" * 64,
        observed_encoder(observation("stale")).execution_id,
    ):
        denied = await client.post(
            "/documents/embed",
            json={"texts": ["synthetic input"], "execution_id": execution_id},
        )
        assert denied.status_code == 503
        assert execution_id not in denied.text
    assert not native_calls
    legacy = await client.post(
        "/documents/embed", json={"texts": ["synthetic input"], "query": True}
    )
    legacy.raise_for_status()
    assert '"encoder"' not in legacy.text
    assert native_calls == [("synthetic input", True, None)]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "vector",
    [(1.0,), (0.0,) * 1024, (1.0,) * 1024],
    ids=["short", "zero", "unnormalized"],
)
async def test_profiled_vectors_require_declared_shape_and_norm(
    vector: tuple[float, ...],
) -> None:
    encoder = observed_encoder(observation("index"))

    class Invalid:
        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            return EmbeddedTexts(
                profile_id=encoder.execution_id,
                encoder=encoder,
                vectors=(vector,),
            )

    runtime = DocumentRuntime(embedder=Invalid())
    with pytest.raises(ValueError):
        await runtime.embed(
            EmbedTexts(
                texts=("test",),
                purpose="entity",
                execution_id=encoder.execution_id,
            )
        )
    await runtime.close()


@pytest.mark.anyio
@pytest.mark.parametrize("missing", [True, False])
async def test_missing_and_wrong_observation_cannot_enter_document_memory(
    missing: bool,
) -> None:
    expected = observed_encoder(observation("index"))
    actual: Encoder | None = (
        None if missing else observed_encoder(observation("other"))
    )

    class Invalid:
        async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
            return EmbeddedTexts(
                profile_id=expected.execution_id
                if actual is None
                else actual.execution_id,
                encoder=actual,
                vectors=((1.0,) + (0.0,) * 1023,),
            )

    runtime = DocumentRuntime(embedder=Invalid())
    with pytest.raises(ValueError):
        await runtime.embed(
            EmbedTexts(
                texts=("test",),
                purpose="document",
                execution_id=expected.execution_id,
            )
        )
    await runtime.close()


@pytest.mark.anyio
async def test_profiled_document_batch_is_multimodal_and_uncached(
    client: httpx.AsyncClient, native_calls: Calls
) -> None:
    index = observed_encoder(observation("index"))
    for _ in range(2):
        response = await client.post(
            "/documents/embed",
            json={
                "texts": ["first", "second"],
                "images": [None, "YQ=="],
                "execution_id": index.execution_id,
            },
        )
        response.raise_for_status()
        assert (
            EmbeddedTexts.model_validate_json(response.content).encoder == index
        )
    assert native_calls == [("first", False, None), ("second", False, b"a")] * 2


@pytest.mark.anyio
async def test_vision_admits_only_correlated_pinned_entity_index_requests(
    client: httpx.AsyncClient, native_calls: Calls
) -> None:
    pin = observed_encoder(observation("index"))
    body = {
        "texts": ["evidence"],
        "purpose": "entity",
        "execution_id": pin.execution_id,
    }
    headers = {
        "x-galadril-effect-request-id": "a" * 32,
        "x-galadril-effect-deadline": str(time.time_ns() // 1_000_000 + 10000),
    }
    missing = await client.post("/pipeline/embed", json=body)
    assert missing.status_code == 422
    for extra in (
        {"query": True},
        {"purpose": "document"},
        {"execution_id": None},
    ):
        rejected = await client.post(
            "/pipeline/embed", json={**body, **extra}, headers=headers
        )
        assert rejected.status_code == 422
    assert not native_calls
    result = await client.post("/pipeline/embed", json=body, headers=headers)
    result.raise_for_status()
    assert result.headers["x-galadril-effect-complete-id"] == "a" * 32
    assert EmbeddedTexts.model_validate_json(result.content).encoder == pin


@pytest.mark.anyio
async def test_api_graph_requires_a_profile_and_never_reuses_previous_evidence(
    client: httpx.AsyncClient, native_calls: Calls
) -> None:
    request = {
        "query": "question",
        "passages": [{"id": "a" * 64, "text": "evidence"}],
        "strategy": "hipporag2",
        "recognized": {"indices": list[int]()},
    }
    missing = await client.post("/documents/rank", json=request)
    assert missing.status_code == 422
    assert not native_calls
    profile = EmbeddingProfile.create(
        query=observed_encoder(observation("query")),
        index=observed_encoder(observation("index")),
        dimension=1024,
        metric="cosine",
    )
    # A valid profile must not let clients select a private graph cache.
    for field in ("scope", "private_graph_scope"):
        forged = await client.post(
            "/documents/rank",
            json={
                **request,
                "embedding_profile": profile.model_dump(mode="json"),
                field: {
                    "tenant": "foreign",
                    "permission_revision": "a" * 32,
                    "evidence_revision": "b" * 32,
                },
            },
        )
        assert forged.status_code == 422
        assert not native_calls
    for _ in range(2):
        result = await client.post(
            "/documents/rank",
            json={
                **request,
                "embedding_profile": profile.model_dump(mode="json"),
            },
        )
        result.raise_for_status()
    assert (
        native_calls
        == [("question", True, None), ("evidence", False, None)] * 2
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
