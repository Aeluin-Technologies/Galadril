"""Exercise the runnable media examples with local data and no model weights."""

from __future__ import annotations

import asyncio
import math
import wave
from collections.abc import Callable, Mapping
from importlib import import_module
from pathlib import Path
from threading import Event, get_ident

import geolocalization
import numpy as np
import pytest
import transcribe
from galadril_inference.common.types import PredictionRequest, PredictionResult
from galadril_inference.models.base import BaseModel


class _Engine:
    def __init__(
        self,
        predict: Callable[[PredictionRequest], Mapping[str, object]],
        *,
        fail_on_unload: bool = False,
    ) -> None:
        self._predict = predict
        self._fail_on_unload = fail_on_unload
        self.loaded: list[str] = []
        self.unloaded: list[str] = []

    def create(self, *, loader: object) -> _Engine:
        assert loader is not None
        return self

    async def load_model(
        self,
        name: str,
        *,
        initialize: Callable[[BaseModel, str], None] | None = None,
    ) -> None:
        self.loaded.append(name)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        return PredictionResult(
            request.model_name, "fixture", self._predict(request)
        )

    def unload_model(self, name: str) -> None:
        self.unloaded.append(name)
        if self._fail_on_unload:
            raise RuntimeError("fixture cleanup")


def _audio_fixture(path: Path) -> None:
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16_000)
        audio.writeframes(b"\x00\x00" * 100)


def test_transcript_releases_model_after_bad_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "example.wav"
    _audio_fixture(path)
    engine = _Engine(
        lambda _request: {"chunks": [{"timestamp": [1.0], "text": "broken"}]}
    )
    monkeypatch.setattr(transcribe, "AUDIO_PATH", path)
    monkeypatch.setattr(transcribe, "InferenceEngine", engine.create)

    with pytest.raises(ValueError, match="invalid transcript"):
        asyncio.run(transcribe.main())

    assert engine.unloaded == ["whisper"]


