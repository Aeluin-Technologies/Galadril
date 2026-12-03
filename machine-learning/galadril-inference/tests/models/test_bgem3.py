"""Public BGEM3 contract tests with a real tokenizer and tiny ONNX graphs."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import numpy as np
import pytest
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.embedding import bgem3
from galadril_inference.models.embedding.bgem3 import BgeM3Model
from numpy.typing import NDArray
from onnx import TensorProto, helper, numpy_helper
from tokenizers import Tokenizer, models, pre_tokenizers, processors


def _tokenizer(root: Path, *, repeated_token_id: int = 4) -> None:
    vocabulary = {
        "<s>": 0,
        "<pad>": 1,
        "</s>": 2,
        "<unk>": 3,
        "foo": repeated_token_id,
        "bar": 5,
        "neg": 6,
    }
    tokenizer = Tokenizer(models.WordLevel(vocabulary, unk_token="<unk>"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.post_processor = processors.TemplateProcessing(
        single="<s> $A </s>", special_tokens=[("<s>", 0), ("</s>", 2)]
    )
    path = root / "tokenizer" / "tokenizer.json"
    path.parent.mkdir(parents=True)
    tokenizer.save(str(path))


def _artifact(
    root: Path,
    outputs: Mapping[str, NDArray[np.float32]],
) -> BgeM3Model:
    _tokenizer(root)
    graph = helper.make_graph(
        [
            helper.make_node("Identity", [f"weights_{name}"], [name])
            for name in outputs
        ],
        "BGEM3 fixture",
        [
            helper.make_tensor_value_info(
                name, TensorProto.INT64, [1, "tokens"]
            )
            for name in ("input_ids", "attention_mask")
        ],
        [
            helper.make_tensor_value_info(
                name, TensorProto.FLOAT, list(data.shape)
            )
            for name, data in outputs.items()
        ],
        [
            numpy_helper.from_array(data, name=f"weights_{name}")
            for name, data in outputs.items()
        ],
    )
    signed = helper.make_model(
        graph, ir_version=9, opset_imports=[helper.make_opsetid("", 17)]
    )
    model_file = root / "onnx" / "model_int8.onnx"
    model_file.parent.mkdir()
    model_file.write_bytes(signed.SerializeToString())
    model = BgeM3Model()
    model.load(str(root), compute_type="int8", device="cpu")
    return model


def _predict(
    model: BgeM3Model, text: object = "foo foo missing bar neg"
) -> Mapping[str, object]:
    return model.predict(
        PredictionRequest(model_name="bge_m3", features={"text": text})
    ).prediction


def _is_vector_list(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, list)


@pytest.fixture(autouse=True)
def _limit_onnx_test_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GALADRIL_ONNX_INTRA_OP_THREADS", "1")
    monkeypatch.setenv("GALADRIL_ONNX_INTER_OP_THREADS", "1")


def test_bgem3_native_heads_keep_maximum_weight_and_skip_special_tokens(
    tmp_path: Path,
) -> None:
    model = _artifact(
        tmp_path,
        {
            "dense": np.asarray([[0.5, 0.25]], dtype=np.float32),
            "sparse": np.asarray(
                [[[1], [0.25], [0.75], [1], [0.5], [-1], [1]]], dtype=np.float32
            ),
            "colbert": np.arange(12, dtype=np.float32).reshape(1, 6, 2),
        },
    )

    result = _predict(model)

    assert result["dense"] == [0.5, 0.25]
    assert result["sparse"] == {"4": 0.75, "5": 0.5}
    assert result["colbert"] == [
        [0.0, 1.0],
        [2.0, 3.0],
        [4.0, 5.0],
        [6.0, 7.0],
        [8.0, 9.0],
        [10.0, 11.0],
    ]


def test_bgem3_xenova_hidden_state_produces_normalized_dense_and_no_sparse(
    tmp_path: Path,
) -> None:
    model = _artifact(
        tmp_path,
        {
            "last_hidden_state": np.asarray(
                [[[3, 4], [0, 0], *([[0, 2]] * 5)]], dtype=np.float32
            )
        },
    )

    result = _predict(model)

    assert result["dense"] == pytest.approx([0.6, 0.8])
    assert result["sparse"] == {}
    colbert = result["colbert"]
    assert isinstance(colbert, list)
    assert colbert == [
        [np.float32(0.6), np.float32(0.8)],
        [0.0, 0.0],
        *([[0.0, 1.0]] * 5),
    ]


@pytest.mark.parametrize(
    ("head", "wrong"),
    [
        ("dense", np.ones((2, 2), dtype=np.float32)),
        ("dense", np.asarray([[np.nan, 0.0]], dtype=np.float32)),
        ("sparse", np.ones((1, 6, 1), dtype=np.float32)),
        ("colbert", np.ones((1, 8, 2), dtype=np.float32)),
    ],
)
def test_bgem3_does_not_publish_incompatible_native_heads(
    tmp_path: Path,
    head: str,
    wrong: NDArray[np.float32],
) -> None:
    outputs = {
        "dense": np.ones((1, 2), dtype=np.float32),
        "sparse": np.ones((1, 7, 1), dtype=np.float32),
        "colbert": np.ones((1, 6, 2), dtype=np.float32),
    }
    outputs[head] = wrong
    model = _artifact(tmp_path, outputs)

    with pytest.raises(RuntimeError, match=head):
        _predict(model)


@pytest.mark.parametrize(
    "text", [[], "", "a" * 65537], ids=["batch", "empty", "overflow"]
)
def test_bgem3_rejects_non_scalar_or_unbounded_text(
    tmp_path: Path, text: object
) -> None:
    model = _artifact(
        tmp_path, {"last_hidden_state": np.ones((1, 7, 2), dtype=np.float32)}
    )

    with pytest.raises(SchemaValidationError, match="text"):
        _predict(model, text)


def test_bgem3_truncates_native_tokens_before_running_the_graph(
    tmp_path: Path,
) -> None:
    model = _artifact(
        tmp_path, {"last_hidden_state": np.ones((1, 8192, 2), dtype=np.float32)}
    )

    result = _predict(model, "foo " * 9000)

    assert result["dense"] == pytest.approx([0.7071068, 0.7071068])
    colbert = result["colbert"]
    assert _is_vector_list(colbert) and len(colbert) == 8192


def test_bgem3_requires_the_default_external_weights_before_allocating_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tokenizer(tmp_path)
    graph = tmp_path / "onnx" / "model.onnx"
    graph.parent.mkdir()
    graph.write_bytes(b"fixture")
    assets: list[tuple[str, str, str]] = []

    def fetch(
        *, repo_id: str, revision: str, filename: str, local_dir: str
    ) -> str:
        assets.append((repo_id, revision, filename))
        requested = Path(local_dir) / filename
        requested.touch()
        return str(requested)

    def unexpected_session(*_args: object, **_kwargs: object) -> object:
        pytest.fail(
            "The native session must not open before the external weights are ready."
        )

    import huggingface_hub

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", fetch)
    monkeypatch.setattr(bgem3, "create_session", unexpected_session)

    with pytest.raises(ModelLoadError, match="non-empty file"):
        BgeM3Model().load(str(tmp_path), device="cpu")

    assert assets == [
        (
            "Xenova/bge-m3",
            "4de13258303883538bd53b696b452bf8099f0858",
            "onnx/model.onnx_data",
        )
    ]


@dataclass(frozen=True)
class _Metadata:
    name: str
    shape: Sequence[int | str | None] | None = None


@dataclass
class _Session:
    model: BgeM3Model
    interrupt: bool = False
    unload: bool = False

    def get_inputs(self) -> Sequence[_Metadata]:
        return (_Metadata("input_ids", (1, "tokens")),)

    def get_outputs(self) -> Sequence[_Metadata]:
        return (_Metadata("last_hidden_state"),)

    def get_providers(self) -> Sequence[str]:
        return ("CPUExecutionProvider",)

    def run(
        self,
        _output_names: Sequence[str] | None,
        feeds: Mapping[str, NDArray[np.generic]],
        /,
    ) -> Sequence[object]:
        np.testing.assert_array_equal(
            feeds["input_ids"], [[0, 4, 4, 3, 5, 6, 2]]
        )
        if self.interrupt:
            raise asyncio.CancelledError
        if self.unload:
            self.model.cleanup()
        return (np.ones((1, 7, 2), dtype=np.float32),)


def _fake_runtime_artifacts(root: Path, *, repeated_token_id: int = 4) -> None:
    _tokenizer(root, repeated_token_id=repeated_token_id)
    graph = root / "onnx" / "model_int8.onnx"
    graph.parent.mkdir()
    graph.write_bytes(b"fixture")


def test_bgem3_failed_reload_keeps_a_compatible_tokenizer_session_pair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old, broken = tmp_path / "old", tmp_path / "broken"
    _fake_runtime_artifacts(old)
    _fake_runtime_artifacts(broken, repeated_token_id=7)
    model = BgeM3Model()
    session = _Session(model)

    def open_session(path: str | Path, *, device: str) -> _Session:
        assert device == "cpu"
        if Path(path).parents[1] == broken:
            raise RuntimeError("session fixture failure")
        return session

    monkeypatch.setattr(bgem3, "create_session", open_session)
    model.load(str(old), compute_type="int8", device="cpu")
    expected = _predict(model)

    with pytest.raises(ModelLoadError):
        model.load(str(broken), compute_type="int8", device="cpu")

    assert _predict(model) == expected


def test_bgem3_preserves_cancellation_and_inflight_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake_runtime_artifacts(tmp_path)
    model = BgeM3Model()
    session = _Session(model, interrupt=True)

    def open_session(_path: str | Path, *, device: str) -> _Session:
        assert device == "cpu"
        return session

    monkeypatch.setattr(bgem3, "create_session", open_session)
    model.load(str(tmp_path), compute_type="int8", device="cpu")

    with pytest.raises(asyncio.CancelledError):
        _predict(model)

    session.interrupt = False
    session.unload = True
    assert _predict(model)["sparse"] == {}
    with pytest.raises(ModelLoadError):
        _predict(model)


@pytest.mark.parametrize(
    ("query_rows", "document_rows"), [(0, 3), (3, 1), (65, 17), (159, 141)]
)
def test_bgem3_colbert_score_matches_complete_similarity_matrix(
    query_rows: int, document_rows: int
) -> None:
    rng = np.random.default_rng(42)
    query = rng.standard_normal((query_rows, 8), dtype=np.float32)
    document = rng.standard_normal((document_rows, 8), dtype=np.float32)

    expected = float(np.sum(np.max(query @ document.T, axis=1)))
    assert BgeM3Model.colbert_score(query, document) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("query", "document", "message"),
    [
        (
            np.empty((1, 4), dtype=np.float32),
            np.empty((1, 5), dtype=np.float32),
            "compatible",
        ),
        (
            np.empty((1, 4), dtype=np.float32),
            np.empty((0, 4), dtype=np.float32),
            "compatible",
        ),
        (
            np.empty((8193, 4), dtype=np.float32),
            np.empty((1, 4), dtype=np.float32),
            "compatible",
        ),
        (
            np.array([[np.inf]], dtype=np.float32),
            np.ones((1, 1), dtype=np.float32),
            "finite",
        ),
    ],
)
def test_bgem3_colbert_rejects_unbounded_or_incompatible_matrices(
    query: NDArray[np.float32],
    document: NDArray[np.float32],
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        BgeM3Model.colbert_score(query, document)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
