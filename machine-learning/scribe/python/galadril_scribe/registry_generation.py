"""Pydantic AI integration for an explicitly selected text-only generation slot."""

from collections.abc import AsyncGenerator, Iterator
from contextlib import asynccontextmanager
from json import dumps

from galadril_model_client import ModelClient, ModelFailure
from galadril_pipeline.model_contracts import (
    GenerationInput,
    GenerationOutput,
    Message,
)
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    SystemPromptPart,
    TextContent,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models import (
    CompletedStreamedResponse,
    Model,
    ModelRequestParameters,
    StreamedResponse,
)
from pydantic_ai.settings import ModelSettings

from galadril_scribe.gol_transport import delegated_effect
from galadril_scribe.model_gateway import model_identity


def _turns(messages: list[ModelMessage]) -> Iterator[Message]:
    for message in messages:
        for part in message.parts:
            if isinstance(part, SystemPromptPart):
                yield Message(role="system", content=part.content)
            elif isinstance(part, TextPart):
                yield Message(role="assistant", content=part.content)
            elif isinstance(part, UserPromptPart):
                contents = (
                    (part.content,)
                    if isinstance(part.content, str)
                    else part.content
                )
                for item in contents:
                    value = (
                        item.content if isinstance(item, TextContent) else item
                    )
                    if not isinstance(value, str):
                        raise ModelFailure("Unsupported generation modality")
                    yield Message(role="user", content=value)
            else:
                raise ModelFailure("Unsupported generation history")


class RegistryGeneration(Model):
    """Use one admitted text completion per model turn, without tool emulation."""

    def __init__(
        self, client: ModelClient, slot: str = "scribe.generation"
    ) -> None:
        super().__init__()
        self._client = client
        self._slot = slot

    @property
    def model_name(self) -> str:
        return self._slot

    @property
    def system(self) -> str:
        return "registry"

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        """Reject unsupported operations before resolving the model."""
        settings, params = self.prepare_request(
            model_settings, model_request_parameters
        )
        if (
            params.output_mode not in {"text", "prompted"}
            or params.declared_function_tools
            or params.native_tools
        ):
            raise ModelFailure("Expected plain text generation")
        instructions = self._get_instruction_parts(messages, params) or ()
        turns = [
            Message(role="system", content=part.content)
            for part in instructions
            if part.content
        ]
        turns.extend(_turns(messages))
        body = GenerationInput(
            messages=tuple(turns),
            max_tokens=(settings or {}).get("max_tokens") or 1024,
            temperature=(settings or {}).get("temperature") or 0.0,
        )
        plan = await self._client.resolve(
            model_identity(), "generation", self.model_name
        )
        effect = delegated_effect()
        result = await self._client.invoke(plan, body, effect)
        output = GenerationOutput.model_validate_json(dumps(result.output))
        return ModelResponse(
            parts=[TextPart(output.text)],
            model_name=self.model_name,
            provider_name=self.system,
            metadata={"execution": result.execution.model_dump(mode="json")}
            if effect is not None
            else None,
        )

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: object = None,
    ) -> AsyncGenerator[StreamedResponse]:
        """Emit only a complete result after the broker verifies the receipt."""
        result = await self.request(
            messages, model_settings, model_request_parameters
        )
        yield CompletedStreamedResponse(
            result,
            model_request_parameters=model_request_parameters,
            replay_events=True,
        )
