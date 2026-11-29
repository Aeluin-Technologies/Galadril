"""Eru ESKG extraction model for unstructured text."""

from __future__ import annotations

import gc
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated

from eru.common.types import RelationDef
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
    """Agnostic relation extraction using the Eru 3-layer architecture."""

    def __init__(self) -> None:
        self._llm: ScribeJsonModel | None = None
        self._gliner2_path: Path | None = None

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
        """Keep specialized entity detection local and delegate generation to Scribe."""
        root = Path(artifact_path)
        try:
            self._gliner2_path = self._resolve_gliner2_path(root)
            if self._llm is not None:
                self._llm.close()
            self._llm = ScribeJsonModel(
                os.environ.get("ERU_SCRIBE_ENDPOINT", "http://127.0.0.1:8092")
            )

            logger.info(
                "model_loaded",
                generation_backend="scribe",
                gliner2_artifact=str(self._gliner2_path),
                model_name=_MODEL_NAME,
            )
        except Exception as exc:
            raise ModelLoadError(_MODEL_NAME, str(exc)) from exc

    def cleanup(self) -> None:
        """Release loaded model references and run deterministic cleanup."""
        if self._llm is not None:
            self._llm.close()
            self._llm = None
        self._gliner2_path = None
        gc.collect()
        logger.info("model_cleaned_up", model_name=_MODEL_NAME)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Run the Eru extraction pipeline using loaded external artifacts."""
        llm, artifact_path = self._loaded_artifacts()

        features: Mapping[str, object] = request.features
        text = self._require_text(features)
        labels = self._string_list_feature(
            features,
            "entity_labels",
            ["PERSON", "ORGANIZATION", "LOCATION", "EVENT"],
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
            extractor = GlinerExtractor(
                model_path=str(artifact_path), labels=labels
            )

            coreference = OutlinesReferenceResolver(model=llm)
            normalizer = OutlinesSemanticNormalizer(model=llm)
            relation_candidates = DefaultRelationCandidateGenerator(
                schema=schema
            )
            reasoner = OutlinesReasoner(model=llm, max_new_tokens=256)

            def entities(graph: BaseModel) -> list[ExtractionEntity]:
                return _extraction_graph(graph).entities

            def relations(graph: BaseModel) -> list[ExtractionRelation]:
                return _extraction_graph(graph).relations

            validator = ConstraintValidator(
                constraints=constraints,
                get_entities=entities,
                get_relations=relations,
                entity_id="id",
                entity_type="type",
                relation_type="relation_type",
                source="source_id",
                target="target_id",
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
        except Exception as exc:
            raise RuntimeError(f"Eru extraction failed: {exc}") from exc

        return PredictionResult(
            model_name=_MODEL_NAME,
            model_version=_MODEL_VERSION,
            prediction={
                "entities": [e.model_dump() for e in result_graph.entities],
                "relations": [r.model_dump() for r in result_graph.relations],
            },
            confidence=1.0,
        )

    def input_schema(self) -> dict[str, object]:
        """Returns the JSON input schema for extraction requests."""
        return {
            "type": "object",
            "required": ["text"],
            "properties": {
                "text": {"type": "string"},
                "entity_labels": {"type": "array", "items": {"type": "string"}},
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

    def output_schema(self) -> dict[str, object]:
        """Returns the JSON output schema for extraction responses."""
        return {
            "type": "object",
            "properties": {
                "entities": {"type": "array"},
                "relations": {"type": "array"},
            },
        }

    def _loaded_artifacts(self) -> tuple[ScribeJsonModel, Path]:
        """Return the paired backend and artifact required for extraction."""
        if self._llm is None or self._gliner2_path is None:
            raise ModelLoadError(_MODEL_NAME, "Eru models are not loaded.")
        return (self._llm, self._gliner2_path)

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
