"""Model ports for private retrieval. Tenant scope follows one admitted operation."""

import asyncio
import base64
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from json import dumps

from galadril_model_client import ModelClient, ModelFailure
from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    EmbeddingOutput,
    OcrInput,
    OcrOutput,
    RerankingInput,
    RerankingOutput,
)

from galadril_scribe.gol_transport import delegated_effect
from galadril_scribe.retrieval_contracts import EmbeddedTexts, EmbedTexts

_TENANT: ContextVar[str | None] = ContextVar("model_tenant", default=None)
_RERANKER: ContextVar[str | None] = ContextVar("reranker_receipt", default=None)


@contextmanager
def model_tenant(tenant: str | None) -> Generator[None]:
    """Bind the caller's workload-authenticated tenant for this task only."""
    identity = _TENANT.set(tenant)
    receipt = _RERANKER.set(None)
    try:
        yield
    finally:
        _RERANKER.reset(receipt)
        _TENANT.reset(identity)


def model_identity() -> str:
    """Read the identity of this admitted operation only."""
    tenant = _TENANT.get()
    if not tenant:
        raise ModelFailure("Model tenant unavailable")
    return tenant


class RegistryOcr:
    """Bridge the synchronous, off-loop PDF decoder to a tenant-bound OCR slot."""

    def __init__(self, client: ModelClient) -> None:
        self._client = client

    def read(self, image: bytes) -> str:
        """Only the PDF worker thread owns this loop and the request-scoped transport."""
        body = OcrInput(image=base64.b64encode(image).decode("ascii"))
        response = asyncio.run(
            self._client.execute(model_identity(), "ocr", "document.ocr", body)
        )
        output = OcrOutput.model_validate_json(dumps(response.output))
        return "\n".join(output.lines)[:65536]


class RetrievalPort(ModelClient):
    """Delegate both retrieval roles through the same authoritative Gateway."""

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        """Return the encoder actually used and reject an unqualified substitution."""
        body = EmbeddingInput.model_validate_json(request.model_dump_json())
        plan = await self.resolve(
            model_identity(), "embedding", f"{request.purpose}.embedding"
        )
        response = await self.invoke(plan, body, delegated_effect())
        output = EmbeddingOutput.model_validate_json(dumps(response.output))
        output.verify(body)
        profile = plan.embedding_profile
        if profile is None or output.encoder != (
            profile.query if request.query else profile.index
        ):
            raise ModelFailure("Unexpected embedding receipt")
        if any(len(vector) != profile.dimension for vector in output.vectors):
            raise ModelFailure("Unexpected embedding width")
        result = EmbeddedTexts(
            profile_id=output.profile_id
            if request.execution_id
            else profile.space_id,
            encoder=output.encoder if request.execution_id else None,
            vectors=output.vectors,
        )
        result.verify(request)
        return result

    @property
    def profile_id(self) -> str:
        """Only the calling task can read its successful ranking receipt."""
        profile = _RERANKER.get()
        if profile is None:
            raise ModelFailure("Reranking receipt unavailable")
        return profile

    async def scores(
        self, query: str, documents: tuple[str, ...]
    ) -> tuple[float, ...]:
        """Retain the provider's rank order and preserve duplicate inputs."""
        _RERANKER.set(None)
        body = RerankingInput(query=query, documents=documents)
        response = await self.execute(
            model_identity(), "reranking", "document.reranking", body
        )
        output = RerankingOutput.model_validate_json(dumps(response.output))
        output.verify(body)
        _RERANKER.set(output.profile_id)
        return output.scores
