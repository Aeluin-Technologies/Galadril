"""Real inference for explicit offline qualification of Scribe."""

import hashlib
from pathlib import Path

from embedding_fixture import LOCAL_DIGEST, TASK, local_profile
from galadril_scribe.retrieval_contracts import EmbeddedTexts, EmbedTexts
from galadril_scribe.retrieval_models import LegacyTextEmbeddings


class LiveEmbeddings:
    """Attach the verified execution identity to the production GGUF adapter."""

    def __init__(self, path: Path) -> None:
        self.engine = LegacyTextEmbeddings(str(path))
        self.profile = local_profile()

    async def embed(self, request: EmbedTexts) -> EmbeddedTexts:
        encoder = self.profile.query if request.query else self.profile.index
        if request.execution_id not in (None, encoder.execution_id) or any(
            request.images
        ):
            raise ValueError("Unapproved local execution")
        result = await self.engine.embed(request)
        model_digest = hashlib.sha256(
            f"qwen3:0.6b:q8_0:{LOCAL_DIGEST}:last:1024:query-instruct-v1:l2".encode()
        ).hexdigest()
        expected = hashlib.sha256(
            f"document-v1:{model_digest}:{TASK}".encode()
        ).hexdigest()
        if result.profile_id != expected:
            raise ValueError("Unexpected local encoder receipt")
        if request.execution_id is None:
            return result
        observed = EmbeddedTexts(
            encoder=encoder,
            profile_id=encoder.execution_id,
            vectors=result.vectors,
        )
        observed.verify(request)
        return observed
