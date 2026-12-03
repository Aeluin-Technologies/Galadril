"""Structured reasoner utilizing Outlines for schema-guided relation extraction."""

from __future__ import annotations

from typing import Annotated

from pydantic import (
    BaseModel,
    GetCoreSchemaHandler,
    GetPydanticSchema,
    ValidationError,
    create_model,
)
from pydantic_core import core_schema
from structlog.stdlib import get_logger

from eru.common.types import CanonicalEntity, RelationCandidate
from eru.llm.outlines_base import OutlinesGenerator, StructuredBackend
from eru.schema import GraphSchema

logger = get_logger(__name__)


class _RelationOutput(BaseModel):
    """Generation envelope specialized with the caller's relation model."""

    relations: list[BaseModel]


class _RelationIdentity(BaseModel):
    """Fields Eru needs to filter and deduplicate a concrete relation."""

    source_id: str
    target_id: str
    relation_type: str


def _relation_output_type(
    relation_model: type[BaseModel],
) -> type[_RelationOutput]:
    """Keep the typed envelope while publishing the caller's concrete schema."""

    def item_list_schema(
        _source: object, handler: GetCoreSchemaHandler
    ) -> core_schema.ListSchema:
        return core_schema.list_schema(handler.generate_schema(relation_model))

    relation_list = Annotated[
        list[BaseModel], GetPydanticSchema(item_list_schema)
    ]
    return create_model(
        "RelationOutput",
        __base__=_RelationOutput,
        relations=(relation_list, ...),
    )


