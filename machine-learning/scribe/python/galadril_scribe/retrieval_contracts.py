"""Private document operations carry evidence, never database or object-store authority."""

from typing import Annotated, Literal, Protocol

from galadril_ontology import GolProjection
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StrictInt,
    model_validator,
)

from galadril_scribe.retrieval import Fact, Passage, validate_graph_occurrences

UnitId = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Vector = Annotated[
    tuple[FiniteFloat, ...], Field(min_length=1, max_length=4096)
]


class Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )


class TextUnit(Contract):
    ordinal: StrictInt = Field(ge=0, le=2047)
    text: str = Field(min_length=1, max_length=16384)
    start: StrictInt = Field(ge=0)
    end: StrictInt = Field(ge=1)
    page: StrictInt | None = Field(default=None, ge=1, le=1000)

    @model_validator(mode="after")
    def source_span(self) -> "TextUnit":
        if self.end - self.start != len(self.text):
            raise ValueError("Unit must preserve its exact source span")
        return self


DocumentMime = Literal[
    "text/plain",
    "text/csv",
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/webp",
]


class DocumentParse(Contract):
    """Ask Scribe to decode one host-authorized immutable document."""

    grant: str = Field(
        min_length=32, max_length=4096, pattern=r"^[A-Za-z0-9._-]+$", repr=False
    )
    mime: DocumentMime
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)


class ParseDocument(Contract):
    mime: DocumentMime
    content: str = Field(min_length=1, max_length=34952536)
    checksum: str = Field(pattern=r"^[a-f0-9]{64}$")
    pseudonymized: bool = False


class ParsedDocument(Contract):
    parser_revision: str = Field(default="structural-v1", max_length=128)
    units: tuple[TextUnit, ...] = Field(max_length=2048)
    warnings: tuple[str, ...] = Field(default=(), max_length=8)


class EmbedTexts(Contract):
    """Entity vectors have a separate, single-text, cache-free contract."""

    purpose: Literal["document", "entity"] = "document"
    execution_id: UnitId | None = None
    texts: tuple[Annotated[str, Field(min_length=1, max_length=16384)], ...] = (
        Field(min_length=1, max_length=32)
    )
    query: bool = Field(default=False, strict=True)
    images: tuple[
        Annotated[str, Field(min_length=1, max_length=34952536)] | None, ...
    ] = Field(default=(), max_length=32)

    @model_validator(mode="after")
    def image_alignment(self) -> "EmbedTexts":
        if self.purpose == "entity" and (
            self.execution_id is None
            or self.images
            or len(self.texts) != 1
            or not self.texts[0].strip()
        ):
            raise ValueError(
                "Entity embedding requires one text and an execution identity"
            )
        if self.images and (len(self.images) != len(self.texts) or self.query):
            raise ValueError("Images must align with document texts")
        if (
            sum(len(image) for image in self.images if image is not None)
            > 34952536
        ):
            raise ValueError("Visual embedding batch size exceeded")
        return self


class EmbeddedTexts(Contract):
    profile_id: UnitId
    encoder: Encoder | None = None
    vectors: tuple[Vector, ...] = Field(min_length=1, max_length=32)

    def verify(self, request: EmbedTexts) -> None:
        """Reject an absent, incompatible or unrequested execution receipt."""
        if len(self.vectors) != len(request.texts):
            raise ValueError("Invalid embedding batch count")
        if request.execution_id is None and self.encoder is None:
            return
        if (
            self.encoder is None
            or self.encoder.execution_id != request.execution_id
            or self.profile_id != request.execution_id
            or "text" not in self.encoder.modalities
            or (any(request.images) and "image" not in self.encoder.modalities)
        ):
            raise ValueError("Embedding execution mismatch")
        width = len(self.vectors[0])
        if request.purpose == "entity" and width != 1024:
            raise ValueError("Invalid entity embedding width")
        if self.encoder.parameters.get("dimensions", str(width)) != str(width):
            raise ValueError("Invalid embedding dimensions")
        for vector in self.vectors:
            if (
                len(vector) != width
                or abs(sum(x * x for x in vector) - 1) > 1e-4
            ):
                raise ValueError("Invalid normalized embedding")


class Embedder(Protocol):
    """Produce vectors and, for pinned requests, an observed execution receipt."""

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts: ...


class ExtractPassage(Contract):
    id: UnitId
    text: str = Field(min_length=1, max_length=16384)


class ExtractFacts(Contract):
    passages: tuple[ExtractPassage, ...] = Field(min_length=1, max_length=8)
    ontology: GolProjection | None = None


class PassageFacts(Contract):
    id: UnitId
    facts: tuple[Fact, ...] = Field(default=(), max_length=8)


class ExtractedFacts(Contract):
    passages: tuple[PassageFacts, ...] = Field(max_length=8)
    warnings: tuple[str, ...] = Field(default=(), max_length=8)


class FactCandidate(Contract):
    passage_id: UnitId
    ordinal: StrictInt = Field(ge=0, le=7)
    fact: Fact
    similarity: FiniteFloat = Field(ge=-1, le=1)


class Recognition(Contract):
    indices: tuple[Annotated[StrictInt, Field(ge=0, le=63)], ...] = Field(
        default=(), max_length=5
    )


class RecognizeFacts(Contract):
    query: str = Field(min_length=1, max_length=2048)
    facts: tuple[FactCandidate, ...] = Field(max_length=64)


class RecognizedFacts(Recognition):
    warnings: tuple[str, ...] = Field(default=(), max_length=8)


class RankPassages(Contract):
    embedding_profile: EmbeddingProfile | None = None
    query: str = Field(min_length=1, max_length=2048)
    passages: tuple[Passage, ...] = Field(min_length=1, max_length=256)
    facts: tuple[FactCandidate, ...] = Field(default=(), max_length=64)
    strategy: Literal["hybrid", "hipporag2"] = "hybrid"
    min_relevance: FiniteFloat = Field(default=0.0, ge=0, le=1)
    recognized: Recognition | None = None
    eskg_links: tuple["GraphLink", ...] = Field(default=(), max_length=1024)

    @model_validator(mode="after")
    def graph_scope(self) -> "RankPassages":
        identifiers = {passage.id for passage in self.passages}
        if len(identifiers) != len(self.passages) or any(
            link.passage_id not in identifiers for link in self.eskg_links
        ):
            raise ValueError("Graph links must stay inside the evidence scope")
        if self.strategy == "hipporag2":
            validate_graph_occurrences(self.passages, self.eskg_links)
        return self


class GraphLink(Contract):
    passage_id: str = Field(min_length=1, max_length=128)
    entity_id: str = Field(min_length=1, max_length=256)
    event_id: str = Field(min_length=1, max_length=256)


class RankedPassage(Contract):
    id: str = Field(min_length=1, max_length=128)
    score: FiniteFloat = Field(ge=0, le=1)
    graph_score: FiniteFloat | None = Field(default=None, ge=0, le=1)


class RankedPassages(Contract):
    passages: tuple[RankedPassage, ...] = Field(max_length=64)
    warnings: tuple[str, ...] = Field(default=(), max_length=8)
    reranker_profile: str | None = Field(default=None, max_length=128)
    engine: Literal["hybrid", "hipporag2-official", "dense-fallback"] = "hybrid"
