"""Exercise Whisper benchmark CLI and buffers with an offline ONNX double."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest
import whisper_segmentation_runtime as runner
from numpy.typing import NDArray
from pydantic import JsonValue, TypeAdapter


@dataclass(frozen=True)
class _GraphInput:
    name: str = "waveform"
    type: str = "tensor(float)"
    shape: Sequence[int | str | None] | None = (1, 1, None)


class _Session:
    def __init__(self) -> None:
        self.samples: list[NDArray[np.generic]] = []

    def get_inputs(self) -> Sequence[_GraphInput]:
        return [_GraphInput()]

    def get_outputs(self) -> Sequence[_GraphInput]:
        return []

    def get_providers(self) -> Sequence[str]:
        return ["CoreMLExecutionProvider", "CPUExecutionProvider"]

    def run(
        self,
        output_names: Sequence[str] | None,
        input_feed: Mapping[str, NDArray[np.generic]],
        /,
    ) -> Sequence[object]:
        assert output_names is None
        self.samples.append(input_feed["waveform"])
        return ()


def test_benchmark_rejects_nonpositive_samples_before_loading(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    model = tmp_path / "segmentation.onnx"
    model.touch()

    def unexpected_session(*_args: object, **_kwargs: object) -> _Session:
        pytest.fail("Invalid CLI options must fail before loading a session")

    monkeypatch.setattr(runner, "create_session", unexpected_session)

    assert (
        runner.main(
            [
                "--model-path",
                str(model),
                "--runtime",
                "optimized",
                "--samples",
                "0",
            ]
        )
        == 1
    )
    assert "samples" in capsys.readouterr().err


def test_benchmark_reports_session_initialization_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    model = tmp_path / "segmentation.onnx"
    model.touch()

    def failed_session(*_args: object, **_kwargs: object) -> _Session:
        raise RuntimeError("session unavailable")

    monkeypatch.setattr(runner, "create_session", failed_session)

    assert (
        runner.main(["--model-path", str(model), "--runtime", "optimized"]) == 1
    )
    assert capsys.readouterr().err == "benchmark failed: session unavailable\n"


@pytest.mark.parametrize("runtime", ["legacy", "optimized"])
def test_benchmark_reuses_the_waveform_and_records_provider_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    runtime: str,
) -> None:
    model = tmp_path / "segmentation.onnx"
    model.touch()
    output = tmp_path / "reports" / "sample.json"
    session = _Session()

    def create_session(model_path: Path, *, device: str) -> _Session:
        assert model_path == model
        assert device == "coreml"
        return session

    class _LegacyRuntime:
        def InferenceSession(
            self, path: str, *, providers: list[str]
        ) -> _Session:
            assert path == str(model)
            assert providers == [
                "CUDAExecutionProvider",
                "CoreMLExecutionProvider",
                "CPUExecutionProvider",
            ]
            return session

    def import_module(module: str) -> _LegacyRuntime:
        assert module == "onnxruntime"
        return _LegacyRuntime()

    monkeypatch.setattr(runner, "create_session", create_session)
    monkeypatch.setattr(runner, "import_module", import_module)

    assert (
        runner.main(
            [
                "--model-path",
                str(model),
                "--runtime",
                runtime,
                "--device",
                "coreml",
                "--samples",
                "160",
                "--warmup",
                "1",
                "--iterations",
                "2",
                "--output",
                str(output),
            ]
        )
        == 0
    )

    waveform, second, third = session.samples
    assert waveform is second is third
    assert waveform.shape == (1, 1, 160)
    assert waveform.dtype == np.dtype(np.float32)
    assert not waveform.any()
    rendered = output.read_text()
    report = TypeAdapter(dict[str, JsonValue]).validate_json(rendered)
    assert report["backend"] == f"onnxruntime-{runtime}"
    metadata = report["metadata"]
    assert isinstance(metadata, dict)
    assert metadata["providers"] == [
        "CoreMLExecutionProvider",
        "CPUExecutionProvider",
    ]
    assert capsys.readouterr().out == rendered


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
