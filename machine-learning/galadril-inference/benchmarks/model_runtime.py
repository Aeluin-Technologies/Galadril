"""Command-line benchmarks for heavyweight Galadril model inference paths."""

from __future__ import annotations

import argparse
import importlib.util
import inspect
import math
import os
import platform
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Annotated, Literal, Protocol, TypeIs, runtime_checkable

import numpy as np
from galadril_inference.benchmarks import (
    BenchmarkReport,
    compare_reports,
    run_benchmark,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.base import BaseModel
from numpy.typing import NDArray
from pydantic import BaseModel as BoundaryModel
from pydantic import ConfigDict, Field, FiniteFloat, JsonValue, TypeAdapter

type _Model = Literal["whisper", "siglip2", "owlv2", "grounded_sam", "timesfm"]
type _Metadata = dict[str, JsonValue]
type _Audio = NDArray[np.float32]
type _Image = NDArray[np.uint8]
type _NonnegativeInt = Annotated[int, Field(ge=0)]
type _PositiveInt = Annotated[int, Field(ge=1)]


class _RunOptions(BoundaryModel):
    """Typed options produced by argparse before any scenario is loaded."""

    model_config = ConfigDict(strict=True)

    command: Literal["run"]
    model: _Model
    artifact_path: Path
    implementation_file: Path | None
    input: str | None
    prompt: str
    device: str
    compute_type: str
    warmup: _NonnegativeInt
    iterations: _PositiveInt
    output: Path | None
    label: str
    download: bool
    diarization: bool
    masks: bool
    history_length: int
    horizon: int


class _CompareOptions(BoundaryModel):
    model_config = ConfigDict(strict=True)

    command: Literal["compare"]
    baseline: Path
    candidate: Path
    output: Path | None
    require_latency_improvement_pct: FiniteFloat | None


_COMMAND: TypeAdapter[_RunOptions | _CompareOptions] = TypeAdapter(
    Annotated[_RunOptions | _CompareOptions, Field(discriminator="command")]
)


@dataclass(frozen=True, slots=True)
class _Scenario:
    """One prepared request and workload measured outside model setup."""

    model: BaseModel
    request: PredictionRequest
    metadata: _Metadata
    workload_seconds: float | None = None


@runtime_checkable
class _SoundFile(Protocol):
    def read(
        self, file: str, /, *, dtype: Literal["float32"]
    ) -> tuple[object, object]: ...


@runtime_checkable
class _ReportsWhisperRuntime(Protocol):
    def runtime_status(self) -> object: ...


@runtime_checkable
class _WhisperRuntimeView(Protocol):
    @property
    def diarization_enabled(self) -> object: ...

    @property
    def providers(self) -> object: ...


@runtime_checkable
class _ProviderSession(Protocol):
    def get_providers(self) -> object: ...


def _parser() -> argparse.ArgumentParser:
    """Build the benchmark CLI parser."""
    parser = argparse.ArgumentParser(
        description="Benchmark and compare Galadril model inference runtimes."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    run = commands.add_parser("run", help="Run one prepared model benchmark.")
    run.add_argument(
        "--model",
        required=True,
        choices=("whisper", "siglip2", "owlv2", "grounded_sam", "timesfm"),
    )
    run.add_argument("--artifact-path", type=Path, required=True)
    run.add_argument(
        "--implementation-file",
        type=Path,
        help="Load the model class from a historical Python file for comparisons.",
    )
    run.add_argument("--input", help="Audio, image, or text input as required.")
    run.add_argument("--prompt", default="person. vehicle.")
    run.add_argument("--device", default="auto")
    run.add_argument("--compute-type", default="int8")
    run.add_argument("--warmup", type=int, default=3)
    run.add_argument("--iterations", type=int, default=20)
    run.add_argument("--output", type=Path)
    run.add_argument(
        "--label",
        default="unlabelled",
        help="Revision or experiment label stored in report metadata.",
    )
    run.add_argument("--download", action="store_true")
    run.add_argument(
        "--diarization",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Include Whisper's ONNX diarization path (default: enabled).",
    )
    run.add_argument(
        "--masks",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Include Grounded SAM mask decoding (default: enabled).",
    )
    run.add_argument("--history-length", type=int, default=512)
    run.add_argument("--horizon", type=int, default=24)

    compare = commands.add_parser(
        "compare", help="Compare candidate JSON against a baseline JSON."
    )
    compare.add_argument("--baseline", type=Path, required=True)
    compare.add_argument("--candidate", type=Path, required=True)
    compare.add_argument("--output", type=Path)
    compare.add_argument("--require-latency-improvement-pct", type=float)
    return parser


def _run(args: _RunOptions) -> int:
    """Prepare a scenario, run it, and emit its JSON report."""
    scenario = _prepare_scenario(args)
    model = scenario.model
    request = scenario.request
    try:
        meta = model.meta()
        started = time.perf_counter_ns()
        if args.download:
            _download(model, args)
        _load(model, args)
        load_time_ms = (time.perf_counter_ns() - started) / 1_000_000.0
        providers: list[JsonValue] = list(_runtime_providers(model, args))
        metadata: _Metadata = {
            "compute_type": args.compute_type,
            "device_request": args.device,
            "environment_device": os.getenv("GALADRIL_DEVICE"),
            "implementation_file": (
                args.implementation_file.name
                if args.implementation_file is not None
                else None
            ),
            "load_time_ms": load_time_ms,
            "label": args.label,
            "platform": platform.platform(),
            "python": platform.python_version(),
            "providers": providers,
            "runtime_versions": _runtime_versions(),
            **scenario.metadata,
        }
        report = run_benchmark(
            lambda: model.predict(request),
            model_name=meta.name,
            model_version=meta.version,
            backend=meta.tags.get("backend", "unknown"),
            warmup_iterations=args.warmup,
            measured_iterations=args.iterations,
            workload_seconds=scenario.workload_seconds,
            metadata=metadata,
        )
    finally:
        prior_error = sys.exception()
        try:
            model.cleanup()
        except Exception as cleanup_error:
            if prior_error is None:
                raise
            prior_error.add_note(
                f"Model cleanup also failed: {type(cleanup_error).__name__}."
            )

    rendered = report.to_json()
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        report.write(args.output)
    sys.stdout.write(rendered)
    return 0


def _compare(args: _CompareOptions) -> int:
    """Compare two persisted reports and optionally enforce a speedup gate."""
    baseline = BenchmarkReport.read(args.baseline)
    candidate = BenchmarkReport.read(args.candidate)
    for report in (baseline, candidate):
        used_metrics = (
            report.summary.p50_ms,
            report.summary.throughput_per_second,
        )
        if any(
            not math.isfinite(value) or value <= 0.0 for value in used_metrics
        ):
            raise ValueError(
                "Median latency and throughput must be positive finite values."
            )

    comparison = compare_reports(baseline, candidate)
    if not all(
        math.isfinite(metric)
        for metric in (
            comparison.latency_improvement_pct,
            comparison.throughput_improvement_pct,
            comparison.speedup,
        )
    ):
        raise ValueError("Comparison metrics exceed the finite numeric range.")
    rendered = comparison.to_json()
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    sys.stdout.write(rendered)

    required = args.require_latency_improvement_pct
    if required is not None and comparison.latency_improvement_pct < required:
        return 2
    return 0


def _prepare_scenario(args: _RunOptions) -> _Scenario:
    """Create the model and request outside the timed region."""
    preparations: dict[_Model, Callable[[_RunOptions], _Scenario]] = {
        "whisper": _prepare_whisper,
        "siglip2": _prepare_siglip,
        "owlv2": _prepare_owl,
        "grounded_sam": _prepare_grounded_sam,
        "timesfm": _prepare_timesfm,
    }
    return preparations[args.model](args)


def _prepare_whisper(args: _RunOptions) -> _Scenario:
    """Decode audio once and prepare full Whisper/diarization inference."""
    if args.input is None:
        raise ValueError("Whisper requires --input pointing to an audio file.")
    from galadril_inference.models.audio.whisper import WhisperModel

    path = Path(args.input)
    waveform, sample_rate = _read_audio(path)
    duration = len(waveform) / sample_rate
    request = PredictionRequest(
        model_name="whisper",
        features={
            "audio": {"waveform": waveform, "sample_rate": sample_rate},
            "task": "transcribe",
            "enable_diarization": args.diarization,
        },
    )
    return _Scenario(
        _model_instance(args, WhisperModel, "WhisperModel"),
        request,
        {
            "audio_duration_seconds": duration,
            "diarization": args.diarization,
            "input": path.name,
            "sample_rate": sample_rate,
        },
        workload_seconds=duration,
    )


def _prepare_siglip(args: _RunOptions) -> _Scenario:
    """Prepare text or image embedding based on the input path."""
    from galadril_inference.models.embedding.siglip import SigLIPModel

    if args.input is None:
        raise ValueError("SigLIP2 requires --input text or an image path.")
    path = Path(args.input)
    if path.is_file():
        image = _read_image(path)
        features: dict[str, object] = {"action": "embed_image", "image": image}
        input_kind = "image"
    else:
        features = {"action": "embed_text", "text": args.input}
        input_kind = "text"
    request = PredictionRequest(model_name="siglip2", features=features)
    return _Scenario(
        _model_instance(args, SigLIPModel, "SigLIPModel"),
        request,
        {"input_kind": input_kind},
    )


def _prepare_owl(args: _RunOptions) -> _Scenario:
    """Prepare an OwlV2 detection request."""
    from galadril_inference.models.image.owl import OwlV2Model

    image, path = _required_image(args.input, "OwlV2")
    request = PredictionRequest(
        model_name="owlv2",
        features={"image": image, "text": args.prompt, "threshold": 0.1},
    )
    return _Scenario(
        _model_instance(args, OwlV2Model, "OwlV2Model"),
        request,
        {"input": path.name, "prompt": args.prompt},
    )


def _prepare_grounded_sam(args: _RunOptions) -> _Scenario:
    """Prepare detector-only or complete Grounded SAM inference."""
    from galadril_inference.models.image.grounded_sam import GroundedSamModel

    image, path = _required_image(args.input, "Grounded SAM")
    request = PredictionRequest(
        model_name="grounded_sam",
        features={
            "image": image,
            "text": args.prompt,
            "threshold": 0.2,
            "return_masks": args.masks,
        },
    )
    return _Scenario(
        _model_instance(args, GroundedSamModel, "GroundedSamModel"),
        request,
        {"input": path.name, "masks": args.masks, "prompt": args.prompt},
    )


def _prepare_timesfm(args: _RunOptions) -> _Scenario:
    """Build a deterministic synthetic time-series forecast request."""
    from galadril_inference.models.temporal.time_series import TimesFMModel

    if args.history_length < 2:
        raise ValueError("--history-length must be at least 2.")
    if args.horizon < 1:
        raise ValueError("--horizon must be positive.")
    history = [
        math.sin(index * 0.05) + 0.1 * math.cos(index * 0.013)
        for index in range(args.history_length)
    ]
    request = PredictionRequest(
        model_name="timesfm_forecast",
        features={"history": history, "horizon": args.horizon},
    )
    return _Scenario(
        _model_instance(args, TimesFMModel, "TimesFMModel"),
        request,
        {"history_length": args.history_length, "horizon": args.horizon},
    )


def _download(model: BaseModel, args: _RunOptions) -> None:
    """Download scenario artifacts outside the measured region."""
    args.artifact_path.mkdir(parents=True, exist_ok=True)
    _invoke_supported(
        model.download,
        str(args.artifact_path),
        compute_type=args.compute_type,
    )


def _load(model: BaseModel, args: _RunOptions) -> None:
    """Load the selected runtime with consistent device/precision controls."""
    _invoke_supported(
        model.load,
        str(args.artifact_path),
        compute_type=args.compute_type,
        device=args.device,
    )


def _runtime_providers(model: BaseModel, args: _RunOptions) -> list[str]:
    """Record actual providers and reject runs missing requested diarization."""
    if args.model != "whisper":
        return _providers(model)

    if isinstance(model, _ReportsWhisperRuntime):
        state = model.runtime_status()
        if state is None:
            raise RuntimeError("Whisper reported no loaded runtime.")
        if not isinstance(state, _WhisperRuntimeView):
            raise RuntimeError("Whisper returned an invalid runtime status.")
        active = state.diarization_enabled
        if not isinstance(active, bool):
            raise RuntimeError(
                "Whisper returned an invalid diarization status."
            )
        providers = list(_provider_names(state.providers))
    elif args.implementation_file is not None:
        # Files exported before the runtime status API expose only these fields.
        legacy_speaker: object = getattr(model, "_embedding_inference", None)
        active = legacy_speaker is not None
        providers = _providers(model)
    else:
        raise RuntimeError("Whisper does not expose its runtime status.")

    if args.diarization and not active:
        raise RuntimeError(
            "Whisper diarization was requested but speaker embedding is inactive. "
            "Install its runtime dependencies or pass --no-diarization."
        )
    return providers


def _invoke_supported(
    method: Callable[..., object], artifact_path: str, **options: object
) -> object:
    """Call current or historical hooks with only parameters they support."""
    supported = inspect.signature(method).parameters
    accepts_keywords = any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in supported.values()
    )
    kwargs = (
        options
        if accepts_keywords
        else {
            key: value
            for key, value in options.items()
            if key in supported
            and supported[key].kind
            in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            )
        }
    )
    return method(artifact_path, **kwargs)


