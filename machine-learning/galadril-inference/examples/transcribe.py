"""Transcribe bounded local audio and summarize speaker embeddings."""

from __future__ import annotations

import asyncio
import sys
from importlib import import_module
from pathlib import Path
from types import TracebackType
from typing import Annotated, Literal, Protocol, TypeIs, cast, runtime_checkable

import numpy as np
from galadril_inference import InferenceEngine, PredictionRequest
from galadril_inference.common.exceptions import GaladrilInferenceError
from galadril_inference.common.types import PredictionResult
from galadril_inference.loading.loader import ArtifactLoader
from inference_lifecycle import run_example_prediction
from numpy.typing import NDArray
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    ValidationError,
    field_validator,
)

EXAMPLES_DIR = Path(__file__).parent.resolve()
AUDIO_PATH = EXAMPLES_DIR / "audio" / "galadriel.mp3"
_MODEL_NAME = "whisper"
_MAX_PCM_BYTES = 64 * 1024**2
_MAX_AUDIO_SECONDS = 15 * 60

type _Seconds = Annotated[FiniteFloat, Field(ge=0)]
type _Timestamp = Annotated[
    tuple[_Seconds, _Seconds | None], Field(strict=False)
]
type _Samples = np.ndarray[tuple[int, ...], np.dtype[np.generic]]


class _TranscriptChunk(BaseModel):
    model_config = ConfigDict(strict=True)

    timestamp: _Timestamp
    text: str
    speaker: str | None = None
    speaker_embedding: list[FiniteFloat] | None = None

    @field_validator("timestamp")
    @classmethod
    def _ordered_timestamp(cls, value: _Timestamp) -> _Timestamp:
        start, end = value
        if end is not None and end < start:
            raise ValueError("Transcript end precedes its start.")
        return value


class _Transcript(BaseModel):
    model_config = ConfigDict(strict=True)

    chunks: list[_TranscriptChunk]


@runtime_checkable
class _SoundFileModule(Protocol):
    def SoundFile(self, path: str, /, *, mode: Literal["r"]) -> object: ...


@runtime_checkable
class _SoundFile(Protocol):
    frames: int
    samplerate: int
    channels: int

    def __enter__(self) -> _SoundFile: ...
    def __exit__(
        self,
        _type: type[BaseException] | None,
        _error: BaseException | None,
        _traceback: TracebackType | None,
        /,
    ) -> object: ...
    def read(self, frames: int, /, *, dtype: Literal["float32"]) -> object: ...


def _is_samples(value: object) -> TypeIs[_Samples]:
    return isinstance(value, np.ndarray)


class HuggingFaceMockLoader(ArtifactLoader):
    """Provide the example's existing flat artifact path to Whisper."""

    async def resolve(self, model_name: str, version: str) -> str:
        return str(EXAMPLES_DIR / "artifacts" / _MODEL_NAME)

    async def exists(self, model_name: str, version: str) -> bool:
        return model_name == _MODEL_NAME

    async def upload(
        self, model_name: str, version: str, local_path: str
    ) -> None:
        raise ValueError("This example loader only resolves Whisper artifacts.")


def _read_audio(path: Path) -> tuple[NDArray[np.float32], int]:
    """Inspect duration and decoded size before asking SoundFile to allocate."""
    decoder = import_module("soundfile")
    if not isinstance(decoder, _SoundFileModule):
        raise RuntimeError("The installed audio decoder cannot open files.")

    opened = decoder.SoundFile(str(path), mode="r")
    if not isinstance(opened, _SoundFile):
        raise RuntimeError(
            "The installed audio decoder returned an invalid stream."
        )

    with opened as audio:
        frames, sample_rate, channels = (
            audio.frames,
            audio.samplerate,
            audio.channels,
        )
        if (
            min(frames, sample_rate, channels) < 1
            or frames * channels * np.dtype(np.float32).itemsize
            > _MAX_PCM_BYTES
            or frames > sample_rate * _MAX_AUDIO_SECONDS
        ):
            raise ValueError(
                "Audio exceeds the example's decoded audio budget."
            )
        samples = audio.read(frames, dtype="float32")

    shape = (frames,) if channels == 1 else (frames, channels)
    if (
        not _is_samples(samples)
        or samples.shape != shape
        or samples.dtype != np.float32
        or not np.isfinite(samples).all()
    ):
        raise ValueError(
            "Audio decoder did not return a complete finite waveform."
        )
    return cast(NDArray[np.float32], samples), sample_rate


def _print_transcript(result: PredictionResult) -> None:
    try:
        transcript = _Transcript.model_validate(result.prediction)
    except ValidationError:
        raise ValueError("Whisper returned an invalid transcript.") from None

    current_speaker: str | None = None
    speaker_dimensions: dict[str, int] = {}
    for chunk in transcript.chunks:
        start, end = chunk.timestamp
        end_time = "end" if end is None else f"{end:.2f}s"
        text = chunk.text.strip()
        speaker = chunk.speaker
        if speaker is None:
            current_speaker = None
            print(f"[{start:.2f}s - {end_time}] {text}")
            continue

        if chunk.speaker_embedding is not None:
            speaker_dimensions.setdefault(speaker, len(chunk.speaker_embedding))
        if speaker != current_speaker:
            print(f"\n[{speaker}]:")
            current_speaker = speaker
        print(f"  ({start:.2f}s - {end_time}) {text}")

    if speaker_dimensions:
        print("\n--- Speakers ---")
        for speaker, dimensions in speaker_dimensions.items():
            print(f"Speaker {speaker} : embedding = {dimensions} dimensions")
    print(f"\nLatency: {result.latency_ms:.2f} ms")


async def main() -> None:
    """Read the demo file and release Whisper after transcribing it."""
    if not await asyncio.to_thread(AUDIO_PATH.is_file):
        print(f"No file found at {AUDIO_PATH}.")
        return

    waveform, sample_rate = await asyncio.to_thread(_read_audio, AUDIO_PATH)
    engine = InferenceEngine(loader=HuggingFaceMockLoader())
    request = PredictionRequest(
        model_name=_MODEL_NAME,
        features={
            "audio": {"waveform": waveform, "sample_rate": sample_rate},
            "task": "transcribe",
            "enable_diarization": True,
        },
    )
    _print_transcript(await run_example_prediction(engine, request))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (OSError, ValueError, RuntimeError, GaladrilInferenceError) as error:
        print(f"Transcription example failed: {error}", file=sys.stderr)
        raise SystemExit(1) from None
