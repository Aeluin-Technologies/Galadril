"""Provider-independent worker contracts. No URL or credential crosses this boundary."""

from typing import Annotated, Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

from galadril_pipeline.config import (
    ModelCapability,
    ModelRequirement,
    ModelSlot,
)
from galadril_pipeline.embedding_profiles import (
    Digest,
    EmbeddingProfile,
    Encoder,
)

type Text = Annotated[str, Field(min_length=1, max_length=16384)]
type Image = Annotated[str, Field(min_length=1, max_length=34952536)]
type Vector = Annotated[
    tuple[FiniteFloat, ...], Field(min_length=1, max_length=4096)
]


class _Contract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, hide_input_in_errors=True
    )


class ModelExecution(ModelRequirement):
    """A receipt can identify a run but cannot authorize a workload."""

    tenant: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    origin: Literal["platform", "tenant_default", "tenant_binding"]
    profile_revision: str = Field(pattern=r"^[a-zA-Z0-9_-]{20,128}$")
    execution_id: str = Field(
        pattern=r"^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$"
    )
    deployment: ModelSlot
    model: str = Field(min_length=1, max_length=256)
    revision: ModelSlot
    provider: ModelSlot
    adapter: ModelSlot
    contract_sha256: Digest
    remote_weights_unverified: bool


class ModelDefinition(_Contract):
    """Declared schemas and runtime constraints for one implementation."""

    id: ModelSlot
    model: str = Field(min_length=1, max_length=256)
    capabilities: tuple[ModelCapability, ...] = Field(
        min_length=1, max_length=8
    )
    modalities: tuple[ModelSlot, ...] = Field(min_length=1, max_length=32)
    input_schema: ModelSlot
    output_schema: ModelSlot
    max_batch: int = Field(ge=1, le=4096)
    context: int = Field(ge=1, le=4294967295)
    streaming: bool
    partition: ModelSlot
    composition: ModelSlot


class ModelArtifact(_Contract):
    """Content addresses for immutable local inference assets."""

    version: ModelSlot
    license: ModelSlot
    weights: Digest
    tokenizer: Digest
    preprocessing: Digest


class RayTarget(_Contract):
    """Only operator-installed runtimes may interpret this declaration."""

    kind: Literal["ray"]
    runtime: ModelSlot
    artifact: ModelArtifact
    cpus: int = Field(ge=1, le=256)
    gpus: int = Field(ge=0, le=64)


class PrivateTarget(_Contract):
    """Platform-approved, isolated preprocessing that cannot enter a Ray task."""

    kind: Literal["private"]
    runtime: Literal["gliner"]
    artifact: ModelArtifact


class RemoteTarget(_Contract):
    """The broker alone knows the destination and authentication material."""

    kind: Literal["remote"]


