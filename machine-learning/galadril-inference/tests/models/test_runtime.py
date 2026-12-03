"""Tests for environment-aware ONNX Runtime configuration."""

from __future__ import annotations

import sys
import types
from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import pytest
from galadril_inference.models.runtime import (
    create_session,
    resolve_providers,
    run_tensors,
)
from numpy.typing import NDArray


def test_resolve_providers_prefers_accelerator_with_cpu_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Automatic selection should prefer the fastest available GPU provider."""
    monkeypatch.delenv("GALADRIL_DEVICE", raising=False)
    available = [
        "CPUExecutionProvider",
        "ROCMExecutionProvider",
        "CUDAExecutionProvider",
    ]

    assert resolve_providers(available) == (
        "CUDAExecutionProvider",
        "ROCMExecutionProvider",
        "CPUExecutionProvider",
    )


def test_resolve_providers_honours_explicit_cpu() -> None:
    """Explicit CPU selection must never activate an accelerator."""
    available = ["CUDAExecutionProvider", "CPUExecutionProvider"]

    assert resolve_providers(available, "cpu") == ("CPUExecutionProvider",)


def test_resolve_providers_falls_back_when_gpu_is_unavailable() -> None:
    """GPU deployments should remain portable to CPU-only environments."""
    assert resolve_providers(["CPUExecutionProvider"], "gpu") == (
        "CPUExecutionProvider",
    )


def test_resolve_providers_rejects_unknown_device() -> None:
    """Invalid deployment configuration should fail before model loading."""
    with pytest.raises(ValueError, match="Unsupported ONNX device"):
        resolve_providers(["CPUExecutionProvider"], "quantum")


def test_resolve_providers_rejects_empty_explicit_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GALADRIL_DEVICE", "cpu")

    with pytest.raises(ValueError, match="Unsupported ONNX device"):
        resolve_providers(["CPUExecutionProvider"], "")


def test_resolve_providers_uses_environment_device(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GALADRIL_DEVICE", " ROCm ")

    assert resolve_providers(
        [
            "CPUExecutionProvider",
            "CUDAExecutionProvider",
            "ROCMExecutionProvider",
        ]
    ) == ("ROCMExecutionProvider", "CPUExecutionProvider")


def test_resolve_providers_rejects_incompatible_wheel() -> None:
    with pytest.raises(RuntimeError, match="ROCMExecutionProvider"):
        resolve_providers(["ROCMExecutionProvider"], "cuda")


def test_create_session_applies_optimized_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Session construction should configure deterministic optimized execution."""
    monkeypatch.delenv("GALADRIL_DEVICE", raising=False)
    captured: dict[str, object] = {}
    fake_ort = types.ModuleType("onnxruntime")

    class FakeSessionOptions:
        graph_optimization_level: object | None = None
        execution_mode: object | None = None
        enable_cpu_mem_arena = False
        enable_mem_pattern = False
        intra_op_num_threads = -1
        inter_op_num_threads = -1

    class FakeInferenceSession(_TensorSession):
        def __init__(self, path: str, **kwargs: object) -> None:
            super().__init__([])
            captured["path"] = path
            captured.update(kwargs)

    monkeypatch.setattr(
        fake_ort, "SessionOptions", FakeSessionOptions, raising=False
    )
    monkeypatch.setattr(
        fake_ort, "InferenceSession", FakeInferenceSession, raising=False
    )
    monkeypatch.setattr(
        fake_ort,
        "GraphOptimizationLevel",
        types.SimpleNamespace(ORT_ENABLE_ALL="all"),
        raising=False,
    )
    monkeypatch.setattr(
        fake_ort,
        "ExecutionMode",
        types.SimpleNamespace(ORT_SEQUENTIAL="sequential"),
        raising=False,
    )
    monkeypatch.setattr(
        fake_ort,
        "get_available_providers",
        lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setenv("GALADRIL_ONNX_INTRA_OP_THREADS", "2")
    monkeypatch.setenv("GALADRIL_ONNX_INTER_OP_THREADS", "1")

    session = create_session(Path("model.onnx"))

    assert isinstance(session, FakeInferenceSession)
    assert captured["path"] == "model.onnx"
    assert captured["providers"] == [
        "CUDAExecutionProvider",
        "CPUExecutionProvider",
    ]
    options = captured["sess_options"]
    assert isinstance(options, FakeSessionOptions)
    assert options.graph_optimization_level == "all"
    assert options.execution_mode == "sequential"
    assert options.enable_cpu_mem_arena is True
    assert options.enable_mem_pattern is True
    assert options.intra_op_num_threads == 2
    assert options.inter_op_num_threads == 1

    monkeypatch.setattr(fake_ort, "InferenceSession", _invalid_session)
    with pytest.raises(TypeError, match="inference session"):
        create_session(Path("model.onnx"))


def _invalid_session(_path: str, **_kwargs: object) -> object:
    return object()


class _TensorSession:
    def __init__(self, outputs: Sequence[object]) -> None:
        self.outputs = outputs

    def get_inputs(self) -> tuple[()]:
        return ()

    def get_outputs(self) -> tuple[()]:
        return ()

    def get_providers(self) -> tuple[str]:
        return ("CPUExecutionProvider",)

    def run(
        self,
        _output_names: Sequence[str] | None,
        _input_feed: Mapping[str, NDArray[np.generic]],
        /,
    ) -> Sequence[object]:
        return self.outputs


def test_run_tensors_preserves_the_native_output_buffers() -> None:
    tensor = np.array([3.0], dtype=np.float32)
    outputs = [tensor]
    result = run_tensors(_TensorSession(outputs), {})

    assert result is outputs
    assert result[0] is tensor


def test_run_tensors_rejects_non_tensor_outputs() -> None:
    with pytest.raises(TypeError, match="expected.*NumPy tensor"):
        run_tensors(_TensorSession([{"class": 1}]), {})


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
