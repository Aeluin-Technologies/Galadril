"""Embedding profiles cannot silently truncate, change pooling or advertise vision."""

import sys
import types
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from typing import Protocol

import pytest
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.embedding.qwen3 import Qwen3EmbeddingModel
from numpy import array, float32, linalg


class Context:
    def __init__(self, output: object) -> None:
        self.output = output
        self.inputs: list[str] = []
        self.fail_close = False
        self.close_calls = 0
        self.token_count = 4
        self.decode_prefix: Callable[[list[int]], bytes] = bytes

    def tokenize(
        self, text: bytes, *, add_bos: bool = True, special: bool = False
    ) -> list[int]:
        return list(range(self.token_count))

    def detokenize(self, tokens: list[int]) -> bytes:
        return self.decode_prefix(tokens)

    def embed(
        self,
        text: str | list[str],
        *,
        normalize: bool = False,
        truncate: bool = True,
    ) -> object:
        assert normalize is False and truncate is False
        self.inputs.extend([text] if isinstance(text, str) else text)
        return self.output

    def close(self) -> None:
        self.close_calls += 1
        if self.fail_close:
            raise RuntimeError("native close failed")


class ContextFactory(Protocol):
    def __call__(self, **kwargs: object) -> Context: ...


type LoadModel = Callable[[object, str], tuple[Qwen3EmbeddingModel, Context]]


def install_native_runtime(
    monkeypatch: pytest.MonkeyPatch,
    artifact: Path,
    native: ContextFactory,
) -> None:
    def download(**_kwargs: object) -> str:
        return str(artifact)

    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        types.SimpleNamespace(hf_hub_download=download),
    )
    monkeypatch.setitem(
        sys.modules, "llama_cpp", types.SimpleNamespace(Llama=native)
    )


@pytest.fixture
def artifact(tmp_path: Path) -> Path:
    path = tmp_path / "model.gguf"
    path.write_bytes(b"weights")
    return path


def test_pooled_native_batch_can_hold_the_complete_context(
    monkeypatch: pytest.MonkeyPatch, artifact: Path
) -> None:
    received: dict[str, object] = {}

    def native(**kwargs: object) -> Context:
        received.update(kwargs)
        return Context([1.0, 0.0])

    install_native_runtime(monkeypatch, artifact, native)
    instance = Qwen3EmbeddingModel()
    instance.load(str(artifact.parent), n_ctx=8192)

    assert received["n_batch"] == received["n_ubatch"] == 8192
    assert received.get("n_threads") is received.get("n_threads_batch") is None
    instance.load(str(artifact.parent), n_ctx=8192, threads=4)
    assert received["n_threads"] == received["n_threads_batch"] == 4
    for invalid in (False, 0, -1, 2**31):
        with pytest.raises(ModelLoadError):
            instance.load(str(artifact.parent), threads=invalid)
    instance.cleanup()


def test_historical_q6_artifacts_are_not_silently_replaced_by_another_space() -> (
    None
):
    assert Qwen3EmbeddingModel.artifact("0.6b", "q6_k") == (
        "batiai/Qwen3-Embedding-0.6B-GGUF",
        "Qwen3-Embedding-0.6B-Q6_K.gguf",
    )
    assert (
        Qwen3EmbeddingModel.artifact("8b", "q8_0")[0]
        == "Qwen/Qwen3-Embedding-8B-GGUF"
    )


@pytest.fixture
def model(
    monkeypatch: pytest.MonkeyPatch, artifact: Path
) -> Iterator[LoadModel]:
    instance = Qwen3EmbeddingModel()

    def load(output: object, mode: str) -> tuple[Qwen3EmbeddingModel, Context]:
        context = Context(output)

        def native(**_kwargs: object) -> Context:
            return context

        install_native_runtime(monkeypatch, artifact, native)
        instance.load(str(artifact.parent), embedding_mode=mode)
        return instance, context

    yield load
    instance.cleanup()


def test_query_instructions_and_document_vectors_share_explicit_profile(
    model: LoadModel,
) -> None:
    instance, context = model([3.0, 4.0], "pooled")
    result = instance.predict(
        PredictionRequest(
            model_name="qwen_embedding",
            features={
                "text": "appeal",
                "task": "Retrieve legal passages",
                "dimensions": 2,
            },
        )
    )
    assert result.prediction["embedding"] == pytest.approx([0.6, 0.8])
    assert context.inputs == [
        "Instruct: Retrieve legal passages\nQuery: appeal"
    ]
    assert result.prediction["pooling"] == "last"
    assert "vision" not in instance.meta().description.lower()
    assert "multimodal" not in instance.meta().description.lower()


