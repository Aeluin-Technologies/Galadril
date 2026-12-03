"""Tests for graph topology verification and edge validation constraints."""

from __future__ import annotations

import pytest
from eru.common.exceptions import LogicValidationError
from eru.logic.constraints import has_cycle
from eru.logic.simple import ConstraintValidator
from eru.schema import RelationConstraint
from pydantic import BaseModel


class SimpleEntity(BaseModel):
    id: str
    type: str


class SimpleRelation(BaseModel):
    source_id: str
    target_id: str
    relation_type: str


class SimpleGraph(BaseModel):
    entities: list[SimpleEntity]
    relations: list[SimpleRelation]


def test_has_cycle_detects_loops() -> None:
    """Validates directed acyclic path loops validation."""
    assert has_cycle([("A", "B"), ("B", "C"), ("C", "A")]) is True
    assert has_cycle([("A", "B"), ("B", "C")]) is False


def test_cycle_detection_handles_long_paths_without_recursion() -> None:
    edges = [(str(index), str(index + 1)) for index in range(5000)]
    assert has_cycle(edges) is False
    assert has_cycle([*edges, ("5000", "0")]) is True


def test_constraint_validator_filters_illegal_types_and_duplicates() -> None:
    """Ensures graph components violating schema limits are discarded safely."""
    constraints = [
        RelationConstraint(
            relation="leads",
            allowed_source={"PERSON"},
            allowed_target={"ORG"},
            unique=True,
            acyclic=True,
        )
    ]
    validator = ConstraintValidator[SimpleGraph, SimpleRelation](
        constraints=constraints,
        get_entities=lambda g: g.entities,
        get_relations=lambda g: g.relations,
    )

    graph = SimpleGraph(
        entities=[
            SimpleEntity(id="e1", type="PERSON"),
            SimpleEntity(id="e2", type="INVALID_TYPE"),
            SimpleEntity(id="e3", type="ORG"),
        ],
        relations=[
            SimpleRelation(
                source_id="e1", target_id="e2", relation_type="leads"
            ),
            SimpleRelation(
                source_id="e1", target_id="e3", relation_type="leads"
            ),
            SimpleRelation(
                source_id="e1", target_id="e3", relation_type="leads"
            ),
        ],
    )

    clean_graph = validator.validate(graph)
    assert len(clean_graph.relations) == 1
    assert clean_graph.relations[0].target_id == "e3"


def test_constraint_validator_crashes_raise_logic_validation_error() -> None:
    """Ensures field errors map safely to runtime LogicValidationError exceptions."""

    def unavailable_entities(_graph: SimpleGraph) -> list[SimpleEntity]:
        raise ValueError("Entities unavailable.")

    validator = ConstraintValidator[SimpleGraph, SimpleRelation](
        [], unavailable_entities, lambda graph: graph.relations
    )

    with pytest.raises(LogicValidationError):
        validator.validate(SimpleGraph(entities=[], relations=[]))


def test_unconstrained_relations_still_require_existing_endpoints() -> None:
    validator = ConstraintValidator[SimpleGraph, SimpleRelation](
        [],
        get_entities=lambda g: g.entities,
        get_relations=lambda g: g.relations,
    )
    valid = SimpleRelation(
        source_id="e1", target_id="e2", relation_type="related_to"
    )
    graph = SimpleGraph(
        entities=[
            SimpleEntity(id="e1", type="PERSON"),
            SimpleEntity(id="e2", type="ORG"),
        ],
        relations=[
            valid,
            SimpleRelation(
                source_id="missing", target_id="e2", relation_type="related_to"
            ),
            SimpleRelation(
                source_id="e1", target_id="missing", relation_type="related_to"
            ),
        ],
    )

    assert validator.validate(graph).relations == [valid]


def test_cycle_rejection_keeps_other_relation_groups() -> None:
    validator = ConstraintValidator[SimpleGraph, SimpleRelation](
        [
            RelationConstraint(
                relation="precedes",
                allowed_source={"EVENT"},
                allowed_target={"EVENT"},
                acyclic=True,
            )
        ],
        get_entities=lambda graph: graph.entities,
        get_relations=lambda graph: graph.relations,
    )
    independent = SimpleRelation(
        source_id="first", target_id="second", relation_type="related_to"
    )
    graph = SimpleGraph(
        entities=[
            SimpleEntity(id="first", type="EVENT"),
            SimpleEntity(id="second", type="EVENT"),
        ],
        relations=[
            SimpleRelation(
                source_id="first", target_id="second", relation_type="precedes"
            ),
            independent,
            SimpleRelation(
                source_id="second", target_id="first", relation_type="precedes"
            ),
        ],
    )

    assert validator.validate(graph).relations == [independent]


if __name__ == "__main__":
    raise SystemExit(pytest.main(["--import-mode=importlib", __file__]))