class OutlinesReasoner(OutlinesGenerator):
    """Uses LLM guided generation via Outlines to reason and extract graph relations.

    Attributes:
        model: The structural backend LLM instance.
        max_new_tokens: Maximum number of tokens permitted for each completion.
    """

    def __init__(
        self, model: StructuredBackend, max_new_tokens: int = 256
    ) -> None:
        """Initializes the structured reasoner backend."""
        super().__init__(model=model, max_new_tokens=max_new_tokens)

    def reason(
        self,
        text: str,
        entities: list[CanonicalEntity],
        candidates: list[RelationCandidate],
        schema: GraphSchema,
    ) -> BaseModel:
        """Evaluates relation candidates through guided inference to construct a graph.

        Args:
            text: The source raw text.
            entities: Evaluated structural canonical entities.
            candidates: Permitted relationship directional linkages.
            schema: The target global graph blueprint schema.

        Returns:
            The populated Pydantic GraphModel containing valid entities and relations.
        """
        log = logger.bind(
            incoming_entities_count=len(entities),
            incoming_candidates_count=len(candidates),
            schema_name=schema.__class__.__name__,
        )
        log.info("outlines_relation_reasoning_started")

        entity_index = {f"ent_{i}": entity for i, entity in enumerate(entities)}

        log.debug("building_dynamic_relation_output_schema")
        relation_schema = _relation_output_type(schema.relation_model)

        relations: list[BaseModel] = []
        seen: set[tuple[str, str, str]] = set()
        system = self._build_system_prompt(schema)

        failed_generations_count = 0
        skipped_duplicate_relations = 0
        skipped_out_of_pair_relations = 0
        skipped_invalid_identities = 0

        for i, candidate in enumerate(candidates):
            source = entity_index[candidate.source_id]
            target = entity_index[candidate.target_id]
            user = self._build_user_prompt(text, candidate, source, target)

            iter_log = logger.bind(
                candidate_index=i,
                source_id=candidate.source_id,
                target_id=candidate.target_id,
            )

            try:
                iter_log.debug("generating_relation_for_candidate_pair")
                result = self.generate(
                    self.system_user_prompt(system, user),
                    relation_schema,
                )
            except Exception as exc:
                failed_generations_count += 1
                iter_log.warning(
                    "relation_generation_failed_for_candidate",
                    error_type=type(exc).__name__,
                )
                continue

            iter_log.debug(
                "relation_generation_succeeded",
                relations_extracted_count=len(result.relations),
            )

            for relation in result.relations:
                try:
                    identity = _RelationIdentity.model_validate(
                        relation, from_attributes=True, strict=True
                    )
                except ValidationError:
                    skipped_invalid_identities += 1
                    continue

                if (
                    identity.source_id != candidate.source_id
                    or identity.target_id != candidate.target_id
                ):
                    skipped_out_of_pair_relations += 1
                    continue

                key = (
                    identity.source_id,
                    identity.target_id,
                    identity.relation_type,
                )
                if key in seen:
                    skipped_duplicate_relations += 1
                    iter_log.debug("duplicate_relation_ignored")
                    continue

                seen.add(key)
                relations.append(relation)

        log.info(
            "outlines_relation_reasoning_completed",
            final_extracted_relations_count=len(relations),
            failed_generations_count=failed_generations_count,
            skipped_duplicate_relations=skipped_duplicate_relations,
            skipped_out_of_pair_relations=skipped_out_of_pair_relations,
            skipped_invalid_identities=skipped_invalid_identities,
        )

        return schema.graph_model(
            entities=self._build_entities(entities, schema),
            relations=relations,
        )

    def _build_entities(
        self,
        entities: list[CanonicalEntity],
        schema: GraphSchema,
    ) -> list[BaseModel]:
        """Converts internal canonical entities into the schema's concrete model.

        Args:
            entities: Discovered canonical entities.
            schema: Graph configuration context.

        Returns:
            A list of instantiated schema-compliant entity models.
        """
        model = schema.entity_model
        logger.debug(
            "mapping_canonical_entities_to_graph_model",
            entity_count=len(entities),
            target_entity_model=model.__name__,
        )

        result: list[BaseModel] = []
        for i, entity in enumerate(entities):
            data = {
                "id": f"ent_{i}",
                "text": entity.canonical_name,
                "type": entity.labels[0],
            }
            result.append(model(**data))
        return result

    def _build_system_prompt(self, schema: GraphSchema) -> str:
        """Constructs an expert extraction system instructions prompt string.

        Args:
            schema: Graph definitions and constraint definitions.

        Returns:
            The complete system instructions text block.
        """
        base_prompt = (
            "You are an expert relation extraction system.\n\n"
            "Goal:\n"
            "Determine whether the two entities are connected.\n\n"
            "Rules:\n"
            "- Use only provided IDs.\n"
            "- Never invent entities.\n"
            "- Never invent IDs.\n"
            "- Always return a JSON object with a 'relations' key containing a list of relations.\n"
            '- If no relation exists, return {"relations": []}.\n'
            "- Respect relation direction.\n"
            "- Extract only relations explicitly supported by the text.\n\n"
            "Allowed relations:\n"
        )

        relation_blocks: list[str] = []
        for relation in schema.relation_defs:
            block = f"\nRelation:\n{relation.name}\n\nDescription:\n{relation.description}\n"
            if relation.examples:
                examples_str = "\nExamples:\n" + "".join(
                    f"- {ex}\n" for ex in relation.examples
                )
                block += examples_str
            relation_blocks.append(block)

        constructed_prompt = base_prompt + "".join(relation_blocks)
        logger.debug(
            "system_prompt_built",
            relation_defs_count=len(schema.relation_defs),
            character_count=len(constructed_prompt),
        )
        return constructed_prompt

    def _build_user_prompt(
        self,
        text: str,
        candidate: RelationCandidate,
        source: CanonicalEntity,
        target: CanonicalEntity,
    ) -> str:
        """Builds a contextual evaluation prompt block for an individual link pair.

        Args:
            text: Context document body.
            candidate: Node connection blueprint containing IDs.
            source: Complete structural metadata for the source node.
            target: Complete structural metadata for the target node.

        Returns:
            The formatted multi-entity contextual question string.
        """
        source_labels = "".join(f"- {label}\n" for label in source.labels)
        target_labels = "".join(f"- {label}\n" for label in target.labels)

        return (
            f"TEXT:\n\n{text}\n\n"
            f"SOURCE ENTITY:\n\n"
            f"ID:\n{candidate.source_id}\n"
            f"Canonical:\n{source.canonical_name}\n"
            f"Labels:\n{source_labels}\n"
            f"TARGET ENTITY:\n\n"
            f"ID:\n{candidate.target_id}\n"
            f"Canonical:\n{target.canonical_name}\n"
            f"Labels:\n{target_labels}"
        )