def test_resident_batch_preserves_alignment_and_counts_input_tokens(
    model: LoadModel,
) -> None:
    instance, context = model([[3.0, 4.0], [0.0, 1.0], [3.0, 4.0]], "pooled")
    texts = ("first", "second", "first")
    results, tokens = instance.pooled_batch(
        texts, dimensions=2, instruction="retrieve"
    )
    assert tokens == context.token_count * 3
    assert context.inputs == [
        f"Instruct: retrieve\nQuery: {text}" for text in texts
    ]
    assert results[0] == results[2] == pytest.approx((0.6, 0.8))
    assert results[1] == (0.0, 1.0)
    context.output = [[1.0, 0.0]]
    with pytest.raises(ValueError):
        instance.pooled_batch(texts, dimensions=2, instruction="")
    context.token_count = 40000
    with pytest.raises(ValueError):
        instance.pooled_batch(texts, dimensions=2, instruction="")


def test_late_chunking_pools_contextual_token_spans_and_preserves_locations(
    model: LoadModel,
) -> None:
    instance, _ = model(
        [[3.0, 0.0], [1.0, 0.0], [0.0, 2.0], [0.0, 4.0]], "tokens"
    )
    result = instance.predict(
        PredictionRequest(
            model_name="qwen_embedding",
            features={
                "text": "whole document",
                "dimensions": 2,
                "token_spans": [[0, 2], [2, 4]],
            },
        )
    )
    assert result.prediction["embeddings"] == [[1.0, 0.0], [0.0, 1.0]]
    assert result.prediction["token_spans"] == [[0, 2], [2, 4]]
    assert result.prediction["pooling"] == "late-mean"
    query = instance.predict(
        PredictionRequest(
            model_name="qwen_embedding",
            features={"text": "query", "dimensions": 2},
        )
    )
    assert query.prediction["pooling"] == "late-mean"


def test_pooled_prediction_leaves_native_vector_storage_unchanged(
    model: LoadModel,
) -> None:
    storage = array([3.0, 4.0, 5.0], dtype=float32)
    instance, _ = model(storage, "pooled")

    result = instance.predict(
        PredictionRequest(
            model_name="qwen_embedding",
            features={"text": "appeal", "dimensions": 2},
        )
    )

    assert result.prediction["embedding"] == pytest.approx([0.6, 0.8])
    assert storage.tolist() == [3.0, 4.0, 5.0]


