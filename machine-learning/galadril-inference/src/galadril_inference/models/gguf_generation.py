"""One resident llama.cpp context with an operator-defined ChatML grammar."""

from pathlib import Path

from galadril_pipeline.model_contracts import GenerationInput, GenerationOutput
from pydantic import BaseModel, ConfigDict, Field


class _Choice(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    text: str


class _Usage(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    total_tokens: int = Field(ge=1, le=8192)


class _Completion(BaseModel):
    model_config = ConfigDict(strict=True, hide_input_in_errors=True)
    choices: list[_Choice] = Field(min_length=1, max_length=1)
    usage: _Usage


class GgufGeneration:
    """Load verified GGUF bytes once. No model-supplied chat template is invoked."""

    def __init__(self, directory: Path, context: int, cpus: int) -> None:
        from llama_cpp import Llama

        if not 512 <= context <= 8192:
            raise ValueError("Invalid generation context")
        self._native = Llama(
            model_path=str(directory / "model.gguf"),
            chat_format="chatml",
            n_ctx=context,
            n_threads=cpus,
            n_threads_batch=cpus,
            n_gpu_layers=0,
            verbose=False,
        )
        self._context = context

    def _tokens(self, request: GenerationInput) -> list[int]:
        def tokenize(value: str, *, control: bool) -> list[int]:
            return self._native.tokenize(
                value.encode(), add_bos=False, special=control
            )

        prompt: list[int] = []
        for message in request.messages:
            prompt.extend(
                tokenize(f"<|im_start|>{message.role}\n", control=True)
            )
            prompt.extend(tokenize(message.content, control=False))
            prompt.extend(tokenize("<|im_end|>\n", control=True))
            if len(prompt) + request.max_tokens > self._context:
                raise ValueError("Generation context exceeded")
        prompt.extend(
            tokenize(
                "<|im_start|>assistant\n<think>\n\n</think>\n\n", control=True
            )
        )
        if len(prompt) + request.max_tokens > self._context:
            raise ValueError("Generation context exceeded")
        return prompt

    def complete(
        self, request: GenerationInput
    ) -> tuple[GenerationOutput, int]:
        """Tokenize user content without interpreting control symbols."""
        prompt = self._tokens(request)
        self._native.reset()
        try:
            result = _Completion.model_validate(
                self._native.create_completion(
                    prompt,
                    max_tokens=request.max_tokens,
                    temperature=request.temperature,
                    stop=["<|im_end|>", "<|im_start|>"],
                    seed=0,
                )
            )
            (answer,) = result.choices
            return GenerationOutput(
                text=answer.text.strip()
            ), result.usage.total_tokens
        finally:
            self._native.reset()
