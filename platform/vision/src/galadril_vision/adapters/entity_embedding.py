"""Index admitted inline text only inside the approved Registry space."""

import asyncio
import re
from datetime import datetime
from typing import Annotated

import httpx
from galadril_ontology import (
    GolEffect,
    active_gol_lease,
    active_gol_source_object_id,
    protected_gol_effects,
)
from galadril_ontology.effect_deadline import (
    EFFECT_WINDOW_SECONDS,
    RemoteEffect,
)
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.embedding_profiles import (
    Digest,
    EmbeddingProfile,
    Encoder,
)
from galadril_pipeline.events import PipelineCommand
from pydantic import Field, FiniteFloat, JsonValue, TypeAdapter

from galadril_vision.adapters.memory import Contract, ScribeTransport
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.types import EmbeddingProvenance
from galadril_vision.compute.helpers import extract_inline_text

_PARAMETERS = TypeAdapter(dict[str, JsonValue])


def _valid_timestamp(value: JsonValue) -> bool:
    """Require a stable instant before requesting an authorized embedding."""
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


class _IndexResult(Contract):
    profile_id: Digest
    vectors: tuple[
        Annotated[
            tuple[FiniteFloat, ...], Field(min_length=1024, max_length=1024)
        ]
    ]
    encoder: Encoder


class EntityEmbeddingStep(ScribeTransport):
    """Request a document-side entity vector only for a bound inference step."""

    __slots__ = ()
    CAPABILITY = "core.model.entity_embedding"
    MODEL = "galadril_scribe.retrieval_models.ProfiledEmbeddings"

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        """Transfer one authorized text without its source metadata or handles."""
        lease = active_gol_lease()
        parameters = _PARAMETERS.validate_python(
            step.params.model_extra or {}, strict=True
        )
        selector = parameters.get("gol_transfer_symbol_key")
        space_id = parameters.get("embedding_space_id")
        record = command.payload.get("record")
        if (
            command.step != step.step
            or command.step_type is not StepType.INFERENCE
            or step.type is not StepType.INFERENCE
            or step.capability_id not in {None, self.CAPABILITY}
            or step.model != self.MODEL
            or not step.ontology_required
            or lease is None
            or lease.tenant_id != command.tenant_id
            or not active_gol_source_object_id()
            or not isinstance(space_id, str)
            or not re.fullmatch("[0-9a-f]{64}", space_id)
            or not isinstance(selector, str)
            or lease.symbol(selector) is None
            or not isinstance(record, dict)
        ):
            raise CommandProcessingError(
                "Entity embedding admission unavailable"
            )
        record_id = record.get("record_id")
        text = extract_inline_text(record.get("raw_payload"))
        if (
            not isinstance(record_id, str)
            or not 1 <= len(record_id) <= 252
            or not record_id.strip()
            or not _valid_timestamp(record.get("timestamp"))
            or not text
            or not text.strip()
            or len(text) > 16384
        ):
            raise CommandProcessingError("Entity embedding input unavailable")
        effect = GolEffect(
            operation="transfer",
            target=selector,
            destination="llm",
            purpose="extraction",
            embeddingSpaceId=space_id,
        )
        try:
            profile, vector = await self._index(
                command.tenant_id, effect, space_id, text
            )
        except (ValueError, httpx.HTTPError):
            raise CommandProcessingError(
                "Entity embedding unavailable"
            ) from None
        return {
            "record": {**record, "gol_value": {"record_id": record_id}},
            "data": {
                **profile.fields(),
                "raw_modality": "text",
                "prediction": {
                    "embedding": list(vector),
                    "modality": "text",
                    "gol_value": {"record_id": record_id},
                },
            },
        }

    async def _index(
        self,
        tenant: str,
        effect: GolEffect,
        space_id: str,
        text: str,
    ) -> tuple[EmbeddingProvenance, tuple[float, ...]]:
        """Resolve the approved index role before disclosing the source text."""
        deadline = asyncio.get_running_loop().time() + EFFECT_WINDOW_SECONDS
        remote = RemoteEffect()
        async with (
            asyncio.timeout_at(deadline),
            protected_gol_effects(
                (effect,), tenant_id=tenant, remote_effect=remote
            ) as receipts,
        ):
            (receipt,) = receipts
            if not receipt:
                raise ValueError("Missing Registry profile")
            approved = EmbeddingProfile.model_validate_json(receipt)
            if (
                approved.space_id != space_id
                or approved.dimension != 1024
                or "text" not in approved.index.modalities
            ):
                raise ValueError("Incompatible Registry profile")
            async with self._inference_client() as http:
                body = await self._request(
                    http,
                    "/pipeline/embed",
                    {
                        "texts": [text],
                        "query": False,
                        "purpose": "entity",
                        "execution_id": approved.index.execution_id,
                    },
                    remote.request_headers(deadline),
                    remote,
                )
            result = _IndexResult.model_validate_json(body, strict=True)
            observed = result.encoder
            if (
                result.profile_id != observed.execution_id
                or observed != approved.index
            ):
                raise ValueError("Index encoder mismatch")
            (vector,) = result.vectors
            provenance = EmbeddingProvenance(
                embedding_profile=approved.space_id,
                embedding_execution_id=observed.execution_id,
                embedding_artifact_sha256=observed.artifact_sha256,
                model_name=observed.model,
                model_version=observed.revision,
            )
            provenance.check(vector)
            return provenance, vector