def test_cleanup_can_retire_native_context_while_owned_output_is_normalized(
    model: LoadModel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    storage = array([3.0, 4.0], dtype=float32)
    instance, context = model(storage, "pooled")
    normalizing = Event()
    resume = Event()

    def norm(_vector: object) -> float:
        normalizing.set()
        assert resume.wait(timeout=10), "normalization did not resume"
        return 5.0

    monkeypatch.setattr(linalg, "norm", norm)
    request = PredictionRequest(
        model_name="qwen_embedding",
        features={"text": "appeal", "dimensions": 2},
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        prediction = executor.submit(instance.predict, request)
        try:
            assert normalizing.wait(timeout=5), "prediction did not normalize"
            executor.submit(instance.cleanup).result(timeout=5)
            assert context.close_calls == 1
            storage.fill(0.0)
        finally:
            resume.set()

        assert prediction.result(timeout=5).prediction[
            "embedding"
        ] == pytest.approx([0.6, 0.8])


@pytest.mark.parametrize(
    "features",
    [
        {"text": "x", "dimensions": 0},
        {"text": "x", "dimensions": True},
        {"text": "x", "dimensions": 1025},
        {"text": "   "},
        {"text": "é" * 65537},
        {"text": "x", "token_spans": [[0, 2]]},
        {"text": "x", "image": "unsupported"},
        {"text": 123},
    ],
)
def test_invalid_features_fail_before_native_inference(
    model: LoadModel,
    features: dict[str, object],
) -> None:
    instance, context = model([1.0, 0.0], "pooled")
    with pytest.raises(SchemaValidationError):
        instance.predict(
            PredictionRequest(model_name="qwen_embedding", features=features)
        )
    assert not context.inputs


@pytest.mark.parametrize(
    "output", [[float("nan"), 1.0], [0.0, 0.0], [[1.0, 0.0]], [1.0], {"x": 1}]
)
def test_invalid_native_vectors_do_not_enter_an_index(
    model: LoadModel,
    output: object,
) -> None:
    instance, _ = model(output, "pooled")
    with pytest.raises(SchemaValidationError):
        instance.predict(
            PredictionRequest(
                model_name="qwen_embedding",
                features={"text": "x", "dimensions": 2},
            )
        )


@pytest.mark.parametrize(
    "output",
    [
        [1.0, 0.0],
        [[1.0, 0.0]] * 3,
        [[1.0]] * 4,
        [[float("inf"), 1.0]] * 4,
    ],
)
def test_invalid_token_matrices_do_not_enter_an_index(
    model: LoadModel,
    output: object,
) -> None:
    instance, _ = model(output, "tokens")

    with pytest.raises(SchemaValidationError, match="contextual token matrix"):
        instance.predict(
            PredictionRequest(
                model_name="qwen_embedding",
                features={"text": "document", "dimensions": 2},
            )
        )


@pytest.mark.parametrize(
    ("mode", "token_count"), [("pooled", 32769), ("tokens", 2049)]
)
def test_context_and_token_output_budgets_precede_native_inference(
    model: LoadModel,
    mode: str,
    token_count: int,
) -> None:
    instance, context = model([1.0, 0.0], mode)
    context.token_count = token_count

    with pytest.raises(SchemaValidationError, match="memory budget"):
        instance.predict(
            PredictionRequest(
                model_name="qwen_embedding",
                features={"text": "document", "dimensions": 2},
            )
        )
    assert context.inputs == []


def test_contextual_offsets_keep_bos_and_split_utf8_code_points(
    model: LoadModel,
) -> None:
    instance, context = model([], "tokens")

    def decode_prefix(tokens: list[int]) -> bytes:
        return "éa".encode()[: len(tokens) - 1]

    context.decode_prefix = decode_prefix

    assert instance.token_byte_offsets("éa") == (0, 0, 1, 2, 3)
    assert context.inputs == []


@pytest.mark.parametrize(
    ("text", "mode", "token_count", "message"),
    [
        ("é" * 65537, "tokens", 4, "Invalid text"),
        ("appeal", "pooled", 4, "contextual-token"),
        ("appeal", "tokens", 2049, "memory budget"),
    ],
    ids=("byte-budget", "pooled-profile", "token-budget"),
)
def test_contextual_offsets_enforce_profile_and_budgets(
    model: LoadModel,
    text: str,
    mode: str,
    token_count: int,
    message: str,
) -> None:
    instance, context = model([], mode)
    context.token_count = token_count

    with pytest.raises(SchemaValidationError, match=message):
        instance.token_byte_offsets(text)
    assert context.inputs == []


def test_contextual_offsets_hold_native_access_until_decoding_finishes(
    model: LoadModel,
) -> None:
    instance, context = model([], "tokens")
    decoding = Event()
    resume = Event()
    retiring = Event()

    def decode_prefix(tokens: list[int]) -> bytes:
        decoding.set()
        assert resume.wait(timeout=10), "token decoding did not resume"
        assert context.close_calls == 0
        return b"law"[: len(tokens) - 1]

    def cleanup() -> None:
        retiring.set()
        instance.cleanup()

    context.decode_prefix = decode_prefix
    with ThreadPoolExecutor(max_workers=2) as executor:
        offsets = executor.submit(instance.token_byte_offsets, "law")
        try:
            assert decoding.wait(timeout=5), "token decoding did not start"
            retired = executor.submit(cleanup)
            assert retiring.wait(timeout=5), "cleanup did not start"
        finally:
            resume.set()

        assert offsets.result(timeout=5) == (0, 0, 1, 2, 3)
        retired.result(timeout=5)
        assert context.close_calls == 1

    with pytest.raises(ModelLoadError, match="uninitialized"):
        instance.token_byte_offsets("law")


def test_contextual_offsets_require_the_full_source_bytes(
    model: LoadModel,
) -> None:
    instance, context = model([], "tokens")

    def truncated_prefix(tokens: list[int]) -> bytes:
        return b"la"[: len(tokens) - 1]

    context.decode_prefix = truncated_prefix

    with pytest.raises(SchemaValidationError, match="source bytes"):
        instance.token_byte_offsets("law")


def test_late_chunking_rejects_missing_tokens_and_invalid_spans(
    model: LoadModel,
) -> None:
    instance, _ = model([[1.0, 0.0], [1.0, 0.0]], "tokens")
    with pytest.raises(SchemaValidationError):
        instance.predict(
            PredictionRequest(
                model_name="qwen_embedding",
                features={
                    "text": "x",
                    "dimensions": 2,
                    "token_spans": [[0, 4]],
                },
            )
        )


def test_cleanup_failure_does_not_leave_the_native_context_available(
    model: LoadModel,
) -> None:
    instance, context = model([1.0, 0.0], "pooled")
    context.fail_close = True

    with pytest.raises(RuntimeError, match="native close failed"):
        instance.cleanup()

    with pytest.raises(ModelLoadError, match="uninitialized"):
        instance.predict(
            PredictionRequest(
                model_name="qwen_embedding",
                features={"text": "appeal", "dimensions": 2},
            )
        )
    assert context.inputs == []
    instance.cleanup()
    assert context.close_calls == 1


def test_reload_keeps_the_replacement_when_retiring_the_old_context_fails(
    monkeypatch: pytest.MonkeyPatch,
    artifact: Path,
) -> None:
    old = Context([1.0, 0.0])
    replacement = Context([0.0, 1.0])
    contexts = iter((old, replacement))

    def native(**_kwargs: object) -> Context:
        return next(contexts)

    install_native_runtime(monkeypatch, artifact, native)
    instance = Qwen3EmbeddingModel()
    instance.load(str(artifact.parent))
    old.fail_close = True

    instance.load(str(artifact.parent), n_ctx=8192)

    result = instance.predict(
        PredictionRequest(
            model_name="qwen_embedding",
            features={"text": "appeal", "dimensions": 2},
        )
    )
    assert result.prediction["embedding"] == [0.0, 1.0]
    assert old.close_calls == 1
    assert old.inputs == []
    assert replacement.inputs == ["appeal"]
    instance.cleanup()
    assert replacement.close_calls == 1


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
