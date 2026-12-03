"""Transcribe audio with Whisper and optionally identify speaker turns."""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from importlib import import_module
from io import BytesIO
from pathlib import Path
from typing import (
    Annotated,
    Literal,
    NotRequired,
    Protocol,
    TypedDict,
    TypeIs,
    runtime_checkable,
)

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel as BoundaryModel
from pydantic import (
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from structlog.stdlib import get_logger

from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import (
    ModelMeta,
    ModelSchema,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.models.base import BaseModel
from galadril_inference.models.runtime import OnnxSession, create_session

logger = get_logger(__name__)

_MODEL_NAME = "whisper"
_MODEL_VERSION = "1.1.0"
_SAMPLE_RATE = 16_000
_SEGMENTATION_REPO = "onnx-community/pyannote-segmentation-3.0"
_DEFAULT_SEGMENTATION_PATH = "onnx/model.onnx"
_MIN_SPEAKER_DURATION = 0.4
_MIN_ANCHOR_DURATION = 1.5
_CLUSTER_DISTANCE_THRESHOLD = 0.75
_ASSIGNMENT_DISTANCE_THRESHOLD = 0.80
type _Waveform = NDArray[np.float32]
type _SpeakerVector = NDArray[np.float32]
type _Task = Literal["transcribe", "translate"]


class _AudioInput(BoundaryModel):
    """Validated mono samples or a sample-by-channel matrix."""

    model_config = ConfigDict(arbitrary_types_allowed=True, strict=True)

    waveform: NDArray[np.generic]
    sample_rate: Annotated[int, Field(gt=0)] = _SAMPLE_RATE

    @field_validator("waveform")
    @classmethod
    def _validate_waveform(
        cls, waveform: NDArray[np.generic]
    ) -> NDArray[np.generic]:
        if not (
            waveform.ndim in (1, 2)
            and waveform.size
            and (
                np.issubdtype(waveform.dtype, np.integer)
                or np.issubdtype(waveform.dtype, np.floating)
            )
        ):
            raise ValueError(
                "Waveform must contain mono or multichannel real audio."
            )
        return waveform


class _PredictionFeatures(BoundaryModel):
    """Request fields accepted by the Whisper wrapper."""

    model_config = ConfigDict(strict=True)

    audio: _AudioInput
    task: _Task = "transcribe"
    language: str | None = None
    enable_diarization: bool = False


class _Segment(BoundaryModel):
    """Validated text and interval returned by the native transcriber."""

    model_config = ConfigDict(
        from_attributes=True, strict=True, allow_inf_nan=False
    )

    start: Annotated[float, Field(ge=0)]
    end: Annotated[float, Field(ge=0)] | None
    text: str

    @model_validator(mode="after")
    def _validate_interval(self) -> _Segment:
        if self.end is not None and self.end < self.start:
            raise ValueError("The segment ends before it starts.")
        return self


class _Chunk(TypedDict):
    timestamp: list[float | None]
    text: str
    speaker: NotRequired[str]
    speaker_embedding: NotRequired[list[float] | None]


@runtime_checkable
class _Transcriber(Protocol):
    def transcribe(
        self,
        audio: _Waveform,
        /,
        *,
        task: _Task,
        language: str | None,
        vad_filter: bool,
    ) -> tuple[Iterable[object], object]: ...


@runtime_checkable
class _WhisperRuntime(Protocol):
    def WhisperModel(
        self,
        *,
        model_size_or_path: str,
        device: str,
        compute_type: str,
        download_root: str,
    ) -> object: ...


@runtime_checkable
class _Speaker(Protocol):
    # WeSpeaker forwards the WAV buffer unchanged to torchaudio.load.
    def extract_embedding(self, wav: BytesIO, /) -> object: ...


@runtime_checkable
class _SpeakerRuntime(Protocol):
    def Speaker(self, *, lang: str) -> object: ...


class _Clusterer(Protocol):
    def fit_predict(self, values: _SpeakerVector, /) -> object: ...


@runtime_checkable
class _ClusteringRuntime(Protocol):
    def AgglomerativeClustering(
        self,
        *,
        n_clusters: int | None,
        metric: str,
        linkage: str,
        distance_threshold: float,
    ) -> _Clusterer: ...


@runtime_checkable
class _WaveWriter(Protocol):
    def write(self, file: BytesIO, rate: int, data: _Waveform, /) -> None: ...


@dataclass(frozen=True, slots=True)
class _Diarization:
    """Keep the optional native resources alive as one usable backend."""

    segmentation: OnnxSession
    speaker: _Speaker


@dataclass(frozen=True, slots=True)
class _LoadedWhisper:
    """Keep the backends of one successful load together for each prediction."""

    transcriber: _Transcriber
    diarization: _Diarization | None


@dataclass(frozen=True, slots=True)
class WhisperRuntimeStatus:
    """Observable capabilities of one loaded Whisper generation."""

    diarization_enabled: bool
    providers: tuple[str, ...]


def _requested_segmentation_artifact(compute_type: str) -> str:
    if compute_type in ("float16", "fp16"):
        return "onnx/model_fp16.onnx"
    if compute_type == "int8":
        return "onnx/model_int8.onnx"
    return _DEFAULT_SEGMENTATION_PATH


def _download_segmentation(directory: Path, compute_type: str) -> str:
    from huggingface_hub import hf_hub_download

    directory.mkdir(parents=True, exist_ok=True)
    artifact = _requested_segmentation_artifact(compute_type)
    try:
        return hf_hub_download(
            repo_id=_SEGMENTATION_REPO,
            filename=artifact,
            local_dir=str(directory),
        )
    except Exception:
        logger.info("segmentation_artifact_fallback", artifact=artifact)
        return hf_hub_download(
            repo_id=_SEGMENTATION_REPO,
            filename=_DEFAULT_SEGMENTATION_PATH,
            local_dir=str(directory),
        )


def _create_transcriber(
    directory: Path, device: str, compute_type: str
) -> object:
    runtime = import_module("faster_whisper")
    if not isinstance(runtime, _WhisperRuntime):
        raise ModelLoadError(
            _MODEL_NAME, "faster-whisper has no WhisperModel factory."
        )
    directory.mkdir(parents=True, exist_ok=True)
    return runtime.WhisperModel(
        model_size_or_path="base",
        device=device,
        compute_type=compute_type,
        download_root=str(directory),
    )


def _create_speaker() -> _Speaker:
    runtime = import_module("wespeakerruntime")
    if not isinstance(runtime, _SpeakerRuntime):
        raise ModelLoadError(_MODEL_NAME, "WeSpeaker has no Speaker factory.")
    speaker = runtime.Speaker(lang="en")
    if not isinstance(speaker, _Speaker):
        raise ModelLoadError(
            _MODEL_NAME, "WeSpeaker has no embedding interface."
        )
    return speaker


def _load_diarization(path: str, device: str) -> _Diarization | None:
    if not Path(path).exists():
        logger.warning("segmentation_artifact_missing")
        return None
    try:
        speaker = _create_speaker()
        segmentation = create_session(path, device=device)
    except ImportError:
        logger.warning("diarization_dependency_missing")
        return None
    return _Diarization(segmentation, speaker)


def _prepare_waveform(audio: _AudioInput) -> _Waveform:
    array = audio.waveform
    if array.ndim == 1 and audio.sample_rate == _SAMPLE_RATE:
        waveform = array.astype(np.float32, copy=False)
    else:
        if array.dtype.type is np.float32:
            waveform = _resample_audio(
                array.astype(np.float32, copy=False), audio.sample_rate
            )
        elif array.dtype.type is np.float16:
            waveform = _resample_audio(
                array.astype(np.float16, copy=False), audio.sample_rate
            )
        elif array.dtype.type is np.longdouble:
            waveform = _resample_audio(
                array.astype(np.longdouble, copy=False), audio.sample_rate
            )
        else:
            waveform = _resample_audio(
                array.astype(np.float64, copy=False), audio.sample_rate
            )
    if not np.isfinite(waveform).all():
        raise SchemaValidationError(
            _MODEL_NAME, ["audio.waveform must contain finite float32 samples."]
        )
    return waveform


def _resample_audio(
    samples: NDArray[np.float16]
    | NDArray[np.float32]
    | NDArray[np.float64]
    | NDArray[np.longdouble],
    sample_rate: int,
) -> _Waveform:
    if samples.ndim == 2:
        samples = samples.mean(axis=1)
    if sample_rate != _SAMPLE_RATE:
        import librosa
        from librosa.util.exceptions import ParameterError

        try:
            samples = librosa.resample(
                y=samples, orig_sr=sample_rate, target_sr=_SAMPLE_RATE
            )
        except ParameterError:
            raise SchemaValidationError(
                _MODEL_NAME,
                [
                    "audio could not be resampled from the supplied waveform and sample rate."
                ],
            ) from None
    return samples.astype(np.float32, copy=False)


def _trim_silence(waveform: _Waveform) -> _Waveform:
    """Retain the interval between the first and last energetic 100 ms frames."""
    frame_length = _SAMPLE_RATE // 10
    if not waveform.size:
        return waveform
    energies = [
        float(np.sum(waveform[start : start + frame_length] ** 2))
        for start in range(0, waveform.size, frame_length)
    ]
    threshold = float(np.float32(max(energies)) * 0.1)
    active_frames = [
        index for index, energy in enumerate(energies) if energy > threshold
    ]
    if not active_frames:
        return waveform
    start = active_frames[0] * frame_length
    end = (active_frames[-1] + 1) * frame_length
    return waveform[start:end]


def _speaker_embedding(
    speaker: _Speaker, writer: _WaveWriter, waveform: _Waveform
) -> _SpeakerVector:
    with BytesIO() as wav:
        writer.write(wav, _SAMPLE_RATE, waveform)
        wav.seek(0)
        raw = speaker.extract_embedding(wav)
    vector = _as_speaker_vector(raw)
    norm = float(np.linalg.norm(vector))
    if not vector.size or not np.isfinite(norm) or norm == 0.0:
        raise ValueError("WeSpeaker returned an empty or invalid embedding.")
    return vector / (norm + 1e-8)


def _is_numpy_array(raw: object) -> TypeIs[NDArray[np.generic]]:
    return isinstance(raw, np.ndarray)


def _is_list(raw: object) -> TypeIs[list[object]]:
    return isinstance(raw, list)


def _as_speaker_vector(raw: object) -> _SpeakerVector:
    if _is_numpy_array(raw):
        if not (
            np.issubdtype(raw.dtype, np.floating)
            or np.issubdtype(raw.dtype, np.integer)
        ):
            raise ValueError("WeSpeaker returned a non-numeric embedding.")
        return raw.astype(np.float32, copy=False).reshape(-1)
    if _is_list(raw):
        # The pinned runtime returns a NumPy array. Some providers use a list.
        numbers: list[float] = []
        for value in raw:
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise ValueError("WeSpeaker returned a non-numeric embedding.")
            numbers.append(value)
        return np.asarray(numbers, dtype=np.float32)
    raise ValueError("WeSpeaker did not return an embedding vector.")


def _cluster_anchor_embeddings(
    embeddings: list[_SpeakerVector],
) -> list[int]:
    if len(embeddings) == 1:
        return [0]
    runtime = import_module("sklearn.cluster")
    if not isinstance(runtime, _ClusteringRuntime):
        raise RuntimeError(
            "scikit-learn does not expose agglomerative clustering."
        )
    clusterer = runtime.AgglomerativeClustering(
        n_clusters=None,
        metric="cosine",
        linkage="average",
        distance_threshold=_CLUSTER_DISTANCE_THRESHOLD,
    )
    raw = clusterer.fit_predict(np.stack(embeddings))
    if (
        not _is_numpy_array(raw)
        or raw.shape != (len(embeddings),)
        or not np.issubdtype(raw.dtype, np.signedinteger)
    ):
        raise RuntimeError(
            "Clustering did not return one integer label per anchor."
        )
    return list(raw.astype(np.intp, copy=False))


def _speaker_centroids(
    anchor_indices: list[int], embeddings: dict[int, _SpeakerVector]
) -> tuple[dict[int, str], dict[str, _SpeakerVector]]:
    groups: dict[str, list[_SpeakerVector]] = {}
    assignment: dict[int, str] = {}
    labels = _cluster_anchor_embeddings(
        [embeddings[index] for index in anchor_indices]
    )
    for index, label in zip(anchor_indices, labels, strict=True):
        name = f"SPEAKER_{label + 1:02d}"
        assignment[index] = name
        groups.setdefault(name, []).append(embeddings[index])

    centroids: dict[str, _SpeakerVector] = {}
    for name, vectors in groups.items():
        mean = np.mean(vectors, axis=0, dtype=np.float32)
        centroids[name] = mean / (float(np.linalg.norm(mean)) + 1e-8)
    return assignment, centroids


def _collect_speaker_embeddings(
    speaker: _Speaker, segments: list[_Segment], waveform: _Waveform
) -> tuple[dict[int, _SpeakerVector], list[int]]:
    """Extract consistent embeddings only for intervals inside the audio buffer."""
    writer = import_module("scipy.io.wavfile")
    if not isinstance(writer, _WaveWriter):
        raise RuntimeError("SciPy does not expose WAV encoding.")

    embeddings: dict[int, _SpeakerVector] = {}
    anchor_indices: list[int] = []
    waveform_duration = waveform.size / _SAMPLE_RATE
    expected_shape: tuple[int, ...] | None = None
    for index, segment in enumerate(segments):
        if segment.start >= waveform_duration:
            continue
        start = int(segment.start * _SAMPLE_RATE)
        end_time = (
            segment.end if segment.end is not None else segment.start + 1.0
        )
        end = (
            waveform.size
            if end_time >= waveform_duration
            else int(end_time * _SAMPLE_RATE)
        )
        trimmed = _trim_silence(waveform[start:end])
        duration = trimmed.size / _SAMPLE_RATE
        if duration < _MIN_SPEAKER_DURATION:
            continue
        try:
            embedding = _speaker_embedding(speaker, writer, trimmed)
            if expected_shape is not None and embedding.shape != expected_shape:
                raise ValueError(
                    "WeSpeaker returned an inconsistent embedding dimension."
                )
        except Exception as exc:
            logger.warning(
                "speaker_embedding_failed", error_type=type(exc).__name__
            )
            continue

        expected_shape = embedding.shape
        embeddings[index] = embedding
        if duration >= _MIN_ANCHOR_DURATION:
            anchor_indices.append(index)
    return embeddings, anchor_indices


class WhisperModel(BaseModel):
    """Whisper transcription with optional WeSpeaker embeddings and diarization."""

    def __init__(self) -> None:
        """Initialize an unloaded model."""
        self._loaded: _LoadedWhisper | None = None

    def meta(self) -> ModelMeta:
        """Return the immutable identity of this model."""
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description="Whisper model with Pyannote Segmentation (ONNX) and WeSpeaker Embeddings.",
            tags={
                "domain": "audio",
                "backend": "faster-whisper+onnx+wespeaker",
                "framework": "numpy",
            },
        )

    def load(
        self,
        artifact_path: str,
        compute_type: str = "default",
        device: str = "auto",
    ) -> None:
        """Load Whisper and the optional diarization backends into the wrapper."""
        try:
            artifacts = Path(artifact_path)
            requested_device = os.getenv("GALADRIL_DEVICE", device).lower()
            native_device = "cpu" if requested_device == "cpu" else "auto"
            transcriber = _create_transcriber(
                artifacts / "whisper", native_device, compute_type
            )
            if not isinstance(transcriber, _Transcriber):
                raise ModelLoadError(
                    _MODEL_NAME,
                    "faster-whisper has no transcription interface.",
                )
            segmentation_path = _download_segmentation(
                artifacts / "diarization", compute_type
            )

            diarization = _load_diarization(segmentation_path, device)
            providers: Sequence[str] = (
                []
                if diarization is None
                else diarization.segmentation.get_providers()
            )
            self._loaded = _LoadedWhisper(transcriber, diarization)
            logger.info(
                "model_loaded",
                model_name=_MODEL_NAME,
                backend="faster-whisper",
                diarization_enabled=diarization is not None,
                embeddings_enabled=diarization is not None,
                providers=providers,
            )
        except ModelLoadError:
            raise
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def download(self, target_path: str, compute_type: str = "default") -> None:
        """Download the Whisper and segmentation artifacts into target_path."""
        try:
            artifacts = Path(target_path)
            _create_transcriber(artifacts / "whisper", "cpu", compute_type)
            _download_segmentation(artifacts / "diarization", compute_type)
        except ModelLoadError:
            raise
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def cleanup(self) -> None:
        """Release the active backends once any in-flight call finishes."""
        self._loaded = None
        logger.info("model_cleaned_up", model_name=_MODEL_NAME)

    def runtime_status(self) -> WhisperRuntimeStatus | None:
        """Report ONNX providers and diarization support, or None when unloaded."""
        loaded = self._loaded
        if loaded is None:
            return None

        diarization = loaded.diarization
        return WhisperRuntimeStatus(
            diarization_enabled=diarization is not None,
            providers=(
                tuple(diarization.segmentation.get_providers())
                if diarization is not None
                else ()
            ),
        )

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Run inference on a mono waveform or a sample-by-channel matrix.

        Keep the selected backends alive for the duration of this call. The
        caller must keep the waveform stable while inference reads it.

        Raises:
            ModelLoadError: Whisper has not been loaded.
            SchemaValidationError: The request fails the audio feature contract.
            RuntimeError: Native preprocessing, transcription or diarization fails.
        """
        loaded = self._loaded
        if loaded is None:
            raise ModelLoadError(_MODEL_NAME, "Model is not loaded.")
        try:
            features = _PredictionFeatures.model_validate(
                dict(request.features)
            )
        except ValidationError as exc:
            raise SchemaValidationError(
                _MODEL_NAME,
                [
                    f"{'.'.join(map(str, issue['loc']))}: {issue['msg']}"
                    for issue in exc.errors(
                        include_url=False,
                        include_input=False,
                        include_context=False,
                    )
                ],
            ) from None

        try:
            waveform = _prepare_waveform(features.audio)
            native_segments, info = loaded.transcriber.transcribe(
                waveform,
                task=features.task,
                language=features.language,
                vad_filter=True,
            )
            try:
                segments = [
                    _Segment.model_validate(segment)
                    for segment in native_segments
                ]
            except ValidationError:
                raise RuntimeError(
                    "Whisper returned an invalid transcript segment."
                ) from None
            chunks: list[_Chunk] = [
                {
                    "timestamp": [segment.start, segment.end],
                    "text": segment.text,
                }
                for segment in segments
            ]
            if features.enable_diarization and chunks:
                self._annotate_diarization(
                    chunks, segments, waveform, loaded.diarization
                )
            language: object = getattr(info, "language", None)
            return PredictionResult(
                model_name=_MODEL_NAME,
                model_version=_MODEL_VERSION,
                prediction={
                    "text": " ".join(
                        segment.text for segment in segments
                    ).strip(),
                    "chunks": chunks,
                    "language": language
                    if isinstance(language, str)
                    else features.language,
                },
                confidence=1.0,
            )
        except SchemaValidationError:
            raise
        except Exception as exc:
            raise RuntimeError("Whisper inference failed.") from exc

    @staticmethod
    def _annotate_diarization(
        chunks: list[_Chunk],
        segments: list[_Segment],
        waveform: _Waveform,
        diarization: _Diarization | None,
    ) -> None:
        """Attach cluster identities while preserving transcription and order."""
        embeddings, anchor_indices = (
            ({}, [])
            if diarization is None
            else _collect_speaker_embeddings(
                diarization.speaker, segments, waveform
            )
        )

        if not embeddings:
            for chunk in chunks:
                chunk["speaker"] = "UNKNOWN"
                chunk["speaker_embedding"] = None
            return

        assignment, centroids = _speaker_centroids(
            anchor_indices or list(embeddings), embeddings
        )
        from scipy.spatial.distance import cdist

        names = list(centroids)
        matrix = np.stack(list(centroids.values()))
        speaker_embeddings: dict[str, list[float]] = {
            name: [float(value) for value in centroid.flat]
            for name, centroid in centroids.items()
        }
        last_speaker = "UNKNOWN"
        for index, chunk in enumerate(chunks):
            name = assignment.get(index)
            if (
                name is None
                and (embedding := embeddings.get(index)) is not None
            ):
                distances = cdist(
                    embedding.reshape(1, -1), matrix, metric="cosine"
                ).ravel()
                if float(distances.min()) < _ASSIGNMENT_DISTANCE_THRESHOLD:
                    name = names[int(np.argmin(distances))]
            last_speaker = name if name is not None else last_speaker
            chunk["speaker"] = last_speaker
            centroid = speaker_embeddings.get(last_speaker)
            chunk["speaker_embedding"] = (
                centroid.copy() if centroid is not None else None
            )

    def input_schema(self) -> ModelSchema:
        """Describe the validated Whisper features without serializing arrays."""
        return {
            "type": "object",
            "required": ["audio"],
            "properties": {
                "audio": {
                    "type": "object",
                    "properties": {
                        "waveform": {
                            "description": "NumPy ndarray of the audio"
                        },
                        "sample_rate": {
                            "type": "integer",
                            "minimum": 1,
                            "default": _SAMPLE_RATE,
                        },
                    },
                },
                "task": {
                    "type": "string",
                    "enum": ["transcribe", "translate"],
                    "default": "transcribe",
                },
                "language": {"type": ["string", "null"]},
                "enable_diarization": {"type": "boolean", "default": False},
            },
        }

    def output_schema(self) -> ModelSchema:
        """Describe named transcription and optional diarization outputs."""
        return {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "chunks": {"type": "array"},
                "language": {"type": ["string", "null"]},
            },
        }
