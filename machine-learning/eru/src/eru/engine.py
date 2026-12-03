"""Main orchestration pipeline for graph-based knowledge extraction and processing."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel
from structlog.stdlib import BoundLogger, get_logger

from eru.common.exceptions import (
    ExtractionError,
    LogicValidationError,
    ReasoningError,
)
from eru.common.types import (
    CandidateExtractor,
    CanonicalEntity,
    CoreferenceResolver,
    EntityMerger,
    ExtractedCandidate,
    ImplicitEntityGenerator,
    LogicValidator,
    RelationCandidate,
    RelationCandidateGenerator,
    SemanticNormalizer,
)
from eru.schema import GraphSchema

logger = get_logger(__name__)


class SemanticReasoner[TGraph: BaseModel](Protocol):
    """Build a graph from canonical entities and proposed directed edges."""

    def reason(
        self,
        text: str,
        entities: list[CanonicalEntity],
        candidates: list[RelationCandidate],
        schema: GraphSchema,
    ) -> TGraph:
        """Return a graph conforming to the pipeline schema."""
        ...


class EruEngine[TGraph: BaseModel]:
    """Orchestrates the pipeline for transforming text into a structured knowledge graph.

    Attributes:
        schema: The GraphSchema defining rules, models, and constraints.
        extractor: Component responsible for extracting raw entity candidates.
        reasoner: Core component that infers structured relationships.
        relation_candidates: Component that proposes relationship pairs.
        entity_merger: Component that unifies matching or overlapping entities.
        validator: Optional component to validate logical graph consistency.
        coreference: Optional component to resolve pronouns and text aliases.
        normalizer: Optional component to standardize entity semantics.
        implicit_entities: Optional component to infer unstated entity definitions.
    """

    def __init__(
        self,
        schema: GraphSchema,
        extractor: CandidateExtractor,
        reasoner: SemanticReasoner[TGraph],
        relation_candidates: RelationCandidateGenerator,
        entity_merger: EntityMerger,
        validator: LogicValidator[TGraph] | None = None,
        coreference: CoreferenceResolver | None = None,
        normalizer: SemanticNormalizer | None = None,
        implicit_entities: ImplicitEntityGenerator | None = None,
    ) -> None:
        """Initializes the EruEngine with the required pipeline execution steps."""
        self.schema = schema
        self.extractor = extractor
        self.reasoner = reasoner
        self.relation_candidates = relation_candidates
        self.entity_merger = entity_merger
        self.validator = validator
        self.coreference = coreference
        self.normalizer = normalizer
        self.implicit_entities = implicit_entities

        logger.info(
            "eru_engine_pipeline_initialized",
            schema_type=schema.__class__.__name__,
            has_validator=validator is not None,
            has_coreference=coreference is not None,
            has_normalizer=normalizer is not None,
            has_implicit_entities=implicit_entities is not None,
        )

    def process(self, text: str) -> TGraph:
        """Processes raw text through the graph extraction and validation pipeline.

        Args:
            text: The raw input string to build the knowledge graph from.

        Returns:
            The fully realized, validated knowledge graph instance (TGraph).

        Raises:
            ValueError: If the input text is empty or purely whitespace.
            ExtractionError: If the entity extraction phase fails.
            ReasoningError: If the semantic reasoning graph construction fails.
            LogicValidationError: If the final graph fails schema business rules.
        """
        text_length = len(text) if text else 0
        if not text or not text.strip():
            logger.error(
                "eru_engine_process_failed_empty_input", text_length=text_length
            )
            raise ValueError("Empty input.")

        log = logger.bind(text_length=text_length)
        log.info("eru_engine_pipeline_execution_started")

        extracted = self._extract_candidates(text, log)
        entities = self._canonicalize(text, extracted, log)
        graph = self._reason(text, entities, log)
        validated = self._validate_graph(graph, log)

        log.info("eru_engine_pipeline_execution_completed_successfully")
        return validated

    def _extract_candidates(
        self, text: str, log: BoundLogger
    ) -> list[ExtractedCandidate]:
        log.info("pipeline_stage_1_entity_extraction_started")
        try:
            extracted = self.extractor.extract(text)
        except Exception as exc:
            log.warning(
                "pipeline_stage_1_entity_extraction_failed",
                error_type=type(exc).__name__,
            )
            raise ExtractionError("Entity extraction failed") from exc

        log.info(
            "pipeline_stage_1_entity_extraction_completed",
            extracted_candidates_count=len(extracted),
        )
        return extracted

    def _canonicalize(
        self, text: str, extracted: list[ExtractedCandidate], log: BoundLogger
    ) -> list[CanonicalEntity]:
        """Merge explicit and inferred entities into the relation-stage contract."""
        references = None
        if self.coreference is not None:
            log.info("pipeline_stage_2_coreference_resolution_started")
            references = self.coreference.resolve(text, extracted)
            log.info("pipeline_stage_2_coreference_resolution_completed")
        else:
            log.debug("pipeline_stage_2_coreference_resolution_skipped")

        normalization = None
        if self.normalizer is not None and references is not None:
            log.info("pipeline_stage_3_semantic_normalization_started")
            normalization = self.normalizer.normalize(
                text, extracted, references
            )
            log.info("pipeline_stage_3_semantic_normalization_completed")
        else:
            log.debug(
                "pipeline_stage_3_semantic_normalization_skipped",
                has_normalizer=self.normalizer is not None,
                has_references=references is not None,
            )

        log.info("pipeline_stage_4_entity_merging_started")
        entities = self.entity_merger.merge(
            extracted, references, normalization
        )
        log.info(
            "pipeline_stage_4_entity_merging_completed",
            canonical_entities_count=len(entities),
        )

        if self.implicit_entities is not None:
            log.info("pipeline_stage_5_implicit_entity_generation_started")
            generated = self.implicit_entities.generate(text, entities)
            entities.extend(
                CanonicalEntity(
                    canonical_name=entity.canonical_name,
                    labels=[entity.canonical_label],
                    metadata={"implicit_evidence": entity.evidence},
                )
                for entity in generated.entities
            )
            log.info(
                "pipeline_stage_5_implicit_entity_generation_completed",
                generated_entities_count=len(generated.entities),
                total_combined_entities_count=len(entities),
            )
        else:
            log.debug("pipeline_stage_5_implicit_entity_generation_skipped")

        return entities

    def _reason(
        self, text: str, entities: list[CanonicalEntity], log: BoundLogger
    ) -> TGraph:
        log.info("pipeline_stage_6_relation_proposing_started")
        candidates = self.relation_candidates.propose(entities)
        log.info(
            "pipeline_stage_6_relation_proposing_completed",
            proposed_relation_candidates_count=len(candidates),
        )

        log.info("pipeline_stage_7_semantic_reasoning_started")
        try:
            graph = self.reasoner.reason(
                text, entities, candidates, self.schema
            )
        except Exception as exc:
            log.warning(
                "pipeline_stage_7_semantic_reasoning_failed",
                error_type=type(exc).__name__,
            )
            raise ReasoningError("Graph reasoning failed") from exc

        log.info("pipeline_stage_7_semantic_reasoning_completed")
        return graph

    def _validate_graph(self, graph: TGraph, log: BoundLogger) -> TGraph:
        if self.validator is None:
            log.debug("pipeline_stage_8_graph_logic_validation_skipped")
            return graph

        log.info("pipeline_stage_8_graph_logic_validation_started")
        try:
            validated = self.validator.validate(graph)
        except Exception as exc:
            log.warning(
                "pipeline_stage_8_graph_logic_validation_failed",
                error_type=type(exc).__name__,
            )
            raise LogicValidationError("Graph validation failed") from exc

        log.info("pipeline_stage_8_graph_logic_validation_completed")
        return validated
