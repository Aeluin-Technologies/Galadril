"""Consolidate extracted mentions under their normalized entity names."""

from __future__ import annotations

from collections import defaultdict

from pydantic import JsonValue
from structlog.stdlib import get_logger

from eru.common.types import (
    CanonicalEntity,
    EntityMention,
    ExtractedCandidate,
    ReferenceResolution,
    SemanticNormalization,
)

logger = get_logger(__name__)


class DefaultEntityMerger:
    """Group candidates by exact text or a supplied semantic alias."""

    def merge(
        self,
        candidates: list[ExtractedCandidate],
        references: ReferenceResolution | None,
        normalization: SemanticNormalization | None,
    ) -> list[CanonicalEntity]:
        """Merge candidates with the same resolved name.

        Args:
            candidates: Extracted occurrences in the order supplied by the caller.
            references: Coreference clusters reserved by the merger protocol.
            normalization: Optional canonical names, aliases, and labels.

        Returns:
            Canonical entities in the order of their first matching candidate.
            Labels are unique and sorted, and mentions are ordered by their
            start offsets. Confidence is the largest candidate confidence with
            a floor of zero. Later candidates override duplicate metadata keys,
            and the merger supplies the final mention count.
        """
        log = logger.bind(
            incoming_candidates_count=len(candidates),
            has_normalization_rules=normalization is not None,
            has_references=references is not None,
        )
        log.info("entity_merge_process_started")

        alias_map = self._build_alias_map(normalization)
        label_map = self._build_label_map(normalization)

        groups: defaultdict[str, list[ExtractedCandidate]] = defaultdict(list)
        for candidate in candidates:
            canonical = alias_map.get(candidate.text, candidate.text)
            groups[canonical].append(candidate)

        log.debug(
            "candidates_clustered_into_canonical_groups",
            unique_groups_count=len(groups),
        )

        entities: list[CanonicalEntity] = []
        for canonical, group in groups.items():
            labels: set[str] = set()
            mentions: list[EntityMention] = []
            confidence = 0.0
            metadata: dict[str, JsonValue] = {}

            for candidate in group:
                labels.update(candidate.labels)
                mentions.extend(candidate.mentions)
                confidence = max(confidence, candidate.confidence)
                metadata.update(candidate.metadata)

            normalized_label = label_map.get(canonical)
            if normalized_label:
                labels.add(normalized_label)

            mentions.sort(key=lambda mention: mention.start_char)
            metadata["mention_count"] = len(mentions)

            entities.append(
                CanonicalEntity(
                    canonical_name=canonical,
                    labels=sorted(labels),
                    mentions=mentions,
                    confidence=confidence,
                    metadata=metadata,
                )
            )

        log.info(
            "entity_merge_process_completed",
            final_canonical_entities_count=len(entities),
        )
        return entities

    def _build_alias_map(
        self, normalization: SemanticNormalization | None
    ) -> dict[str, str]:
        """Index exact aliases for a single lookup per extracted name."""
        if normalization is None:
            return {}

        aliases: dict[str, str] = {}
        for entity in normalization.entities:
            canonical = entity.canonical_name
            aliases[canonical] = canonical
            for alias in entity.aliases:
                aliases[alias] = canonical

        logger.debug("alias_map_built", total_mapped_variants=len(aliases))
        return aliases

    def _build_label_map(
        self, normalization: SemanticNormalization | None
    ) -> dict[str, str]:
        """Index the additional label attached to each normalized name."""
        if normalization is None:
            return {}

        label_map = {
            entity.canonical_name: entity.canonical_label
            for entity in normalization.entities
        }

        logger.debug(
            "canonical_label_map_built",
            mapped_canonical_labels_count=len(label_map),
        )
        return label_map
