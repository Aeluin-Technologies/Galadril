"""Base class tracking LLM interface utilities and structured generation via Outlines."""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ValidationError
from structlog.stdlib import get_logger

from eru.common.exceptions import ReasoningError

logger = get_logger(__name__)


class StructuredBackend(Protocol):
    """Produce a payload for a caller-supplied schema and generation budget."""

    def __call__(
        self,
        prompt: str,
        schema: type[BaseModel],
        /,
        *,
        max_new_tokens: int,
    ) -> object:
        """Return a payload that the caller can validate against the schema."""
        ...


class OutlinesGenerator:
    """Base generator that handles structured LLM outputs and schema parsing.

    Attributes:
        model: The underlying Outlines-compatible model or backend pipeline runner.
        max_new_tokens: The upper token threshold cap allocated per target completion.
    """

    def __init__(
        self, model: StructuredBackend, max_new_tokens: int = 1024
    ) -> None:
        """Bind a backend and the token limit for every generation request."""
        self.model = model
        self.max_new_tokens = max_new_tokens
        logger.info(
            "outlines_generator_base_initialized",
            model_backend_type=type(model).__name__,
            max_new_tokens=max_new_tokens,
        )

    def generate[T: BaseModel](self, prompt: str, schema: type[T]) -> T:
        """Generate and validate one response against the requested schema.

        Args:
            prompt: The full structured input prompt text block.
            schema: The target Pydantic model class definition to validate against.

        Returns:
            An instance of the requested schema. JSON text is parsed as JSON,
            backend models are revalidated from their fields, and other
            Python values are validated directly.

        Raises:
            ReasoningError: If validation checks fail or generation crashes.
        """
        schema_name = schema.__name__
        log = logger.bind(
            schema_name=schema_name,
            prompt_length=len(prompt),
        )
        log.info("outlines_structural_generation_invoked")

        try:
            result = self.model(
                prompt,
                schema,
                max_new_tokens=self.max_new_tokens,
            )

            log.debug(
                "outlines_backend_returned_payload",
                payload_type=type(result).__name__,
            )

            if isinstance(result, str):
                return schema.model_validate_json(result)

            if isinstance(result, BaseModel):
                return schema.model_validate(result.model_dump())

            return schema.model_validate(result)

        except ValidationError as e:
            log.warning(
                "outlines_output_schema_validation_failed",
                error_type=type(e).__name__,
            )
            raise ReasoningError("Structured output violates schema") from e
        except Exception as e:
            log.warning(
                "outlines_backend_runtime_crashed", error_type=type(e).__name__
            )
            raise ReasoningError("Structured generation failed") from e

    def system_user_prompt(self, system: str, user: str) -> str:
        """Formats standard ChatML text blocks into a single model execution string.

        Args:
            system: Structural context and strict processing guidelines.
            user: Runtime textual data payload configurations.

        Returns:
            The two text blocks with surrounding whitespace stripped and
            wrapped in ChatML role delimiters.
        """
        logger.debug(
            "formatting_chatml_prompt",
            system_chars=len(system),
            user_chars=len(user),
        )
        return (
            "<|im_start|>system\n"
            f"{system.strip()}\n"
            "<|im_end|>\n"
            "<|im_start|>user\n"
            f"{user.strip()}\n"
            "<|im_end|>\n"
            "<|im_start|>assistant\n"
        )
