"""Verify the model benchmark's CLI contracts with tiny local inputs."""

from __future__ import annotations

import re
import sys
import wave
from pathlib import Path
from types import ModuleType

import model_runtime
import pytest
from PIL import Image
from pydantic import BaseModel

_IMPLEMENTATION = r"""
from pathlib import Path
from types import SimpleNamespace

from galadril_inference.common.types import ModelMeta, PredictionResult
from galadril_inference.models.base import BaseModel


class FixtureModel(BaseModel):
    def meta(self):
        return ModelMeta(name=self.name, version="1", tags={"backend": "fixture"})

    def load(self, artifact_path, **options):
        self.marker = Path(artifact_path) / "runtime.events"
        with self.marker.open("a") as out:
            out.write("load:" + str(sorted(options.items())) + "\n")

    def download(self, artifact_path, *, compute_type):
        with (Path(artifact_path) / "runtime.events").open("a") as out:
            out.write(f"download:{compute_type}\n")

    def predict(self, request):
        assert request.model_name == self.name
        with self.marker.open("a") as out:
            out.write("predict\n")
        return PredictionResult(self.name, "1", {"ok": True})

    def input_schema(self):
        return {}

    def output_schema(self):
        return {}

    def cleanup(self):
        if hasattr(self, "marker"):
            with self.marker.open("a") as out:
                out.write("cleanup\n")


class WhisperModel(FixtureModel):
    name = "whisper"

    def runtime_status(self):
        return SimpleNamespace(
            diarization_enabled=True, providers=("CPUExecutionProvider",)
        )


class TimesFMModel(FixtureModel):
    name = "timesfm_forecast"


class SigLIPModel(FixtureModel):
    name = "siglip2"


class OwlV2Model(FixtureModel):
    name = "owlv2"


class GroundedSamModel(FixtureModel):
    name = "grounded_sam"
"""


class _Metadata(BaseModel):
    providers: list[str]
    diarization: bool | None = None


class _Output(BaseModel):
    measured_iterations: int
    metadata: _Metadata
    samples_ms: list[float]


def _arguments(
    tmp_path: Path,
    model: str,
    *additional: str,
    implementation: str = _IMPLEMENTATION,
) -> tuple[list[str], Path]:
    path = tmp_path / "implementation.py"
    path.write_text(implementation)
    output = tmp_path / "bench" / "report.json"
    argv = [
        "run",
        "--model",
        model,
        "--implementation-file",
        str(path),
        "--artifact-path",
        str(tmp_path),
        "--output",
        str(output),
        "--warmup",
        "1",
        "--iterations",
        "2",
        "--device",
        "cpu",
        "--compute-type",
        "float32",
        *additional,
    ]
    return argv, output


def _tiny_audio(tmp_path: Path) -> Path:
    recording = tmp_path / "tiny.wav"
    with wave.open(str(recording), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16_000)
        stream.writeframes(b"\0\0" * 320)
    return recording


def test_whisper_records_current_runtime_status(tmp_path: Path) -> None:
    recording = _tiny_audio(tmp_path)
    args, output = _arguments(tmp_path, "whisper", "--input", str(recording))
    assert model_runtime.main(args) == 0
    report = _Output.model_validate_json(output.read_text())
    assert report.metadata.providers == ["CPUExecutionProvider"]
    assert report.metadata.diarization is True
    assert report.measured_iterations == len(report.samples_ms) == 2
    assert (tmp_path / "runtime.events").read_text().splitlines() == [
        "load:[('compute_type', 'float32'), ('device', 'cpu')]",
        "predict",
        "predict",
        "predict",
        "cleanup",
    ]


def test_invalid_iterations_fail_before_loading_model(tmp_path: Path) -> None:
    args, output = _arguments(tmp_path, "timesfm", "--iterations", "0")

    assert model_runtime.main(args) == 1
    assert not (tmp_path / "runtime.events").exists()
    assert not output.exists()


def test_nonfinite_latency_gate_does_not_publish_comparison(
    tmp_path: Path,
) -> None:
    args, output = _arguments(tmp_path, "timesfm")
    assert model_runtime.main(args) == 0
    comparison = tmp_path / "comparison.json"
    assert (
        model_runtime.main(
            [
                "compare",
                "--baseline",
                str(output),
                "--candidate",
                str(output),
                "--output",
                str(comparison),
                "--require-latency-improvement-pct",
                "nan",
            ]
        )
        == 1
    )
    assert not comparison.exists()


def test_invalid_report_metrics_do_not_bypass_gate(tmp_path: Path) -> None:
    args, output = _arguments(tmp_path, "timesfm")
    assert model_runtime.main(args) == 0
    candidate = tmp_path / "non-finite.json"
    candidate.write_text(
        re.sub(r'("p50_ms": )[^,]+', r"\g<1>NaN", output.read_text())
    )
    comparison = tmp_path / "comparison.json"
    assert (
        model_runtime.main(
            [
                "compare",
                "--baseline",
                str(output),
                "--candidate",
                str(candidate),
                "--output",
                str(comparison),
            ]
        )
        == 1
    )
    assert not comparison.exists()


