"""Compare historical and optimized Whisper segmentation ONNX sessions."""

from __future__ import annotations

import argparse
import platform
import sys
import time
from collections.abc import Sequence
from importlib import import_module
from pathlib import Path
from typing import Annotated, Literal, Protocol, runtime_checkable

import numpy as np
from galadril_inference.benchmarks import run_benchmark
from galadril_inference.models.runtime import OnnxSession, create_session
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict, Field

_LEGACY_PROVIDERS = (
    "CUDAExecutionProvider",
    "CoreMLExecutionProvider",
    "CPUExecutionProvider",
)


class _Options(BaseModel):
    """Validated options required before constructing an ONNX session."""

    model_config = ConfigDict(strict=True)

    model_path: Path
    runtime: Literal["legacy", "optimized"]
    device: str
    samples: Annotated[int, Field(gt=0)]
    warmup: Annotated[int, Field(ge=0)]
    iterations: Annotated[int, Field(gt=0)]
    output: Path | None


@runtime_checkable
class _LegacyRuntime(Protocol):
    def InferenceSession(
        self, path: str, /, *, providers: list[str]
    ) -> object: ...


@runtime_checkable
class _TensorType(Protocol):
    @property
    def type(self) -> object: ...


def _parser() -> argparse.ArgumentParser:
    """Build the focused segmentation benchmark parser."""
    parser = argparse.ArgumentParser(
        description="Benchmark Whisper's pyannote ONNX segmentation session."
    )
    parser.add_argument("--model-path", type=Path, required=True)
    parser.add_argument(
        "--runtime", choices=("legacy", "optimized"), required=True
    )
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--samples", type=int, default=160_000)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--output", type=Path)
    return parser


def _legacy_session(model_path: Path) -> OnnxSession:
    """Reproduce the historical Whisper session construction exactly."""
    runtime = import_module("onnxruntime")
    if not isinstance(runtime, _LegacyRuntime):
        raise TypeError("ONNX Runtime does not expose a session constructor.")
    session = runtime.InferenceSession(
        str(model_path),
        providers=list(_LEGACY_PROVIDERS),
    )
    if not isinstance(session, OnnxSession):
        raise TypeError("ONNX Runtime did not create an inference session.")
    return session


def _input_buffer(
    session: OnnxSession, samples: int
) -> tuple[str, NDArray[np.float32]]:
    """Allocate one reusable input chunk matching the segmentation graph."""
    inputs = session.get_inputs()
    if len(inputs) != 1:
        raise ValueError(f"Expected one graph input, found {len(inputs)}.")
    graph_input = inputs[0]
    if not isinstance(graph_input, _TensorType):
        raise ValueError("The graph input is missing its tensor type.")
    if graph_input.type != "tensor(float)":
        raise ValueError(f"Unsupported graph input type: {graph_input.type}.")
    return graph_input.name, np.zeros((1, 1, samples), dtype=np.float32)


def main(argv: Sequence[str] | None = None) -> int:
    """Run steady-state inference and persist a comparable JSON report."""
    parsed = _parser().parse_args(argv)
    try:
        args = _Options.model_validate(vars(parsed))
        if not args.model_path.is_file():
            raise FileNotFoundError(f"model not found: {args.model_path}")

        started = time.perf_counter_ns()
        session = (
            _legacy_session(args.model_path)
            if args.runtime == "legacy"
            else create_session(args.model_path, device=args.device)
        )
        load_time_ms = (time.perf_counter_ns() - started) / 1_000_000.0
        input_name, waveform = _input_buffer(session, args.samples)
        report = run_benchmark(
            lambda: session.run(None, {input_name: waveform}),
            model_name="whisper_segmentation",
            model_version="pyannote-3.0-int8",
            backend=f"onnxruntime-{args.runtime}",
            warmup_iterations=args.warmup,
            measured_iterations=args.iterations,
            workload_seconds=args.samples / 16_000.0,
            metadata={
                "device_request": args.device,
                "input": "deterministic-zero-waveform",
                "platform": platform.platform(),
                "providers": list(session.get_providers()),
                "sample_rate": 16_000,
                "audio_duration_seconds": args.samples / 16_000.0,
                "load_time_ms": load_time_ms,
                "runtime": args.runtime,
            },
        )

        if args.output is not None:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            report.write(args.output)
        sys.stdout.write(report.to_json())
    except Exception as exc:
        print(f"benchmark failed: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