def test_transcript_keeps_zero_timestamp_and_speaker_dimensions(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "example.wav"
    _audio_fixture(path)
    engine = _Engine(
        lambda _request: {
            "chunks": [
                {
                    "timestamp": [0.0, 0.0],
                    "text": " hello ",
                    "speaker": "S0",
                    "speaker_embedding": [0.0, 1.0],
                },
                {"timestamp": [1.0, None], "text": "world", "speaker": "S0"},
            ],
        }
    )
    monkeypatch.setattr(transcribe, "AUDIO_PATH", path)
    monkeypatch.setattr(transcribe, "InferenceEngine", engine.create)

    asyncio.run(transcribe.main())

    output = capsys.readouterr().out
    assert "(0.00s - 0.00s) hello" in output
    assert "(1.00s - end) world" in output
    assert "Speaker S0 : embedding = 2 dimensions" in output
    assert engine.unloaded == ["whisper"]


def test_transcription_rejects_an_oversized_pcm_stream_before_loading(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class OversizedAudio:
        frames = 100_000_000
        channels = 2
        samplerate = 16_000
        closed = False

        def __enter__(self) -> OversizedAudio:
            return self

        def __exit__(self, *_error: object) -> None:
            self.closed = True

        def read(self, *_args: object, **_kwargs: object) -> object:
            raise AssertionError(
                "Oversized PCM must be rejected before decoding"
            )

    sound = OversizedAudio()

    def open_decoder(_path: str, mode: str = "r") -> OversizedAudio:
        assert mode == "r"
        return sound

    def read(_path: str, **_kwargs: object) -> object:
        raise AssertionError("Unbounded reads cannot inspect the frame budget")

    path = tmp_path / "example.wav"
    path.touch()
    engine = _Engine(lambda _request: {})
    monkeypatch.setattr(transcribe, "AUDIO_PATH", path)
    monkeypatch.setattr(transcribe, "InferenceEngine", engine.create)
    module = import_module("soundfile")
    monkeypatch.setattr(module, "SoundFile", open_decoder)
    monkeypatch.setattr(module, "read", read)

    with pytest.raises(ValueError, match="audio budget"):
        asyncio.run(transcribe.main())

    assert sound.closed
    assert engine.loaded == []


def test_transcription_rejects_nonfinite_pcm_after_closing_the_decoder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class NonfiniteAudio:
        frames = 2
        channels = 1
        samplerate = 16_000
        closed = False

        def __enter__(self) -> NonfiniteAudio:
            return self

        def __exit__(self, *_error: object) -> None:
            self.closed = True

        def read(self, frames: int, *, dtype: str) -> object:
            assert frames == self.frames and dtype == "float32"
            return np.asarray([0.0, float("nan")], dtype=np.float32)

    sound = NonfiniteAudio()

    def open_decoder(_path: str, mode: str = "r") -> NonfiniteAudio:
        assert mode == "r"
        return sound

    path = tmp_path / "example.wav"
    path.touch()
    engine = _Engine(lambda _request: {})
    monkeypatch.setattr(transcribe, "AUDIO_PATH", path)
    monkeypatch.setattr(transcribe, "InferenceEngine", engine.create)
    monkeypatch.setattr(import_module("soundfile"), "SoundFile", open_decoder)

    with pytest.raises(ValueError, match="complete finite waveform"):
        asyncio.run(transcribe.main())

    assert sound.closed
    assert engine.loaded == []


def test_missing_image_is_checked_before_model_load(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = _Engine(lambda _request: {})
    monkeypatch.setattr(geolocalization, "IMAGE_PATH", tmp_path / "missing.jpg")
    monkeypatch.setattr(geolocalization, "InferenceEngine", engine.create)

    asyncio.run(geolocalization.main())

    assert engine.loaded == []


def test_geolocation_displays_ranked_cpu_candidates_and_distance(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    image = tmp_path / "example.jpg"
    image.write_bytes(b"fixture")

    def predict(request: PredictionRequest) -> Mapping[str, object]:
        assert request.features == {
            "task": "image_to_gps",
            "image_path": str(image),
            "top_k": 3,
        }
        return {
            "predictions": [
                {"latitude": 47.2023, "longitude": -1.5369, "probability": 0.8},
                {"latitude": 47.0, "longitude": -1.0, "probability": 0.1},
            ]
        }

    engine = _Engine(predict)
    monkeypatch.setattr(geolocalization, "IMAGE_PATH", image)
    monkeypatch.setattr(geolocalization, "InferenceEngine", engine.create)

    asyncio.run(geolocalization.main())

    output = capsys.readouterr().out
    assert "[1] Coordinates: (47.2023, -1.5369) | Probability: 0.8000" in output
    assert "[2] Coordinates: (47.0000, -1.0000) | Probability: 0.1000" in output
    assert "Distance Error: 0.00 km" in output
    assert engine.unloaded == ["geoclip"]


def test_great_circle_distance_is_defined_at_antipodes() -> None:
    assert geolocalization.haversine_distance(
        0.015, 0.0, -0.015, 180.0
    ) == pytest.approx(math.pi * geolocalization.EARTH_RADIUS_KM)


@pytest.mark.parametrize(
    "predictions",
    [[], [{"latitude": 93.0, "longitude": 8.0, "probability": 0.6}]],
)
def test_geolocation_releases_model_after_bad_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, predictions: object
) -> None:
    image = tmp_path / "example.jpg"
    image.write_bytes(b"fixture")
    engine = _Engine(lambda _request: {"predictions": predictions})
    monkeypatch.setattr(geolocalization, "IMAGE_PATH", image)
    monkeypatch.setattr(geolocalization, "InferenceEngine", engine.create)

    with pytest.raises(ValueError, match="invalid location candidates"):
        asyncio.run(geolocalization.main())

    assert engine.unloaded == ["geoclip"]


def test_cleanup_failure_preserves_the_native_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    image = tmp_path / "example.jpg"
    image.write_bytes(b"fixture")

    def fail(_request: PredictionRequest) -> Mapping[str, object]:
        raise ValueError("fixture inference")

    engine = _Engine(fail, fail_on_unload=True)
    monkeypatch.setattr(geolocalization, "IMAGE_PATH", image)
    monkeypatch.setattr(geolocalization, "InferenceEngine", engine.create)

    with pytest.raises(ValueError, match="fixture inference") as caught:
        asyncio.run(geolocalization.main())

    assert caught.value.__notes__ == [
        "Model cleanup also failed: RuntimeError."
    ]
    assert engine.unloaded == ["geoclip"]


def test_geolocation_cancellation_waits_for_native_prediction(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started = Event()
    may_finish = Event()
    main_thread = get_ident()
    image = tmp_path / "example.jpg"
    image.write_bytes(b"fixture")

    def predict(_request: PredictionRequest) -> Mapping[str, object]:
        started.set()
        assert get_ident() != main_thread, (
            "Native inference must leave the event loop"
        )
        assert may_finish.wait(timeout=2.0)
        return {
            "predictions": [
                {"latitude": 47.0, "longitude": -1.0, "probability": 0.7}
            ]
        }

    engine = _Engine(predict)
    monkeypatch.setattr(geolocalization, "IMAGE_PATH", image)
    monkeypatch.setattr(geolocalization, "InferenceEngine", engine.create)

    async def scenario() -> None:
        job = asyncio.create_task(geolocalization.main())
        try:
            assert await asyncio.to_thread(started.wait, 2.0)
            if job.done():
                await job
            job.cancel()
            await asyncio.sleep(0)
            job.cancel()
            await asyncio.sleep(0)
            assert engine.unloaded == []
        finally:
            may_finish.set()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert engine.unloaded == ["geoclip"]

    asyncio.run(scenario())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