def test_failed_latency_gate_preserves_comparison(tmp_path: Path) -> None:
    args, output = _arguments(tmp_path, "timesfm")
    assert model_runtime.main(args) == 0
    comparison = tmp_path / "comparison.json"
    assert (
        model_runtime.main(
            [
                "compare",
                "--baseline",
                str(output),
                "--candidate",
                str(output),
                "--output",
                str(comparison),
                "--require-latency-improvement-pct",
                "10",
            ]
        )
        == 2
    )
    assert comparison.is_file()


def test_whisper_legacy_file_keeps_provider_and_load_compatibility(
    tmp_path: Path,
) -> None:
    implementation = (
        _IMPLEMENTATION
        + """
class WhisperModel(FixtureModel):
    name = "whisper"

    def load(self, artifact_path, *, compute_type):
        super().load(artifact_path, compute_type=compute_type)
        self._embedding_inference = object()
        self._segmentation_session = SimpleNamespace(
            get_providers=lambda: ["CPUExecutionProvider"],
        )
"""
    )
    args, output = _arguments(
        tmp_path,
        "whisper",
        "--input",
        str(_tiny_audio(tmp_path)),
        "--download",
        implementation=implementation,
    )
    assert model_runtime.main(args) == 0
    report = _Output.model_validate_json(output.read_text())
    assert report.metadata.providers == ["CPUExecutionProvider"]
    assert (tmp_path / "runtime.events").read_text().splitlines()[:2] == [
        "download:float32",
        "load:[('compute_type', 'float32')]",
    ]


def test_whisper_inactive_runtime_requires_explicit_opt_out(
    tmp_path: Path,
) -> None:
    recording = _tiny_audio(tmp_path)
    implementation = _IMPLEMENTATION.replace(
        "diarization_enabled=True", "diarization_enabled=False"
    )
    args, output = _arguments(
        tmp_path,
        "whisper",
        "--input",
        str(recording),
        implementation=implementation,
    )
    assert model_runtime.main(args) == 1
    assert not output.exists()
    assert (tmp_path / "runtime.events").read_text().splitlines()[
        -1
    ] == "cleanup"

    assert model_runtime.main([*args, "--no-diarization"]) == 0
    metadata = _Output.model_validate_json(output.read_text()).metadata
    assert metadata.diarization is False
    assert metadata.providers == ["CPUExecutionProvider"]


@pytest.mark.parametrize("prepared_status", ["None", "SimpleNamespace()"])
def test_whisper_missing_status_fails_instead_of_using_private_fields(
    tmp_path: Path, prepared_status: str
) -> None:
    recording = _tiny_audio(tmp_path)
    implementation = (
        _IMPLEMENTATION
        + """
class WhisperModel(FixtureModel):
    name = "whisper"
    _embedding_inference = object()

    def runtime_status(self):
        return """
        + prepared_status
        + "\n"
    )
    args, output = _arguments(
        tmp_path,
        "whisper",
        "--input",
        str(recording),
        implementation=implementation,
    )
    assert model_runtime.main(args) == 1
    assert not output.exists()


def test_empty_audio_is_rejected_before_backend_setup(tmp_path: Path) -> None:
    recording = tmp_path / "empty.wav"
    with wave.open(str(recording), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(16_000)
        stream.writeframes(b"")

    args, output = _arguments(tmp_path, "whisper", "--input", str(recording))
    assert model_runtime.main(args) == 1
    assert not (tmp_path / "runtime.events").exists()
    assert not output.exists()


@pytest.mark.parametrize("implementation", ["# missing model", "class :(\n"])
def test_invalid_historical_file_restores_previous_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, implementation: str
) -> None:
    name = f"galadril_benchmark_timesfm_{abs(hash(tmp_path / 'implementation.py'))}"
    previous = ModuleType(name)
    monkeypatch.setitem(sys.modules, name, previous)
    args, output = _arguments(
        tmp_path, "timesfm", implementation=implementation
    )

    assert model_runtime.main(args) == 1
    assert sys.modules[name] is previous
    assert not (tmp_path / "runtime.events").exists()
    assert not output.exists()


def test_prediction_error_keeps_primary_failure_and_cleans_up(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    implementation = (
        _IMPLEMENTATION
        + """
class TimesFMModel(FixtureModel):
    name = "timesfm_forecast"

    def predict(self, request):
        raise RuntimeError("native fixture failed")

    def cleanup(self):
        super().cleanup()
        raise RuntimeError("cleanup fixture failed")
"""
    )
    args, output = _arguments(
        tmp_path, "timesfm", implementation=implementation
    )
    assert model_runtime.main(args) == 1
    assert "native fixture failed" in capsys.readouterr().err
    assert (tmp_path / "runtime.events").read_text().splitlines()[
        -1
    ] == "cleanup"
    assert not output.exists()


@pytest.mark.parametrize("model", ["siglip2", "owlv2", "grounded_sam"])
def test_prepares_image_model_with_a_local_fixture(
    tmp_path: Path, model: str
) -> None:
    image = tmp_path / "tiny.png"
    with Image.new("RGB", (4, 3)) as fixture:
        fixture.save(image)

    args, output = _arguments(tmp_path, model, "--input", str(image))
    assert model_runtime.main(args) == 0
    assert (
        _Output.model_validate_json(output.read_text()).measured_iterations == 2
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
