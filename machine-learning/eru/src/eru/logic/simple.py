"""Enforce graph endpoint, cardinality, and topology constraints."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import Protocol

from pydantic import BaseModel
from structlog.stdlib import get_logger

from eru.common.exceptions import LogicValidationError
from eru.logic.constraints import ConstraintIndex, has_cycle
from eru.schema import RelationConstraint

logger = get_logger(__name__)


class GraphEntity(Protocol):
    """Expose an endpoint identity and category to the graph validator."""

    @property
    def id(self) -> str: ...

    @property
    def type(self) -> str: ...


class GraphRelation(Protocol):
    """Expose directed endpoints and their constraint key."""

    @property
    def source_id(self) -> str: ...

    @property
    def target_id(self) -> str: ...

    @property
    def relation_type(self) -> str: ...


class ConstraintValidator[TGraph: BaseModel, TRelation: GraphRelation]:
    """Filter invalid edges while preserving each graph's concrete schema."""

    def __init__(
        self,
        constraints: list[RelationConstraint],
        get_entities: Callable[[TGraph], Sequence[GraphEntity]],
        get_relations: Callable[[TGraph], Sequence[TRelation]],
    ) -> None:
        self._index = ConstraintIndex(constraints)
        self._get_entities = get_entities
        self._get_relations = get_relations

    def validate(self, graph: TGraph) -> TGraph:
        """Return a validated graph with the original entities and valid edges.

        Relation groups retain the order of their first accepted edge. Within
        each unique group, the first valid edge from each source wins. A cycle
        discards the whole group because its edges have no priority.

        Raises:
            LogicValidationError: If the graph cannot be read or reconstructed.
        """
        try:
            entities = self._get_entities(graph)
            relations = self._get_relations(graph)
            entity_types = {entity.id: entity.type for entity in entities}

            groups = self._group_valid_relations(relations, entity_types)
            accepted = self._drop_cyclic_groups(groups)
            fields: dict[str, object] = graph.model_dump(exclude={"relations"})
            fields["relations"] = accepted
            validated = type(graph).model_validate(fields)
        except Exception as exc:
            logger.warning(
                "graph_validation_pipeline_failed",
                error_type=type(exc).__name__,
            )
            raise LogicValidationError(
                "Cannot validate graph relations."
            ) from exc

        logger.info(
            "graph_structural_validation_completed",
            incoming_entities_count=len(entities),
            incoming_relations_count=len(relations),
            final_valid_relations_count=len(accepted),
        )
        return validated

    def _group_valid_relations(
        self,
        relations: Sequence[TRelation],
        entity_types: dict[str, str],
    ) -> dict[str, list[TRelation]]:
        groups: dict[str, list[TRelation]] = defaultdict(list)
        unique_sources: set[tuple[str, str]] = set()

        for relation in relations:
            name = relation.relation_type
            constraint = self._index.get(name)
            source_type = entity_types.get(relation.source_id)
            target_type = entity_types.get(relation.target_id)

            if not _valid_endpoints(source_type, target_type, constraint):
                logger.debug(
                    "edge_rejected_invalid_endpoints", relation_type=name
                )
                continue

            if constraint is not None and constraint.unique:
                key = (name, relation.source_id)
                if key in unique_sources:
                    logger.debug(
                        "edge_rejected_uniqueness_violation", relation_type=name
                    )
                    continue
                unique_sources.add(key)

            groups[name].append(relation)

        return groups

    def _drop_cyclic_groups(
        self, groups: dict[str, list[TRelation]]
    ) -> list[TRelation]:
        accepted: list[TRelation] = []

        for name, relations in groups.items():
            constraint = self._index.get(name)
            if (
                constraint is not None
                and constraint.acyclic
                and has_cycle(
                    [
                        (relation.source_id, relation.target_id)
                        for relation in relations
                    ]
                )
            ):
                logger.warning(
                    "relation_topology_contains_cycle_dropping_group",
                    relation_type=name,
                    dropped_edges_count=len(relations),
                )
                continue

            accepted.extend(relations)

        return accepted


def _valid_endpoints(
    source: str | None,
    target: str | None,
    constraint: RelationConstraint | None,
) -> bool:
    if source is None or target is None:
        return False
    if constraint is None:
        return True
    return (
        source in constraint.allowed_source
        and target in constraint.allowed_target
    )
