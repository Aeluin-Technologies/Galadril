"""Translate local GLiNER predictions into source-backed Eru candidates."""

from __future__ import annotations

from importlib import import_module
from os import PathLike
from pathlib import Path
from typing import Protocol, TypedDict, runtime_checkable

from pydantic import FiniteFloat, TypeAdapter
from structlog.stdlib import get_logger

from eru.common.exceptions import ExtractionError, ModelResolutionError
from eru.common.types import EntityMention, ExtractedCandidate

logger = get_logger(__name__)


@runtime_checkable
class _GlinerLoader(Protocol):
    def from_pretrained(
        self, path: str, /, *, local_files_only: bool
    ) -> object: ...


@runtime_checkable
class _DevicePlacement(Protocol):
    def to(self, device: str, /) -> object: ...


@runtime_checkable
class _GlinerModel(Protocol):
    def encode_labels(self, labels: list[str], /) -> object: ...

    def batch_predict_with_embeds(
        self, texts: list[str], embeddings: object, labels: list[str], /
    ) -> object: ...


class _ScoredPrediction(TypedDict, total=False):
    score: FiniteFloat
    text: object
    start: object
    end: object
    label: object


class _PredictionSpan(TypedDict):
    text: str
    start: int
    end: int
    label: str


_SINGLE_DOCUMENT_PREDICTIONS = TypeAdapter(tuple[list[_ScoredPrediction]])
_PREDICTION_SPAN = TypeAdapter(_PredictionSpan)


def _load_local_model(model_path: str | PathLike[str] | None) -> object:
    if model_path is None or not Path(model_path).is_dir():
        raise ModelResolutionError("GLiNER requires a local artifact directory")

    loader: object = getattr(import_module("gliner"), "GLiNER", None)
    if not isinstance(loader, _GlinerLoader):
        raise ModelResolutionError("Installed GLiNER lacks its model loader")

    return loader.from_pretrained(str(model_path), local_files_only=True)


class GlinerExtractor:
    """Encode labels once and reuse them with the same model for all documents."""

    def __init__(
        self,
        labels: list[str],
        model: object | None = None,
        model_path: str | PathLike[str] | None = None,
        threshold: float = 0.3,
        device: str = "cpu",
    ) -> None:
        """Use a caller-supplied backend or load a local artifact.

        Args:
            labels: Classification labels supported by the extraction task.
            model: Backend providing label encoding and batch prediction.
            model_path: Directory for offline loading when no backend is supplied.
            threshold: Minimum finite prediction score accepted as evidence.
            device: Device passed to backends supporting placement.

        Raises:
            ExtractionError: If loading, placement, or encoding fails.
        """
        self.threshold = threshold
        self.labels = labels
        log = logger.bind(
            threshold=threshold, device=device, label_count=len(labels)
        )
        log.info("initializing_gliner_extractor")

        try:
            loaded = (
                model if model is not None else _load_local_model(model_path)
            )
            if isinstance(loaded, _DevicePlacement):
                loaded = loaded.to(device)
            if not isinstance(loaded, _GlinerModel):
                raise ModelResolutionError(
                    "GLiNER lacks the embedding prediction contract"
                )

            self.model = loaded
            self.label_embeddings = loaded.encode_labels(labels)
        except Exception as error:
            log.warning(
                "gliner_extractor_initialization_failed",
                error_type=type(error).__name__,
            )
            raise ExtractionError("GLiNER initialization failed") from None

        log.info("gliner_extractor_initialized_successfully")

    def extract(self, text: str) -> list[ExtractedCandidate]:
        """Return source-backed predictions meeting the configured score floor.

        Args:
            text: Source document to classify.

        Returns:
            Candidates in provider order, or an empty list for blank input.

        Raises:
            ExtractionError: If prediction fails or returns invalid evidence.
        """
        if not text.strip():
            return []

        log = logger.bind(text_length=len(text))
        log.info("gliner_extraction_started")

        try:
            batch = self.model.batch_predict_with_embeds(
                [text], self.label_embeddings, self.labels
            )
            (predictions,) = _SINGLE_DOCUMENT_PREDICTIONS.validate_python(batch)

            entities: list[ExtractedCandidate] = []
            for prediction in predictions:
                score = prediction.get("score", 0.0)
                if score < self.threshold:
                    continue

                span = _PREDICTION_SPAN.validate_python(prediction)
                mention = EntityMention(
                    text=span["text"],
                    start_char=span["start"],
                    end_char=span["end"],
                    score=score,
                )
                if not mention.matches_source(text):
                    raise ExtractionError(
                        "GLiNER predicted an ungrounded source span"
                    )

                entities.append(
                    ExtractedCandidate(
                        text=mention.text,
                        labels=[span["label"]],
                        mentions=[mention],
                        confidence=score,
                    )
                )
        except Exception as error:
            log.warning(
                "gliner_extraction_sequence_failed",
                error_type=type(error).__name__,
            )
            raise ExtractionError("GLiNER extraction sequence failed") from None

        log.info(
            "gliner_extraction_completed",
            total_extracted_candidates=len(entities),
            filtered_out_count=len(predictions) - len(entities),
        )
        return entities
