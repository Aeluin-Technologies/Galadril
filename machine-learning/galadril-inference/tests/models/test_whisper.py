"""Verify Whisper's audio and optional diarization contracts without weights."""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from types import MappingProxyType, ModuleType, SimpleNamespace
from typing import Protocol

import numpy as np
import pytest
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.audio import whisper
from numpy.typing import NDArray


@dataclass(frozen=True)
class _Segment:
    start: float
    end: float
    text: str


class _Transcribe(Protocol):
    def __call__(
        self,
        audio: NDArray[np.float32],
        *,
        task: str,
        language: str | None,
        vad_filter: bool,
    ) -> tuple[list[_Segment], SimpleNamespace]: ...


def _load_model(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    transcribe: _Transcribe,
    extract_embedding: Callable[[BytesIO], object],
) -> whisper.WhisperModel:
    def create_transcriber(**_options: object) -> SimpleNamespace:
        return SimpleNamespace(transcribe=transcribe)

    def create_speaker(**_options: object) -> SimpleNamespace:
        return SimpleNamespace(extract_embedding=extract_embedding)

    fast = ModuleType("faster_whisper")
    monkeypatch.setattr(fast, "WhisperModel", create_transcriber, raising=False)
    speaker = ModuleType("wespeakerruntime")
    monkeypatch.setattr(speaker, "Speaker", create_speaker, raising=False)
    monkeypatch.setitem(sys.modules, "faster_whisper", fast)
    monkeypatch.setitem(sys.modules, "wespeakerruntime", speaker)
    artifact = tmp_path / "segmentation.onnx"
    artifact.touch()

    def download(*, repo_id: str, filename: str, local_dir: str) -> str:
        assert repo_id == "onnx-community/pyannote-segmentation-3.0"
        assert filename == "onnx/model.onnx"
        assert Path(local_dir).is_dir()
        return str(artifact)

    def session(path: str, *, device: str) -> SimpleNamespace:
        assert path == str(artifact)
        assert device == "cpu"
        return SimpleNamespace(get_providers=lambda: ["CPUExecutionProvider"])

    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    monkeypatch.setattr(whisper, "create_session", session)
    model = whisper.WhisperModel()
    model.load(str(tmp_path), device="cpu")
    return model


@pytest.fixture
def transcript_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> whisper.WhisperModel:
    """Load the wrapper with one real-shaped transcription and a fake speaker."""

    def transcribe(
        audio: NDArray[np.float32],
        *,
        task: str,
        language: str | None,
        vad_filter: bool,
    ) -> tuple[list[_Segment], SimpleNamespace]:
        assert audio.dtype == np.float32
        assert audio.shape == (32_000,)
        assert task == "translate"
        assert language == "fr"
        assert vad_filter
        np.testing.assert_allclose(audio[160:-160], 1.0, atol=1e-4)
        return [_Segment(0.0, 2.0, " Bonjour")], SimpleNamespace(language="fr")

    def extract_embedding(wav: BytesIO) -> NDArray[np.float32]:
        assert wav.read(4) == b"RIFF"
        return np.array([[3.0, 4.0]], dtype=np.float32)

    return _load_model(monkeypatch, tmp_path, transcribe, extract_embedding)


def _request(**features: object) -> PredictionRequest:
    return PredictionRequest(
        "whisper",
        {
            "audio": {"waveform": np.ones((32_000, 2), dtype=np.float32)},
            "task": "translate",
            "language": "fr",
            **features,
        },
    )


@pytest.mark.parametrize("channels", [1, 2, 5])
def test_equal_channels_preserve_waveform(
    transcript_model: whisper.WhisperModel, channels: int
) -> None:
    """Downmixing equal channels is an identity for any tested channel count."""
    features: Mapping[str, object] = MappingProxyType(
        {
            "audio": {
                "waveform": np.ones((32_000, channels), dtype=np.float32)
            },
            "task": "translate",
            "language": "fr",
        }
    )
    request = PredictionRequest("whisper", features)
    assert transcript_model.predict(request).prediction == {
        "text": "Bonjour",
        "language": "fr",
        "chunks": [{"timestamp": [0.0, 2.0], "text": " Bonjour"}],
    }