def _model_instance(
    args: _RunOptions,
    default_class: type[BaseModel],
    class_name: str,
) -> BaseModel:
    """Instantiate a built-in model or an exact historical source implementation."""
    path = args.implementation_file
    if path is None:
        return default_class()
    if not path.is_file():
        raise ValueError(f"Implementation file does not exist: {path}.")
    module_name = f"galadril_benchmark_{args.model}_{abs(hash(path))}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ValueError(f"Cannot import implementation file: {path}.")
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(module_name)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
        historical_class: object = getattr(module, class_name, None)
        if not isinstance(historical_class, type) or not issubclass(
            historical_class, BaseModel
        ):
            raise ValueError(f"{path} does not define a valid {class_name}.")
        return historical_class()
    except BaseException:
        if previous is None:
            sys.modules.pop(module_name, None)
        else:
            sys.modules[module_name] = previous
        raise


def _providers(model: BaseModel) -> list[str]:
    """Collect execution providers from every ONNX stage without duplication."""
    providers: list[str] = []
    for name in (
        "_session",
        "_image_session",
        "_text_session",
        "_detector_session",
        "_vision_session",
        "_prompt_session",
        "_segmentation_session",
    ):
        session: object = getattr(model, name, None)
        if not isinstance(session, _ProviderSession):
            continue
        for provider in _provider_names(session.get_providers()):
            if provider not in providers:
                providers.append(provider)
    return providers


