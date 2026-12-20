"""Eru ESKG extraction model for unstructured text."""

from __future__ import annotations

import gc
import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from threading import Condition, Lock
from typing import Annotated, Protocol, runtime_checkable

from eru.common.types import ExtractedCandidate, RelationDef
from eru.engine import EruEngine
from eru.extractor.entity_merger import DefaultEntityMerger
from eru.extractor.gliner import GlinerExtractor
from eru.llm.reference_resolver import OutlinesReferenceResolver
from eru.llm.scribe import ScribeJsonModel
from eru.llm.semantic_normalizer import OutlinesSemanticNormalizer
from eru.logic.simple import ConstraintValidator
from eru.reasoner.outlines import OutlinesReasoner
from eru.reasoner.relation_candidates import DefaultRelationCandidateGenerator
from eru.schema import GraphSchema, RelationConstraint
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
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
from galadril_inference.models.base import BaseModel as GaladrilBaseModel

logger = get_logger(__name__)

_MODEL_NAME = "eru"
_MODEL_VERSION = "1.0.0"


class ExtractionEntity(BaseModel):
    """An entity whose identifier is referenced by extracted relations."""

    id: str = Field(description="Unique identifier")
    text: str = Field(description="Exact text span")
    type: str = Field(description="Entity type")


class ExtractionRelation(BaseModel):
    """A directed relation between two entities in the same extraction."""

    source_id: str
    target_id: str
    relation_type: str


class ExtractionGraph(BaseModel):
    """The concrete graph returned by the inference adapter."""

    entities: list[ExtractionEntity]
    relations: list[ExtractionRelation]


type NonemptyString = Annotated[str, Field(min_length=1)]


class RelationInput(BaseModel):
    """Parse configurable relation text and optional endpoint constraints."""

    model_config = ConfigDict(strict=True, hide_input_in_errors=True)

    name: NonemptyString
    description: NonemptyString
    examples: list[str] = Field(default_factory=list)
    allowed_sources: list[NonemptyString] | None = None
    allowed_targets: list[NonemptyString] | None = None


RELATIONS = TypeAdapter(list[RelationInput])
ENTITY_TYPES = TypeAdapter(list[NonemptyString])


@runtime_checkable
class _GlinerModel(Protocol):
    def encode_labels(self, labels: list[str], /) -> object: ...

    def batch_predict_with_embeds(
        self, texts: list[str], embeddings: object, labels: list[str], /
    ) -> object: ...


@runtime_checkable
class _GlinerLoader(Protocol):
    def from_pretrained(
        self, path: str, /, *, local_files_only: bool, map_location: str
    ) -> object: ...


def _load_gliner(artifact_path: Path) -> _GlinerModel:
    """Load and place a local model before publishing it to any request."""
    factory: object = getattr(import_module("gliner"), "GLiNER", None)
    if not isinstance(factory, _GlinerLoader):
        raise TypeError("Installed GLiNER lacks its pretrained model loader.")

    native = factory.from_pretrained(
        str(artifact_path), local_files_only=True, map_location="cpu"
    )
    if not isinstance(native, _GlinerModel):
        raise TypeError("GLiNER lacks the embedding prediction contract.")
    return native


@dataclass(frozen=True, slots=True)
class _LoadedEru:
    gliner: _GlinerModel
    scribe: ScribeJsonModel
    native_lock: Lock = field(default_factory=Lock)


@dataclass(frozen=True, slots=True)
class _RequestGliner:
    """Encode request labels and extract using an already placed backend."""

    runtime: _LoadedEru
    labels: list[str]

    def encode_labels(self, labels: list[str], /) -> object:
        return self.runtime.gliner.encode_labels(labels)

    def batch_predict_with_embeds(
        self, texts: list[str], embeddings: object, labels: list[str], /
    ) -> object:
        return self.runtime.gliner.batch_predict_with_embeds(
            texts, embeddings, labels
        )

    def extract(self, text: str) -> list[ExtractedCandidate]:
        # Serialize only the native operations. Subsequent Scribe work is independent.
        with self.runtime.native_lock:
            return GlinerExtractor(labels=self.labels, model=self).extract(text)


def _extraction_graph(graph: BaseModel) -> ExtractionGraph:
    if isinstance(graph, ExtractionGraph):
        return graph
    raise TypeError("Eru returned a graph outside its extraction contract.")


