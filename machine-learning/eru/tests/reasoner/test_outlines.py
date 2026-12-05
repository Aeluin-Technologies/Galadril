"""Tests for guided structural reasoner graph evaluation modules."""

from __future__ import annotations

from eru.common.types import CanonicalEntity, RelationCandidate, RelationDef
from eru.reasoner.outlines import OutlinesReasoner
from eru.schema import GraphSchema
from pydantic import BaseModel


class MockEntity(BaseModel):
    id: str
    text: str
    type: str


class MockRelation(BaseModel):
    source_id: str
    target_id: str
    relation_type: str


class MockGraph(BaseModel):
    entities: list[MockEntity]
    relations: list[MockRelation]


def test_reason_constructs_schema_compliant_graph() -> None:
    """Ensures generated extraction arrays match target validation fields."""

    def mock_model(
        prompt: str, schema: type[BaseModel], *, max_new_tokens: int
    ) -> object:
        assert "HQ is in Paris" in prompt
        return {
            "relations": [
                {
                    "source_id": "ent_0",
                    "target_id": "ent_2",
                    "relation_type": "located_at",
                },
                {
                    "source_id": "ent_0",
                    "target_id": "ent_1",
                    "relation_type": "located_at",
                },
                {
                    "source_id": "ent_0",
                    "target_id": "ent_1",
                    "relation_type": "located_at",
                },
            ]
        }

    schema = GraphSchema(
        entity_model=MockEntity,
        relation_model=MockRelation,
        graph_model=MockGraph,
        relation_defs=[
            RelationDef(
                name="located_at",
                description="Entity placement location",
                examples=["HQ is in Paris"],
            ),
            RelationDef(name="supports", description="Support between offices"),
        ],
    )

    reasoner = OutlinesReasoner(model=mock_model)
    entities = [
        CanonicalEntity(
            canonical_name="HQ",
            labels=["ORG"],
            mentions=[],
            confidence=1.0,
            metadata={},
        ),
        CanonicalEntity(
            canonical_name="Paris",
            labels=["LOC"],
            mentions=[],
            confidence=1.0,
            metadata={},
        ),
        CanonicalEntity(canonical_name="Lyon", labels=["LOC"]),
    ]
    candidates = [RelationCandidate(source_id="ent_0", target_id="ent_1")]

    graph = reasoner.reason("text", entities, candidates, schema)
    assert isinstance(graph, MockGraph)
    assert len(graph.entities) == 3
    assert graph.relations == [
        MockRelation(
            source_id="ent_0", target_id="ent_1", relation_type="located_at"
        )
    ]


def test_reason_keeps_the_dynamic_relationship_model() -> None:
    class QualifiedRelation(MockRelation):
        evidence: str

    class QualifiedGraph(BaseModel):
        entities: list[MockEntity]
        relations: list[QualifiedRelation]

    def backend(
        _prompt: str, response_schema: type[BaseModel], *, max_new_tokens: int
    ) -> object:
        assert "evidence" in str(response_schema.model_json_schema())
        return response_schema.model_validate(
            {
                "relations": [
                    {
                        "source_id": "ent_0",
                        "target_id": "ent_1",
                        "relation_type": "located_at",
                        "evidence": "HQ is in Paris",
                    }
                ]
            }
        )

    config = GraphSchema(
        entity_model=MockEntity,
        relation_model=QualifiedRelation,
        graph_model=QualifiedGraph,
    )
    entities = [
        CanonicalEntity(canonical_name="HQ", labels=["ORG"]),
        CanonicalEntity(canonical_name="Paris", labels=["LOC"]),
    ]
    result = OutlinesReasoner(backend).reason(
        "HQ is in Paris",
        entities,
        [RelationCandidate(source_id="ent_0", target_id="ent_1")],
        config,
    )

    assert isinstance(result, QualifiedGraph)
    assert len(result.relations) == 1
    assert result.relations[0].evidence == "HQ is in Paris"


def test_reason_drops_invalid_relationship_identity_from_custom_schema() -> (
    None
):
    class IncompatibleRelation(BaseModel):
        source_id: str
        target_id: str
        relation_type: list[str]

    class CustomGraph(BaseModel):
        entities: list[MockEntity]
        relations: list[IncompatibleRelation]

    def backend(*_args: object, **_kwargs: object) -> object:
        return {
            "relations": [
                {
                    "source_id": "ent_0",
                    "target_id": "ent_1",
                    "relation_type": ["located_at"],
                }
            ]
        }

    config = GraphSchema(
        entity_model=MockEntity,
        relation_model=IncompatibleRelation,
        graph_model=CustomGraph,
    )
    entities = [
        CanonicalEntity(canonical_name="HQ", labels=["ORG"]),
        CanonicalEntity(canonical_name="Paris", labels=["LOC"]),
    ]
    result = OutlinesReasoner(backend).reason(
        "HQ is in Paris",
        entities,
        [RelationCandidate(source_id="ent_0", target_id="ent_1")],
        config,
    )

    assert isinstance(result, CustomGraph)
    assert result.relations == []


def test_reason_keeps_later_pairs_after_a_backend_failure() -> None:
    def backend(
        prompt: str, _schema: type[BaseModel], *, max_new_tokens: int
    ) -> object:
        if "SOURCE ENTITY:\n\nID:\nent_0" in prompt:
            raise RuntimeError("Unavailable for one pair")
        return {
            "relations": [
                {
                    "source_id": "ent_1",
                    "target_id": "ent_2",
                    "relation_type": "located_at",
                }
            ]
        }

    config = GraphSchema(
        entity_model=MockEntity,
        relation_model=MockRelation,
        graph_model=MockGraph,
    )
    entities = [
        CanonicalEntity(canonical_name=name, labels=["ORG"])
        for name in ("Office", "HQ", "Paris")
    ]
    candidates = [
        RelationCandidate(source_id="ent_0", target_id="ent_1"),
        RelationCandidate(source_id="ent_1", target_id="ent_2"),
    ]

    result = OutlinesReasoner(backend).reason(
        "HQ is in Paris", entities, candidates, config
    )

    assert isinstance(result, MockGraph)
    assert [
        (relation.source_id, relation.target_id)
        for relation in result.relations
    ] == [("ent_1", "ent_2")]


if __name__ == "__main__":
    import sys

    import pytest

    sys.exit(pytest.main(["--import-mode=importlib", __file__]))
