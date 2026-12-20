"""Interpret a historical pinned entity publication as a logical model request."""

import re

from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand
from pydantic import JsonValue, TypeAdapter

from galadril_vision.adapters.logical_model import LogicalModelStep
from galadril_vision.application.errors import CommandProcessingError
from galadril_vision.common.config import VisionConfig

_PARAMETERS = TypeAdapter(dict[str, JsonValue])


class EntityEmbeddingStep:
    """Preserve historical space pins without exposing a second inference route."""

    CAPABILITY = "core.model.entity_embedding"
    MODEL = "galadril_scribe.retrieval_models.ProfiledEmbeddings"

    def __init__(self, config: VisionConfig) -> None:
        self._tenant = config.runtime_tenant_id
        self._logical = LogicalModelStep()

    async def execute(
        self, command: PipelineCommand, step: PipelineStep
    ) -> dict[str, JsonValue]:
        """Resolve the current entity slot and fail before transfer on a changed pin."""
        parameters = _PARAMETERS.validate_python(
            step.params.model_extra or {}, strict=True
        )
        space = parameters.get("embedding_space_id")
        if (
            self._tenant not in {None, command.tenant_id}
            or step.model != self.MODEL
            or step.capability_id not in {None, self.CAPABILITY}
            or step.model_requirement is not None
            or step.type is not StepType.INFERENCE
            or not step.ontology_required
            or not isinstance(space, str)
            or not re.fullmatch("[a-f0-9]{64}", space)
        ):
            raise CommandProcessingError(
                "Entity embedding admission unavailable"
            )

        try:
            logical = PipelineStep.model_validate(
                {
                    "step": step.step,
                    "type": "inference",
                    "input_from": step.input_from,
                    "ontology_required": True,
                    "model_requirement": {
                        "slot": "entity.embedding",
                        "capability": "embedding",
                    },
                    "params": {
                        "gol_transfer_symbol_key": parameters.get(
                            "gol_transfer_symbol_key"
                        )
                    },
                }
            )
            return await self._logical.execute(
                command, logical, required_space=space
            )
        except ValueError:
            raise CommandProcessingError(
                "Entity embedding input or result unavailable"
            ) from None

    async def close(self) -> None:
        """The shared broker client owns each request and its transport lifetime."""
