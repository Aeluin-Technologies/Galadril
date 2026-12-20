"""One logical inference step under the live, deployed GOL transfer permit."""

import asyncio
import json
from datetime import datetime

from galadril_model_client import ModelClient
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
from galadril_pipeline.config import ModelCapability, PipelineStep, StepType
from galadril_pipeline.embedding_profiles import EmbeddingProfile
from galadril_pipeline.events import PipelineCommand
from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    EmbeddingOutput,
    ForecastInput,
    ForecastOutput,
    GenerationInput,
    GenerationOutput,
    Message,
    ModelPlan,
    OcrInput,
    OcrOutput,
    RerankingInput,
    RerankingOutput,
    ScientificInput,
    ScientificOutput,
    TranscriptionInput,
    TranscriptionOutput,
    VisionInput,
    VisionOutput,
)
from pydantic import BaseModel, JsonValue, TypeAdapter

from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.types import EmbeddingProvenance
from galadril_vision.compute.helpers import extract_inline_text

_OBJECT = TypeAdapter(dict[str, JsonValue])
_SCHEMAS: dict[ModelCapability, tuple[type[BaseModel], type[BaseModel]]] = {
    "generation": (GenerationInput, GenerationOutput),
    "embedding": (EmbeddingInput, EmbeddingOutput),
    "reranking": (RerankingInput, RerankingOutput),
    "vision": (VisionInput, VisionOutput),
    "ocr": (OcrInput, OcrOutput),
    "transcription": (TranscriptionInput, TranscriptionOutput),
    "forecast": (ForecastInput, ForecastOutput),
    "scientific": (ScientificInput, ScientificOutput),
}


def valid_index_timestamp(value: JsonValue) -> bool:
    """Require a stable instant before requesting an authorized embedding."""
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _input(plan: ModelPlan, payload: JsonValue) -> BaseModel:
    """Map only approved inline content. Never forward a source envelope."""
    text = extract_inline_text(payload)
    if plan.embedding_profile is not None:
        if (
            not text
            or not text.strip()
            or plan.embedding_profile.dimension != 1024
        ):
            raise ValueError("Invalid index input")
        return EmbeddingInput(
            texts=(text,),
            purpose="entity",
            execution_id=plan.embedding_profile.index.execution_id,
        )
    capability = plan.execution.capability
    if capability == "generation" and text:
        # Reserve at least half the context for the prompt and chat framing.
        # The native tokenizer validates the final sequence without truncation.
        return GenerationInput(
            messages=(Message(role="user", content=text),),
            max_tokens=min(1024, max(1, plan.definition.context // 2)),
        )
    if not isinstance(payload, dict) or not isinstance(
        payload.get("model_input"), dict
    ):
        raise ValueError("Missing model input")
    schema, _ = _SCHEMAS[capability]
    return schema.model_validate_json(json.dumps(payload["model_input"]))


def _projection(
    plan: ModelPlan,
    request: BaseModel,
    output: dict[str, JsonValue],
    record_id: str,
) -> dict[str, JsonValue]:
    """Project validated inference evidence without operation credentials."""
    run = plan.execution
    _, schema = _SCHEMAS[run.capability]
    result = schema.model_validate_json(json.dumps(output))
    data: dict[str, JsonValue] = {
        "model_name": run.model,
        "model_version": run.revision,
        "model_execution": _OBJECT.validate_json(run.model_dump_json()),
        "prediction": _OBJECT.validate_json(result.model_dump_json()),
    }
    if isinstance(result, RerankingOutput) and isinstance(
        request, RerankingInput
    ):
        result.verify(request)
    if isinstance(result, ForecastOutput) and isinstance(
        request, ForecastInput
    ):
        if len(result.predictions) != request.horizon:
            raise ValueError("Unexpected forecast horizon")
    if isinstance(result, EmbeddingOutput) and isinstance(
        request, EmbeddingInput
    ):
        result.verify(request)
        profile = plan.embedding_profile
        if profile is None or result.encoder != profile.index:
            raise ValueError("Unapproved embedding")
        (vector,) = result.vectors
        receipt = EmbeddingProvenance(
            embedding_profile=profile.space_id,
            embedding_execution_id=profile.index.execution_id,
            embedding_artifact_sha256=profile.index.artifact_sha256,
            embedding_remote_identity_sha256=profile.index.remote_identity_sha256,
            model_name=run.model,
            model_version=run.revision,
        )
        receipt.check(vector)
        data.update(receipt.fields())
        data["raw_modality"] = "text"
        data["prediction"] = {
            "embedding": list(vector),
            "modality": "text",
            "gol_value": {"record_id": record_id},
        }
    return data


class LogicalModelStep:
    """Resolve the published slot once and release output only after permit completion."""

    async def execute(
        self,
        command: PipelineCommand,
        step: PipelineStep,
        *,
        required_space: str | None = None,
    ) -> dict[str, JsonValue]:
        """Run an admitted model on behalf of exactly one tenant and source."""
        selector = _OBJECT.validate_python(step.params.model_extra or {}).get(
            "gol_transfer_symbol_key"
        )
        lease = active_gol_lease()
        need = step.model_requirement
        record = command.payload.get("record")
        if (
            command.step != step.step
            or command.step_type is not StepType.INFERENCE
            or step.type is not StepType.INFERENCE
            or need is None
            or not step.ontology_required
            or lease is None
            or lease.tenant_id != command.tenant_id
            or not active_gol_source_object_id()
            or not isinstance(selector, str)
            or lease.symbol(selector) is None
            or not isinstance(record, dict)
        ):
            raise CommandProcessingError("Model admission unavailable")
        record_id = record.get("record_id")
        if (
            not isinstance(record_id, str)
            or not record_id.strip()
            or len(record_id) > 252
        ):
            raise CommandProcessingError("Invalid record identity")
        if need.capability == "embedding" and not valid_index_timestamp(
            record.get("timestamp")
        ):
            raise CommandProcessingError("Invalid index input timestamp")
        client = ModelClient.configured()
        plan = await client.resolve(
            command.tenant_id, need.capability, need.slot
        )
        profile = plan.embedding_profile
        if required_space is not None and (
            profile is None or profile.space_id != required_space
        ):
            raise CommandProcessingError("Pinned embedding space unavailable")
        request = _input(plan, record.get("raw_payload"))
        effect = GolEffect(
            operation="transfer",
            target=selector,
            destination="llm",
            purpose="extraction",
            embeddingSpaceId=profile.space_id if profile is not None else None,
        )
        remote = RemoteEffect()
        deadline = asyncio.get_running_loop().time() + EFFECT_WINDOW_SECONDS
        async with (
            asyncio.timeout_at(deadline),
            protected_gol_effects(
                (effect,), tenant_id=command.tenant_id, remote_effect=remote
            ) as receipts,
        ):
            if profile is not None:
                (receipt,) = receipts
                if (
                    not receipt
                    or EmbeddingProfile.model_validate_json(receipt) != profile
                ):
                    raise CommandProcessingError(
                        "Embedding approval unavailable"
                    )
            response = await client.invoke(plan, request, (remote, deadline))
            data = _projection(plan, request, response.output, record_id)
        return {
            "record": {**record, "gol_value": {"record_id": record_id}},
            "data": data,
        }
