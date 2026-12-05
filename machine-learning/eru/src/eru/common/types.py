"""Core types and protocols used throughout Eru."""

from __future__ import annotations

import unicodedata
from collections.abc import Set
from typing import Protocol

from pydantic import BaseModel, Field, JsonValue


class EntityMention(BaseModel):
    """Represents a single structural occurrence of an entity in raw text."""

    text: str
    start_char: int
    end_char: int
    score: float

    def matches_source(self, source_text: str) -> bool:
        """Check that the half-open character span copies nonblank source text."""
        return (
            0 <= self.start_char < self.end_char <= len(source_text)
            and self.end_char - self.start_char == len(self.text)
            and not self.text.isspace()
            and source_text.startswith(
                self.text, self.start_char, self.end_char
            )
        )


def _continues_word(character: str) -> bool:
    return (
        character.isalnum()
        or character == "_"
        or unicodedata.category(character).startswith("M")
    )


def _contains_delimited_mention(source_text: str, mention: str) -> bool:
    """Find an exact additional mention without matching inside a word."""
    if not mention or mention.isspace():
        return False

    left_delimiter_required = _continues_word(mention[0])
    right_delimiter_required = _continues_word(mention[-1])
    start = source_text.find(mention)
    while start >= 0:
        end = start + len(mention)
        has_left_delimiter = (
            not left_delimiter_required
            or start == 0
            or not _continues_word(source_text[start - 1])
        )
        has_right_delimiter = (
            not right_delimiter_required
            or end == len(source_text)
            or not _continues_word(source_text[end])
        )
        if has_left_delimiter and has_right_delimiter:
            return True
        start = source_text.find(mention, start + 1)

    return False


class ExtractedCandidate(BaseModel):
    """An initial raw entity candidate captured during extraction."""

    text: str
    labels: list[str]
    mentions: list[EntityMention] = Field(default_factory=list)
    confidence: float = 0.0
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class ReferenceCluster(BaseModel):
    """A grouping of text expressions that refer back to the same entity."""

    canonical_mention: str
    mentions: list[str]


class ReferenceResolution(BaseModel):
    """Wrapper containing identified reference clusters."""

    clusters: list[ReferenceCluster]

    def grounded_mentions(
        self, source_text: str, extracted_mentions: Set[str]
    ) -> set[str] | None:
        """Corroborate proposed mention strings against the source.

        Args:
            source_text: The document supplied to extraction and resolution.
            extracted_mentions: Text copied from verified extraction spans.

        Returns:
            The extracted texts and any additional copied cluster members, or
            ``None`` if a representative lacks an extraction span or a member
            has no delimited occurrence in the source. Lexical corroboration
            does not disambiguate repeated names or establish shared identity.
        """
        grounded = set(extracted_mentions)
        for cluster in self.clusters:
            if cluster.canonical_mention not in extracted_mentions:
                return None

            for mention in cluster.mentions:
                if mention in grounded:
                    continue
                if not _contains_delimited_mention(source_text, mention):
                    return None
                grounded.add(mention)

        return grounded


class SemanticEntity(BaseModel):
    """Normalized structural representation of an entity mapping."""

    canonical_name: str
    canonical_label: str
    aliases: list[str]


class SemanticNormalization(BaseModel):
    """Wrapper containing semantically normalized entities."""

    entities: list[SemanticEntity]


class CanonicalEntity(BaseModel):
    """The unified, deduplicated entity definition used inside the pipeline."""

    canonical_name: str
    labels: list[str]
    aliases: list[str] = Field(default_factory=list)
    mentions: list[EntityMention] = Field(default_factory=list)
    confidence: float = 0.0
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class ImplicitEntity(BaseModel):
    """An unstated entity derived or logically inferred from context context."""

    canonical_name: str
    canonical_label: str
    evidence: str


class ImplicitEntityResult(BaseModel):
    """Wrapper containing inferred implicit entities."""

    entities: list[ImplicitEntity]


class RelationCandidate(BaseModel):
    """A structural proposal of a directional connection between two entities."""

    source_id: str
    target_id: str


class RelationDef(BaseModel):
    """The schema structure definition for a graph relation type."""

    name: str
    description: str
    examples: list[str] = Field(default_factory=list)


class CandidateExtractor(Protocol):
    """Protocol for extracting raw entity candidates from text."""

    def extract(self, text: str) -> list[ExtractedCandidate]:
        """Extracts initial candidate entities from raw string inputs."""
        ...


class CoreferenceResolver(Protocol):
    """Protocol for resolving entity mentions and text aliases."""

    def resolve(
        self,
        text: str,
        candidates: list[ExtractedCandidate],
    ) -> ReferenceResolution:
        """Clusters related raw textual mentions to a root representation."""
        ...


class SemanticNormalizer(Protocol):
    """Protocol for standardizing entity naming conventions and typings."""

    def normalize(
        self,
        text: str,
        candidates: list[ExtractedCandidate],
        references: ReferenceResolution,
    ) -> SemanticNormalization:
        """Aligns extracted mentions to clean, canonical naming structures."""
        ...


class ImplicitEntityGenerator(Protocol):
    """Protocol for identifying unstated context clues as actual entities."""

    def generate(
        self,
        text: str,
        entities: list[CanonicalEntity],
    ) -> ImplicitEntityResult:
        """Infers hidden entities based on the text context and visible graph."""
        ...


class RelationCandidateGenerator(Protocol):
    """Protocol for building directional relation candidate pairs."""

    def propose(
        self, entities: list[CanonicalEntity]
    ) -> list[RelationCandidate]:
        """Generates possible connection pairs between existing entities."""
        ...


class LogicValidator[TGraph: BaseModel](Protocol):
    """Protocol for verifying final graph output against business rules."""

    def validate(self, graph: TGraph) -> TGraph:
        """Validates graph structure constraints, returning the verified graph."""
        ...


class EntityMerger(Protocol):
    def merge(
        self,
        candidates: list[ExtractedCandidate],
        references: ReferenceResolution | None,
        normalization: SemanticNormalization | None,
    ) -> list[CanonicalEntity]: ...