def _is_iterable(value: object) -> TypeIs[Iterable[object]]:
    return isinstance(value, Iterable)


def _provider_names(value: object) -> Iterable[str]:
    if isinstance(value, (str, bytes)) or not _is_iterable(value):
        raise ValueError("Execution providers must be a sequence of names.")
    for name in value:
        if not isinstance(name, str) or not name:
            raise ValueError("Execution providers must be nonempty names.")
        yield name


def _runtime_versions() -> _Metadata:
    """Record installed inference packages needed to reproduce a result."""
    versions: _Metadata = {}
    for package in (
        "faster-whisper",
        "onnxruntime",
        "onnxruntime-gpu",
        "torch",
        "transformers",
    ):
        try:
            versions[package] = version(package)
        except PackageNotFoundError:
            continue
    return versions


def _required_image(value: str | None, model_name: str) -> tuple[_Image, Path]:
    """Validate and decode a required image argument."""
    if value is None:
        raise ValueError(f"{model_name} requires --input pointing to an image.")
    path = Path(value)
    if not path.is_file():
        raise ValueError(f"Image does not exist: {path}.")
    return _read_image(path), path


def _read_image(path: Path) -> _Image:
    """Decode an image into one contiguous RGB uint8 buffer."""
    from PIL import Image

    with Image.open(path) as image:
        return np.ascontiguousarray(
            np.asarray(image.convert("RGB"), dtype=np.uint8)
        )