class ModelRoute(_Contract):
    """One validated, credential-free execution route."""

    execution: ModelExecution
    definition: ModelDefinition
    target: RayTarget | RemoteTarget | PrivateTarget = Field(
        discriminator="kind"
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        run = self.execution
        private = isinstance(self.target, PrivateTarget)
        if private != (run.slot == "document.privacy") or (
            private
            and (
                run.origin != "platform"
                or run.provider != "private"
                or run.capability != "scientific"
                or self.definition.capabilities != ("scientific",)
                or self.definition.modalities != ("text",)
                or self.definition.input_schema != "private-sources"
                or self.definition.output_schema != "pseudonymized-text"
                or self.definition.streaming
            )
        ):
            raise ValueError("Invalid private preprocessing route")
        if (
            run.model != self.definition.model
            or run.capability not in self.definition.capabilities
            or run.remote_weights_unverified
            != isinstance(self.target, RemoteTarget)
            or (
                isinstance(self.target, (RayTarget, PrivateTarget))
                and run.adapter != self.target.runtime
            )
        ):
            raise ValueError("Inconsistent model route")
        return self


class ModelPlan(ModelRoute):
    """Index and query roles share exactly one qualified vector space."""

    embedding_profile: EmbeddingProfile | None = None
    query: ModelRoute | None = None

    @model_validator(mode="after")
    def _pair(self) -> Self:
        if self.execution.capability != "embedding":
            if self.embedding_profile is not None or self.query is not None:
                raise ValueError("Unexpected encoder pair")
            return self
        if self.embedding_profile is None or self.query is None:
            raise ValueError("Missing encoder pair")
        for route, encoder in (
            (self, self.embedding_profile.index),
            (self.query, self.embedding_profile.query),
        ):
            run = route.execution
            if (
                run.tenant != self.execution.tenant
                or run.profile_revision != self.execution.profile_revision
                or run.slot != self.execution.slot
                or run.origin != self.execution.origin
                or run.capability != "embedding"
                or run.model != encoder.model
                or run.revision != encoder.revision
                or run.remote_weights_unverified
                != (encoder.remote_identity_sha256 is not None)
                or (
                    isinstance(route.target, RayTarget)
                    and route.target.artifact.weights != encoder.artifact_sha256
                )
            ):
                raise ValueError("Mismatched encoder route")
        return self


class EmbeddingInput(_Contract):
    """Aligned texts and optional image content for one encoder role."""

    texts: tuple[Text, ...] = Field(min_length=1, max_length=32)
    query: bool = False
    images: tuple[Image | None, ...] = Field(default=(), max_length=32)
    purpose: Literal["document", "entity"] = "document"
    execution_id: Digest | None = None

    @model_validator(mode="after")
    def _alignment(self) -> Self:
        if self.images and (self.query or len(self.images) != len(self.texts)):
            raise ValueError("Unaligned embedding inputs")
        if sum(len(image) for image in self.images if image) > 34952536:
            raise ValueError("Image batch too large")
        if self.purpose == "entity" and (
            self.execution_id is None or len(self.texts) != 1 or self.images
        ):
            raise ValueError("Expected one pinned entity embedding")
        return self


class EmbeddingOutput(_Contract):
    """Dense vectors ordered like the requested texts."""

    profile_id: str = Field(min_length=1, max_length=256)
    encoder: Encoder | None = None
    vectors: tuple[Vector, ...] = Field(min_length=1, max_length=32)

    def verify(self, request: EmbeddingInput) -> None:
        """Check cardinality, exact pin and unit norm before reuse."""
        if len(self.vectors) != len(request.texts):
            raise ValueError("Embedding cardinality mismatch")
        if request.execution_id is not None and (
            self.encoder is None
            or self.encoder.execution_id != request.execution_id
        ):
            raise ValueError("Embedding execution mismatch")
        width = len(self.vectors[0])
        if self.encoder is not None and (
            self.profile_id != self.encoder.execution_id
            or self.encoder.parameters.get("dimensions", str(width))
            != str(width)
        ):
            raise ValueError("Invalid embedding receipt")
        if request.purpose == "entity" and width != 1024:
            raise ValueError("Unsupported entity dimension")
        for vector in self.vectors:
            if (
                len(vector) != width
                or abs(sum(x * x for x in vector) - 1) > 1e-4
            ):
                raise ValueError("Invalid normalized vector")


class RerankingInput(_Contract):
    """Documents preserve input order, including duplicates."""

    query: Text
    documents: tuple[Text, ...] = Field(min_length=1, max_length=256)


class RerankingOutput(_Contract):
    """One normalized relevance score per input document."""

    profile_id: str = Field(min_length=1, max_length=256)
    scores: tuple[Annotated[FiniteFloat, Field(ge=0, le=1)], ...] = Field(
        min_length=1, max_length=256
    )

    def verify(self, request: RerankingInput) -> None:
        """Reject omitted, repeated or excess scores."""
        if len(self.scores) != len(request.documents):
            raise ValueError("Reranking cardinality mismatch")


class Message(_Contract):
    """A single turn in a text generation request."""

    role: Literal["system", "assistant", "user"]
    content: Text


class GenerationInput(_Contract):
    """A bounded completion request without backend-specific options."""

    messages: tuple[Message, ...] = Field(min_length=1, max_length=128)
    max_tokens: int = Field(default=1024, ge=1, le=131072)
    temperature: FiniteFloat = Field(default=0.0, ge=0, le=2)


class GenerationOutput(_Contract):
    """One generated answer."""

    text: str = Field(min_length=1, max_length=1048576)


class VisionInput(_Contract):
    """Image understanding with a textual instruction."""

    image: Image
    instruction: Text


class VisionOutput(_Contract):
    """Description of the requested visual content."""

    description: Text


class OcrInput(_Contract):
    """Recognition of one document page."""

    image: Image
    language: str | None = Field(default=None, max_length=32)


class OcrOutput(_Contract):
    """Recognized lines in reading order."""

    lines: tuple[Text, ...] = Field(max_length=4096)


class TranscriptionInput(_Contract):
    """Bounded encoded audio with explicit format."""

    audio: str = Field(min_length=1, max_length=34952536)
    format: Literal["wav", "flac", "mp3"]


class TranscriptionOutput(_Contract):
    """Transcription in the source language."""

    transcript: str = Field(max_length=1048576)


class ForecastInput(_Contract):
    """An ordered, equally spaced observation window."""

    observations: tuple[FiniteFloat, ...] = Field(
        min_length=2, max_length=65536
    )
    horizon: int = Field(ge=1, le=4096)


class ForecastOutput(_Contract):
    """Point estimates in ascending temporal order."""

    predictions: Vector


class ScientificInput(_Contract):
    """Numerical observations for a declared scientific schema."""

    features: tuple[Vector, ...] = Field(min_length=1, max_length=256)


class ScientificOutput(_Contract):
    """Numerical results following the declared output schema."""

    results: tuple[Vector, ...] = Field(min_length=1, max_length=256)


class Generation(Protocol):
    async def generate(self, request: GenerationInput) -> GenerationOutput: ...


class Embeddings(Protocol):
    async def embed(self, request: EmbeddingInput) -> EmbeddingOutput: ...


class Reranking(Protocol):
    async def rerank(self, request: RerankingInput) -> RerankingOutput: ...


class Vision(Protocol):
    async def describe(self, request: VisionInput) -> VisionOutput: ...


class Ocr(Protocol):
    async def recognize(self, request: OcrInput) -> OcrOutput: ...


class Transcription(Protocol):
    async def transcribe(
        self, request: TranscriptionInput
    ) -> TranscriptionOutput: ...


class Forecast(Protocol):
    async def forecast(self, request: ForecastInput) -> ForecastOutput: ...


class ScientificInference(Protocol):
    async def predict(self, request: ScientificInput) -> ScientificOutput: ...
