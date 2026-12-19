"""Lightweight ONNX Runtime configuration shared by inference models."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from enum import StrEnum
from importlib import import_module
from pathlib import Path
from typing import Final, Protocol, TypeIs, runtime_checkable

import numpy as np
from numpy.typing import NDArray

_PROVIDER_PRIORITY: Final[tuple[str, ...]] = (
    "TensorrtExecutionProvider",
    "CUDAExecutionProvider",
    "ROCMExecutionProvider",
    "DmlExecutionProvider",
    "CoreMLExecutionProvider",
    "OpenVINOExecutionProvider",
    "CPUExecutionProvider",
)
_CPU: Final = "CPUExecutionProvider"


class _Device(StrEnum):
    AUTO = "auto"
    CPU = "cpu"
    GPU = "gpu"
    CUDA = "cuda"
    TENSORRT = "tensorrt"
    ROCM = "rocm"
    DIRECTML = "directml"
    DML = "dml"
    COREML = "coreml"
    OPENVINO = "openvino"


# CPU is deliberately last for every accelerator request so the same
# configuration can run on wheels without that accelerator.
_DEVICE_PROVIDERS: Final[Mapping[_Device, tuple[str, ...]]] = {
    _Device.AUTO: _PROVIDER_PRIORITY,
    _Device.CPU: (_CPU,),
    _Device.GPU: _PROVIDER_PRIORITY,
    _Device.CUDA: ("TensorrtExecutionProvider", "CUDAExecutionProvider", _CPU),
    _Device.TENSORRT: (
        "TensorrtExecutionProvider",
        "CUDAExecutionProvider",
        _CPU,
    ),
    _Device.ROCM: ("ROCMExecutionProvider", _CPU),
    _Device.DIRECTML: ("DmlExecutionProvider", _CPU),
    _Device.DML: ("DmlExecutionProvider", _CPU),
    _Device.COREML: ("CoreMLExecutionProvider", _CPU),
    _Device.OPENVINO: ("OpenVINOExecutionProvider", _CPU),
}


def resolve_providers(
    available: Sequence[str],
    device: str | None = None,
) -> tuple[str, ...]:
    """Resolve execution providers in deterministic accelerator-first order.

    Args:
        available: Providers exposed by the installed ONNX Runtime wheel.
        device: Requested device or ``None`` for ``GALADRIL_DEVICE``/automatic.

    Returns:
        Available providers in preferred order with CPU as a safe fallback.

    Raises:
        ValueError: If the requested device name is unsupported.
        RuntimeError: If ONNX Runtime exposes no usable execution provider.
    """
    raw_device = (
        os.getenv("GALADRIL_DEVICE", _Device.AUTO) if device is None else device
    )
    requested = _parse_device(raw_device)

    available_set = frozenset(available)
    selected = tuple(
        provider
        for provider in _DEVICE_PROVIDERS[requested]
        if provider in available_set
    )

    if not selected:
        raise RuntimeError(
            "The installed ONNX Runtime wheel exposes no provider compatible "
            f"with device '{requested}'. Available providers: {sorted(available_set)}."
        )
    return selected


def _parse_device(raw: str) -> _Device:
    """Parse an external device name before selecting execution providers."""
    normalized = raw.strip().lower()
    try:
        return _Device(normalized)
    except ValueError:
        choices = ", ".join(_Device)
        raise ValueError(
            f"Unsupported ONNX device '{normalized}'. Expected one of: {choices}."
        ) from None


class TensorMetadata(Protocol):
    """The node metadata needed to match buffers with ONNX tensor names."""

    @property
    def name(self) -> str: ...

    @property
    def shape(self) -> Sequence[int | str | None] | None: ...


@runtime_checkable
class OnnxSession(Protocol):
    """The ONNX operations used by native inference models."""

    def get_inputs(self) -> Sequence[TensorMetadata]: ...

    def get_outputs(self) -> Sequence[TensorMetadata]: ...

    def get_providers(self) -> Sequence[str]: ...

    def run(
        self,
        output_names: Sequence[str] | None,
        input_feed: Mapping[str, NDArray[np.generic]],
        /,
    ) -> Sequence[object]: ...


class _SessionOptions(Protocol):
    graph_optimization_level: object
    execution_mode: object
    enable_cpu_mem_arena: bool
    enable_mem_pattern: bool
    intra_op_num_threads: int
    inter_op_num_threads: int


class _OptimizationLevel(Protocol):
    ORT_ENABLE_ALL: object


class _ExecutionMode(Protocol):
    ORT_SEQUENTIAL: object


@runtime_checkable
class _OrtRuntime(Protocol):
    GraphOptimizationLevel: _OptimizationLevel
    ExecutionMode: _ExecutionMode

    def SessionOptions(self) -> _SessionOptions: ...

    def InferenceSession(
        self,
        path: str | bytes,
        /,
        *,
        sess_options: _SessionOptions,
        providers: list[str],
        provider_options: list[Mapping[str, str]] | None = None,
    ) -> object: ...

    def get_available_providers(self) -> Sequence[str]: ...


def _tensor_outputs(
    outputs: Sequence[object],
) -> TypeIs[Sequence[NDArray[np.generic]]]:
    return all(isinstance(value, np.ndarray) for value in outputs)


def run_tensors(
    session: OnnxSession, feeds: Mapping[str, NDArray[np.generic]]
) -> Sequence[NDArray[np.generic]]:
    """Run a tensor-only model and return its native output buffers.

    Raises:
        TypeError: If ONNX returns a non-tensor value for this model.
    """

    outputs = session.run(None, feeds)
    if not _tensor_outputs(outputs):
        raise TypeError("ONNX inference expected NumPy tensor outputs.")
    return outputs


def create_session(
    model_path: str | Path | bytes,
    *,
    device: str | None = None,
    provider_options: Sequence[Mapping[str, str]] | None = None,
) -> OnnxSession:
    """Create an optimized ONNX inference session for the current environment.

    Thread counts can be pinned with ``GALADRIL_ONNX_INTRA_OP_THREADS`` and
    ``GALADRIL_ONNX_INTER_OP_THREADS`` to prevent runtime oversubscription.
    """
    try:
        ort = import_module("onnxruntime")
    except ImportError as exc:
        raise RuntimeError(
            "ONNX Runtime is not installed. Install the 'cpu' or 'gpu' extra."
        ) from exc

    if not isinstance(ort, _OrtRuntime):
        raise TypeError(
            "ONNX Runtime does not expose the expected session API."
        )

    options = ort.SessionOptions()
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.enable_cpu_mem_arena = True
    options.enable_mem_pattern = True
    options.intra_op_num_threads = _positive_env_int(
        "GALADRIL_ONNX_INTRA_OP_THREADS"
    )
    options.inter_op_num_threads = _positive_env_int(
        "GALADRIL_ONNX_INTER_OP_THREADS"
    )

    providers = resolve_providers(ort.get_available_providers(), device)
    if provider_options is not None and len(provider_options) != len(providers):
        raise ValueError(
            "provider_options must contain one mapping per selected provider."
        )

    session = ort.InferenceSession(
        model_path if isinstance(model_path, bytes) else str(model_path),
        sess_options=options,
        providers=list(providers),
        provider_options=list(provider_options)
        if provider_options is not None
        else None,
    )
    if not isinstance(session, OnnxSession):
        raise TypeError("ONNX Runtime did not create an inference session.")
    return session


def _positive_env_int(name: str) -> int:
    """Read an optional positive integer, using zero for runtime defaults."""
    raw = os.getenv(name)
    if raw is None:
        return 0
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(
            f"{name} must be a positive integer, got '{raw}'."
        ) from exc
    if value < 1:
        raise ValueError(f"{name} must be a positive integer, got '{raw}'.")
    return value
