"""Integration tests evaluating the full orchestrated engine pipeline execution lifecycle."""

from __future__ import annotations

import pytest
from eru.common.exceptions import (
    ExtractionError,
    LogicValidationError,
    ReasoningError,
)
from eru.common.types import (
    CanonicalEntity,
    EntityMention,
    ExtractedCandidate,
    ImplicitEntity,
    ImplicitEntityResult,
    ReferenceResolution,
    RelationCandidate,
    SemanticNormalization,
)
from eru.engine import EruEngine
from eru.schema import GraphSchema, RelationConstraint
from pydantic import BaseModel


class FinalEntity(BaseModel):
    id: str
    text: str
    type: str


class FinalRelation(BaseModel):
    source_id: str
    target_id: str
    relation_type: str


class FinalGraph(BaseModel):
    entities: list[FinalEntity]
    relations: list[FinalRelation]


class MockExtractor:
    def extract(self, text: str) -> list[ExtractedCandidate]:
        return [
            ExtractedCandidate(
                text="General",
                labels=["OFFICER"],
                mentions=[
                    EntityMention(
                        text="General", start_char=0, end_char=7, score=0.95
                    )
                ],
                confidence=0.95,
            ),
            ExtractedCandidate(
                text="Division",
                labels=["UNIT"],
                mentions=[
                    EntityMention(
                        text="Division", start_char=15, end_char=23, score=0.91
                    )
                ],
                confidence=0.91,
            ),
        ]


class MockRelationProposer:
    def propose(
        self, entities: list[CanonicalEntity]
    ) -> list[RelationCandidate]:
        return [RelationCandidate(source_id="ent_0", target_id="ent_1")]


class MockReasoner:
    def reason(
        self,
        text: str,
        entities: list[CanonicalEntity],
        candidates: list[RelationCandidate],
        schema: GraphSchema,
    ) -> FinalGraph:
        return FinalGraph(
            entities=[
                FinalEntity(id="ent_0", text="General", type="OFFICER"),
                FinalEntity(id="ent_1", text="Division", type="UNIT"),
            ],
            relations=[
                FinalRelation(
                    source_id="ent_0",
                    target_id="ent_1",
                    relation_type="commands",
                )
            ],
        )


class MockMerger:
    def merge(
        self,
        candidates: list[ExtractedCandidate],
        references: ReferenceResolution | None,
        normalization: SemanticNormalization | None,
    ) -> list[CanonicalEntity]:
        return [
            CanonicalEntity(
                canonical_name="General",
                labels=["OFFICER"],
                mentions=[],
                confidence=0.95,
                metadata={},
            ),
            CanonicalEntity(
                canonical_name="Division",
                labels=["UNIT"],
                mentions=[],
                confidence=0.91,
                metadata={},
            ),
        ]


@pytest.fixture
def engine() -> EruEngine[FinalGraph]:
    return EruEngine[FinalGraph](
        GraphSchema(
            entity_model=FinalEntity,
            relation_model=FinalRelation,
            graph_model=FinalGraph,
        ),
        extractor=MockExtractor(),
        reasoner=MockReasoner(),
        relation_candidates=MockRelationProposer(),
        entity_merger=MockMerger(),
    )


def test_eru_engine_full_pipeline_success() -> None:
    """Executes a text sample through all pipeline lifecycle processing stages."""
    schema = GraphSchema(
        entity_model=FinalEntity,
        relation_model=FinalRelation,
        graph_model=FinalGraph,
        constraints=[
            RelationConstraint(
                relation="commands",
                allowed_source={"OFFICER"},
                allowed_target={"UNIT"},
            )
        ],
    )

    engine = EruEngine[FinalGraph](
        schema=schema,
        extractor=MockExtractor(),
        reasoner=MockReasoner(),
        relation_candidates=MockRelationProposer(),
        entity_merger=MockMerger(),
    )

    graph = engine.process("General commands Division.")

    assert len(graph.entities) == 2
    assert len(graph.relations) == 1
    assert graph.relations[0].relation_type == "commands"


def test_eru_engine_rejects_empty_input() -> None:
    """Verifies that empty string vectors immediately reject execution processing."""
    schema = GraphSchema(
        entity_model=FinalEntity,
        relation_model=FinalRelation,
        graph_model=FinalGraph,
    )
    engine = EruEngine[FinalGraph](
        schema,
        extractor=MockExtractor(),
        reasoner=MockReasoner(),
        relation_candidates=MockRelationProposer(),
        entity_merger=MockMerger(),
    )

    with pytest.raises(ValueError, match="Empty input."):
        engine.process("   ")


def test_inferred_entities_reach_relation_proposal_with_canonical_labels(
    engine: EruEngine[FinalGraph],
) -> None:
    class Generator:
        def generate(
            self, text: str, entities: list[CanonicalEntity]
        ) -> ImplicitEntityResult:
            assert len(entities) == 2
            return ImplicitEntityResult(
                entities=[
                    ImplicitEntity(
                        canonical_name="Command",
                        canonical_label="ORG",
                        evidence="commands",
                    )
                ]
            )

    class Proposer(MockRelationProposer):
        def propose(
            self, entities: list[CanonicalEntity]
        ) -> list[RelationCandidate]:
            inferred = entities[-1]
            assert isinstance(inferred, CanonicalEntity)
            assert inferred.canonical_name == "Command"
            assert inferred.labels == ["ORG"]
            assert inferred.metadata["implicit_evidence"] == "commands"
            return super().propose(entities)

    engine.relation_candidates = Proposer()
    engine.implicit_entities = Generator()

    [relation] = engine.process("General commands Division.").relations
    assert relation.relation_type == "commands"


def test_extraction_failure_stops_the_pipeline(
    engine: EruEngine[FinalGraph],
) -> None:
    class FailingExtractor:
        def extract(self, text: str) -> list[ExtractedCandidate]:
            raise RuntimeError("Extractor unavailable.")

    engine.extractor = FailingExtractor()

    with pytest.raises(ExtractionError, match="Entity extraction failed"):
        engine.process("General commands Division.")


def test_reasoning_failure_surfaces_as_a_domain_error(
    engine: EruEngine[FinalGraph],
) -> None:
    class FailingReasoner(MockReasoner):
        def reason(
            self,
            text: str,
            entities: list[CanonicalEntity],
            candidates: list[RelationCandidate],
            schema: GraphSchema,
        ) -> FinalGraph:
            assert len(entities) == 2
            assert candidates == [
                RelationCandidate(source_id="ent_0", target_id="ent_1")
            ]
            raise RuntimeError("Reasoner unavailable.")

    engine.reasoner = FailingReasoner()

    with pytest.raises(ReasoningError, match="Graph reasoning failed"):
        engine.process("General commands Division.")


def test_pipeline_returns_the_validator_output(
    engine: EruEngine[FinalGraph],
) -> None:
    class Filter:
        def validate(self, graph: FinalGraph) -> FinalGraph:
            [relation] = graph.relations
            assert relation.relation_type == "commands"
            return FinalGraph(entities=graph.entities, relations=[])

    engine.validator = Filter()

    graph = engine.process("General commands Division.")

    assert len(graph.entities) == 2
    assert graph.relations == []


def test_validator_failure_surfaces_as_a_domain_error(
    engine: EruEngine[FinalGraph],
) -> None:
    class FailingValidator:
        def validate(self, graph: FinalGraph) -> FinalGraph:
            raise ValueError("Invalid graph.")

    engine.validator = FailingValidator()

    with pytest.raises(LogicValidationError, match="Graph validation failed"):
        engine.process("General commands Division.")


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main(["--import-mode=importlib", __file__]))