def _is_array(value: object) -> TypeIs[NDArray[np.generic]]:
    return isinstance(value, np.ndarray)


def _is_audio(value: object) -> TypeIs[_Audio]:
    return _is_array(value) and value.dtype == np.dtype(np.float32)


def _read_audio(path: Path) -> tuple[_Audio, int]:
    decoder = import_module("soundfile")
    if not isinstance(decoder, _SoundFile):
        raise RuntimeError("SoundFile does not provide an audio reader.")
    waveform, sample_rate = decoder.read(str(path), dtype="float32")
    if (
        not _is_audio(waveform)
        or waveform.ndim not in (1, 2)
        or not waveform.size
        or isinstance(sample_rate, bool)
        or not isinstance(sample_rate, int)
        or sample_rate < 1
    ):
        raise ValueError(
            "Whisper requires nonempty float32 audio with a positive sample rate."
        )
    return waveform, sample_rate


def main(argv: Sequence[str] | None = None) -> int:
    """Run the requested benchmark command."""
    parsed = _parser().parse_args(argv)
    try:
        args = _COMMAND.validate_python(vars(parsed))
        return _run(args) if isinstance(args, _RunOptions) else _compare(args)
    except (
        ImportError,
        OSError,
        RuntimeError,
        SyntaxError,
        TypeError,
        ValueError,
    ) as exc:
        print(f"benchmark failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