def test_diarization_accepts_one_anchor(
    transcript_model: whisper.WhisperModel,
) -> None:
    prediction = transcript_model.predict(
        _request(enable_diarization=True)
    ).prediction

    expected_chunk = {
        "timestamp": [0.0, 2.0],
        "text": " Bonjour",
        "speaker": "SPEAKER_01",
        "speaker_embedding": pytest.approx([0.6, 0.8]),
    }
    assert prediction["chunks"] == [expected_chunk]


def test_runtime_status_is_a_loaded_snapshot(
    transcript_model: whisper.WhisperModel,
) -> None:
    status = transcript_model.runtime_status()
    assert status is not None
    assert status == whisper.WhisperRuntimeStatus(
        diarization_enabled=True, providers=("CPUExecutionProvider",)
    )
    transcript_model.cleanup()
    assert transcript_model.runtime_status() is None
    assert status.providers == ("CPUExecutionProvider",)


def test_stereo_resampling_preserves_duration(
    transcript_model: whisper.WhisperModel,
) -> None:
    recording = np.ones((96_000, 2), dtype=np.float32)
    result = transcript_model.predict(
        _request(audio={"waveform": recording, "sample_rate": 48_000})
    )
    assert result.prediction["text"] == "Bonjour"


def test_reload_clears_diarization_if_artifact_is_missing(
    transcript_model: whisper.WhisperModel,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    unavailable = tmp_path / "unavailable.onnx"

    def missing_artifact(**_options: object) -> str:
        return str(unavailable)

    monkeypatch.setattr("huggingface_hub.hf_hub_download", missing_artifact)
    transcript_model.load(str(tmp_path), device="cpu")
    assert transcript_model.runtime_status() == whisper.WhisperRuntimeStatus(
        diarization_enabled=False, providers=()
    )
    assert transcript_model.predict(
        _request(enable_diarization=True)
    ).prediction["chunks"] == [
        {
            "timestamp": [0.0, 2.0],
            "text": " Bonjour",
            "speaker": "UNKNOWN",
            "speaker_embedding": None,
        }
    ]
    transcript_model.cleanup()
    with pytest.raises(ModelLoadError, match="Model is not loaded"):
        transcript_model.predict(_request())


def test_download_falls_back_to_unquantized_segmentation(
    transcript_model: whisper.WhisperModel,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    attempted: list[str] = []

    def download(*, repo_id: str, filename: str, local_dir: str) -> str:
        assert repo_id == "onnx-community/pyannote-segmentation-3.0"
        attempted.append(filename)
        if filename == "onnx/model_fp16.onnx":
            raise FileNotFoundError("quantized fixture absent")
        return str(Path(local_dir) / filename)

    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    transcript_model.download(str(tmp_path / "new"), compute_type="fp16")
    assert attempted == ["onnx/model_fp16.onnx", "onnx/model.onnx"]


def test_inflight_prediction_keeps_its_diarization_resources(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    model: whisper.WhisperModel

    def transcribe(
        audio: NDArray[np.float32],
        *,
        task: str,
        language: str | None,
        vad_filter: bool,
    ) -> tuple[list[_Segment], SimpleNamespace]:
        model.cleanup()
        return [_Segment(0.0, 2.0, " Bonjour")], SimpleNamespace(language="fr")

    def extract_embedding(wav: BytesIO) -> object:
        assert wav.read(4) == b"RIFF"
        return [1.0, 0.0]

    model = _load_model(monkeypatch, tmp_path, transcribe, extract_embedding)
    prediction = model.predict(_request(enable_diarization=True)).prediction

    assert prediction["chunks"] == [
        {
            "timestamp": [0.0, 2.0],
            "text": " Bonjour",
            "speaker": "SPEAKER_01",
            "speaker_embedding": [1.0, 0.0],
        }
    ]
    with pytest.raises(ModelLoadError, match="Model is not loaded"):
        model.predict(_request())


@pytest.mark.parametrize(
    "features",
    [
        {"audio": {"waveform": [[0.0]]}},
        {"audio": {"waveform": np.array([], dtype=np.float32)}},
        {"audio": {"waveform": np.array([complex(1.0, 2.0)])}},
        {"audio": {"waveform": np.array([np.nan])}},
        {"audio": {"waveform": np.array([np.inf])}},
        {"audio": {"waveform": np.array([np.inf]), "sample_rate": 48_000}},
        {"audio": {"waveform": np.ones((1, 1, 1), dtype=np.float32)}},
        {"audio": {"waveform": np.ones(10), "sample_rate": True}},
        {"audio": {"waveform": np.ones(10), "sample_rate": 0}},
        {"task": "summarize"},
        {"language": 123},
        {"enable_diarization": "false"},
    ],
)
def test_rejects_malformed_features(
    transcript_model: whisper.WhisperModel, features: dict[str, object]
) -> None:
    with pytest.raises(SchemaValidationError):
        transcript_model.predict(_request(**features))


@pytest.mark.parametrize(
    "embedding",
    [np.zeros(2), [float("nan"), 1.0], ["invalid", 1.0], object()],
)
def test_invalid_embedding_preserves_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, embedding: object
) -> None:
    def transcribe(
        audio: NDArray[np.float32],
        *,
        task: str,
        language: str | None,
        vad_filter: bool,
    ) -> tuple[list[_Segment], SimpleNamespace]:
        return [_Segment(0.0, 2.0, " Bonjour")], SimpleNamespace(language="fr")

    def extract_embedding(wav: BytesIO) -> object:
        assert wav.read(4) == b"RIFF"
        return embedding

    model = _load_model(monkeypatch, tmp_path, transcribe, extract_embedding)
    prediction = model.predict(_request(enable_diarization=True)).prediction

    assert prediction["text"] == "Bonjour"
    assert prediction["chunks"] == [
        {
            "timestamp": [0.0, 2.0],
            "text": " Bonjour",
            "speaker": "UNKNOWN",
            "speaker_embedding": None,
        }
    ]


def test_diarization_preserves_order_and_clips_to_waveform(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Assign short segments and skip intervals beyond the available audio."""
    segments = [
        _Segment(0.0, 2.0, "first"),
        _Segment(2.0, 2.5, "short"),
        _Segment(2.5, 1e300, "second"),
        _Segment(6.0, 1e300, "outside"),
    ]

    def transcribe(
        audio: NDArray[np.float32],
        *,
        task: str,
        language: str | None,
        vad_filter: bool,
    ) -> tuple[list[_Segment], SimpleNamespace]:
        assert audio.size == 72_000
        return segments, SimpleNamespace(language=None)

    embeddings = iter(([4.0, 0.0], [3.0, 0.0], [0.0, 2.0]))

    def extract_embedding(wav: BytesIO) -> object:
        assert wav.read(4) == b"RIFF"
        return next(embeddings)

    model = _load_model(monkeypatch, tmp_path, transcribe, extract_embedding)
    result = model.predict(
        _request(
            audio={"waveform": np.ones(72_000, dtype=np.float32)},
            enable_diarization=True,
        )
    ).prediction

    assert result["text"] == "first short second outside"
    assert result["language"] == "fr"
    first_speaker, second_speaker = "SPEAKER_02", "SPEAKER_01"
    assert result["chunks"] == [
        {
            "timestamp": [0.0, 2.0],
            "text": "first",
            "speaker": first_speaker,
            "speaker_embedding": [1.0, 0.0],
        },
        {
            "timestamp": [2.0, 2.5],
            "text": "short",
            "speaker": first_speaker,
            "speaker_embedding": [1.0, 0.0],
        },
        {
            "timestamp": [2.5, 1e300],
            "text": "second",
            "speaker": second_speaker,
            "speaker_embedding": [0.0, 1.0],
        },
        {
            "timestamp": [6.0, 1e300],
            "text": "outside",
            "speaker": second_speaker,
            "speaker_embedding": [0.0, 1.0],
        },
    ]
    assert next(embeddings, None) is None


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