def parse_relation_config(
    raw_relations: object,
    labels: list[str],
    open_types: list[str],
) -> tuple[list[RelationDef], list[RelationConstraint]]:
    """Parse caller-supplied relations and default absent endpoint constraints.

    Raises:
        SchemaValidationError: If a relation or endpoint list is malformed.
    """
    try:
        inputs = RELATIONS.validate_python(
            [] if raw_relations is None else raw_relations, strict=True
        )
    except ValidationError:
        raise SchemaValidationError(
            _MODEL_NAME, ["Invalid 'relation_defs'."]
        ) from None

    all_types = set(labels) | set(open_types)
    if not inputs:
        inputs = [
            RelationInput(
                name="related_to",
                description="Generic relation between two extracted entities.",
            )
        ]

    definitions = [
        RelationDef(
            name=item.name, description=item.description, examples=item.examples
        )
        for item in inputs
    ]
    constraints = [
        RelationConstraint(
            relation=item.name,
            allowed_source=all_types
            if item.allowed_sources is None
            else set(item.allowed_sources),
            allowed_target=all_types
            if item.allowed_targets is None
            else set(item.allowed_targets),
        )
        for item in inputs
    ]
    return definitions, constraints


class EruExtractorModel(GaladrilBaseModel):
    """Local-library pipeline. Managed Vision uses eru.common.managed directly."""

    def __init__(self) -> None:
        self._runtime: _LoadedEru | None = None
        self._lifecycle = Lock()
        self._predictions = Condition()
        self._active_predictions = 0

    def meta(self) -> ModelMeta:
        """Returns model metadata consumed by galadril-inference."""
        return ModelMeta(
            name=_MODEL_NAME,
            version=_MODEL_VERSION,
            description="ESKG extraction with GLiNER2 and Scribe structured generation.",
            tags={
                "domain": "nlp",
                "task": "relation_extraction",
                "backend": "eru",
            },
        )

    def download(self, target_path: str) -> None:
        """Prepare the artifact root; upstream fetching is handled externally."""
        root = Path(target_path)
        root.mkdir(parents=True, exist_ok=True)
        (root / "gliner2").mkdir(exist_ok=True)

    def load(self, artifact_path: str) -> None:
        """Publish a local GLiNER backend and a Scribe client together.

        An existing runtime drains before its replacement loads, so reloads
        do not require memory for two copies of the model weights.

        Raises:
            ModelLoadError: If the local artifact or backend cannot be loaded.
        """
        if any(
            name in os.environ
            for name in (
                "GALADRIL_MODEL_GATEWAY_URL",
                "GALADRIL_MODEL_WORKLOAD_KEY_FILE",
                "GALADRIL_MODEL_RAY_BIND",
                "GALADRIL_MODEL_RAY_KEY_FILE",
            )
        ):
            raise ModelLoadError(
                _MODEL_NAME, "Use managed Eru structured generation"
            )
        with self._lifecycle:
            try:
                path = self._resolve_gliner2_path(Path(artifact_path))
                self._retire_runtime()
                gliner = _load_gliner(path)
                scribe = ScribeJsonModel(
                    os.environ.get(
                        "ERU_SCRIBE_ENDPOINT", "http://127.0.0.1:8092"
                    )
                )
            except ModelLoadError:
                raise
            except Exception as error:
                logger.warning(
                    "eru_model_load_failed", error_type=type(error).__name__
                )
                raise ModelLoadError(
                    _MODEL_NAME,
                    "Could not load the local GLiNER or Scribe backend.",
                ) from None

            with self._predictions:
                self._runtime = _LoadedEru(gliner, scribe)

        logger.info(
            "model_loaded", generation_backend="scribe", model_name=_MODEL_NAME
        )

    def cleanup(self) -> None:
        """Stop admitting predictions, drain existing work and close Scribe."""
        with self._lifecycle:
            self._retire_runtime()
        logger.info("model_cleaned_up", model_name=_MODEL_NAME)

    def _retire_runtime(self) -> None:
        """Drop the current runtime after its last prediction releases it."""
        with self._predictions:
            runtime = self._runtime
            self._runtime = None
            self._predictions.wait_for(lambda: self._active_predictions == 0)

        if runtime is not None:
            try:
                runtime.scribe.close()
            finally:
                del runtime
                gc.collect()

    @contextmanager
    def _prediction_runtime(self) -> Generator[_LoadedEru]:
        """Keep the backends alive independently of a command's async waiter."""
        with self._predictions:
            runtime = self._runtime
            if runtime is None:
                raise ModelLoadError(_MODEL_NAME, "Eru models are not loaded.")
            self._active_predictions += 1

        try:
            yield runtime
        finally:
            with self._predictions:
                self._active_predictions -= 1
                if self._active_predictions == 0:
                    self._predictions.notify_all()

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Extract a graph from one document using request-specific labels.

        Raises:
            ModelLoadError: If no runtime is accepting predictions.
            SchemaValidationError: If a request feature violates its contract.
            RuntimeError: If entity extraction or generation fails.
        """
        with self._prediction_runtime() as runtime:
            return self._predict_loaded(request, runtime)

    def _predict_loaded(
        self, request: PredictionRequest, runtime: _LoadedEru
    ) -> PredictionResult:
        if request.authenticated_tenant is None:
            raise SchemaValidationError(
                _MODEL_NAME, ["Eru requires an authenticated tenant"]
            )
        scribe = runtime.scribe.for_tenant(request.authenticated_tenant)
        features: Mapping[str, object] = request.features
        text = self._require_text(features)
        labels = self._string_list_feature(
            features,
            "entity_labels",
            ["PERSON", "ORGANIZATION", "LOCATION", "EVENT"],
        )
        if not labels:
            raise SchemaValidationError(
                _MODEL_NAME,
                ["'entity_labels' must contain at least one label."],
            )
        open_types = self._string_list_feature(
            features,
            "open_entity_types",
            ["INTENT", "CONCEPT"],
        )
        relation_defs, constraints = parse_relation_config(
            features.get("relation_defs"),
            labels,
            open_types,
        )

        schema = GraphSchema(
            entity_model=ExtractionEntity,
            relation_model=ExtractionRelation,
            graph_model=ExtractionGraph,
            relation_defs=relation_defs,
            constraints=constraints,
            implicit_entity_types=open_types,
        )

        try:
            extractor = _RequestGliner(runtime, labels)
            coreference = OutlinesReferenceResolver(model=scribe)
            normalizer = OutlinesSemanticNormalizer(model=scribe)
            relation_candidates = DefaultRelationCandidateGenerator(
                schema=schema
            )
            reasoner = OutlinesReasoner(model=scribe, max_new_tokens=256)

            def entities(graph: BaseModel) -> list[ExtractionEntity]:
                return _extraction_graph(graph).entities

            def relations(graph: BaseModel) -> list[ExtractionRelation]:
                return _extraction_graph(graph).relations

            validator = ConstraintValidator(
                constraints=constraints,
                get_entities=entities,
                get_relations=relations,
            )

            engine = EruEngine[BaseModel](
                schema=schema,
                extractor=extractor,
                coreference=coreference,
                normalizer=normalizer,
                entity_merger=DefaultEntityMerger(),
                relation_candidates=relation_candidates,
                reasoner=reasoner,
                validator=validator,
            )
            result_graph = _extraction_graph(engine.process(text))
        except Exception:
            raise RuntimeError("Eru extraction failed") from None

        return PredictionResult(
            model_name=_MODEL_NAME,
            model_version=_MODEL_VERSION,
            prediction={
                "entities": [e.model_dump() for e in result_graph.entities],
                "relations": [r.model_dump() for r in result_graph.relations],
            },
            confidence=1.0,
        )

    def input_schema(self) -> ModelSchema:
        """Returns the JSON input schema for extraction requests."""
        return {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "entity_labels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                },
                "open_entity_types": {
                    "type": "array",
                    "items": {"type": "string"},
                },
                "relation_defs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["name", "description"],
                        "properties": {
                            "name": {"type": "string"},
                            "description": {"type": "string"},
                            "allowed_sources": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "allowed_targets": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                            "examples": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                    },
                },
            },
        }

    def output_schema(self) -> ModelSchema:
        """Returns the JSON output schema for extraction responses."""
        return {
            "type": "object",
            "properties": {
                "entities": {"type": "array"},
                "relations": {"type": "array"},
            },
        }

    def _require_text(self, features: Mapping[str, object]) -> str:
        """Validates and returns the mandatory text feature."""
        text = features.get("text")
        if not isinstance(text, str) or not text.strip():
            raise SchemaValidationError(
                _MODEL_NAME, ["Missing 'text' feature."]
            )
        return text

    def _string_list_feature(
        self,
        features: Mapping[str, object],
        key: str,
        default: list[str],
    ) -> list[str]:
        """Reads a string-list feature with defensive validation."""
        try:
            return ENTITY_TYPES.validate_python(
                features.get(key, default), strict=True
            )
        except ValidationError:
            raise SchemaValidationError(
                _MODEL_NAME, [f"Invalid '{key}' feature."]
            ) from None

    def _resolve_gliner2_path(self, root: Path) -> Path:
        """Resolves the GLiNER2 artifact directory from a Galadril artifact root."""
        if root.is_file():
            root = root.parent

        gliner2_dir = root / "gliner2"
        if gliner2_dir.is_dir():
            return gliner2_dir

        gliner_dir = root / "gliner"
        if gliner_dir.is_dir():
            return gliner_dir

        raise ModelLoadError(
            _MODEL_NAME,
            f"Expected a GLiNER2 artifact directory under '{root}'.",
        )
