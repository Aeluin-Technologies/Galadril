"""Tests for the underlying llama.cpp JSON parsing adapter layer."""

from __future__ import annotations

import sys

import pytest
from eru.common.exceptions import ModelResolutionError, ReasoningError
from eru.llm.llamacpp import Completion, LlamaCppConfig, LlamaCppJsonModel
from llama_cpp.llama_grammar import LlamaGrammar
from pydantic import BaseModel, Field, JsonValue


class SimpleSchema(BaseModel):
    id: str


def _completion_returning(payload: object) -> Completion:
    def complete(prompt: str | list[int], **kwargs: object) -> object:
        return payload

    return complete


_EMPTY_COMPLETIONS: tuple[JsonValue, ...] = (
    None,
    {},
    {"choices": []},
    {"choices": [None]},
    {"choices": [{}]},
)


def test_llamacpp_model_parses_markdown_wrapped_json() -> None:
    """Validates markdown parsing stripping tolerances."""

    def fake_llama(prompt: str | list[int], **kwargs: object) -> object:
        return {"choices": [{"text": '```json\n{"id": "test_id"}\n```'}]}

    adapter = LlamaCppJsonModel(llama=fake_llama)
    res = adapter("prompt", SimpleSchema)
    assert res == {"id": "test_id"}


def test_llamacpp_model_wraps_raw_lists_in_relations_key() -> None:
    """Validates automatic conversion fallback for schema arrays."""

    def fake_llama(prompt: str | list[int], **kwargs: object) -> object:
        return {"choices": [{"text": '[{"source_id": "e1"}]'}]}

    class MockRelationsSchema(BaseModel):
        relations: list[dict[str, str]]

    adapter = LlamaCppJsonModel(llama=fake_llama)
    res = adapter("prompt", MockRelationsSchema)
    assert res == {"relations": [{"source_id": "e1"}]}


@pytest.mark.parametrize(
    "completion",
    [
        '{"id":"record"}',
        {"choices": [{"text": '{"id":"record"}'}]},
        {"choices": [{"message": {"content": '{"id":"record"}'}}]},
        {"choices": [{"text": "", "message": {"content": '{"id":"record"}'}}]},
    ],
)
def test_llamacpp_accepts_text_and_chat_completions(
    completion: object,
) -> None:
    adapter = LlamaCppJsonModel(llama=_completion_returning(completion))

    assert adapter("prompt", SimpleSchema) == {"id": "record"}


@pytest.mark.parametrize("completion", _EMPTY_COMPLETIONS)
def test_llamacpp_rejects_responses_without_completion(
    completion: object,
) -> None:
    adapter = LlamaCppJsonModel(llama=_completion_returning(completion))

    with pytest.raises(ReasoningError):
        adapter("prompt", SimpleSchema)


def test_llamacpp_model_raises_reasoning_error_on_invalid_json() -> None:
    """Ensures structural formatting errors raise ReasoningError."""

    def fake_llama(prompt: str | list[int], **kwargs: object) -> object:
        return {"choices": [{"text": "Corrupted non JSON data"}]}

    adapter = LlamaCppJsonModel(llama=fake_llama)
    with pytest.raises(ReasoningError):
        adapter("prompt", SimpleSchema)


def test_llamacpp_config_missing_path() -> None:
    """Ensures initialization without paths fails safely."""
    with pytest.raises(ModelResolutionError):
        LlamaCppJsonModel.from_config(LlamaCppConfig(model_path=None))


def test_schema_errors_do_not_expose_document_content_in_domain_errors() -> (
    None
):
    adapter = LlamaCppJsonModel(
        llama=_completion_returning(
            {"choices": [{"text": '{"id":{"secret":"private-document"}}'}]}
        )
    )
    with pytest.raises(ReasoningError) as failure:
        adapter("private-document", SimpleSchema)
    assert "private-document" not in str(failure.value)


def test_native_generation_enforces_grammar_and_resets_context() -> None:
    calls: list[str] = []
    received: dict[str, object] = {}
    grammar = LlamaGrammar.from_string('root ::= "test"', verbose=False)

    def completion(prompt: str | list[int], **kwargs: object) -> object:
        received.update(kwargs)
        calls.append("generate")
        return {"choices": [{"text": '{"id":"valid"}'}]}

    adapter = LlamaCppJsonModel(
        llama=completion,
        grammar_factory=lambda schema: grammar,
        reset_context=lambda: calls.append("reset"),
    )
    assert adapter("untrusted", SimpleSchema) == {"id": "valid"}
    assert calls == ["reset", "generate"]
    assert received["grammar"] is grammar


def test_qwen_requires_a_tokenizer_before_invoking_native_generation() -> None:
    def unexpected_completion(
        prompt: str | list[int], **kwargs: object
    ) -> object:
        pytest.fail("A Qwen prompt must never bypass tokenization.")

    adapter = LlamaCppJsonModel(llama=unexpected_completion, template="qwen3")

    with pytest.raises(ReasoningError, match="tokenizer"):
        adapter("evidence", SimpleSchema)


def test_qwen_preserves_plain_evidence_tokens() -> None:
    calls: list[tuple[bytes, bool, bool]] = []
    sent: list[str | list[int]] = []

    def tokenize(text: bytes, *, add_bos: bool, special: bool) -> list[int]:
        calls.append((text, add_bos, special))
        return [len(calls)]

    def complete(prompt: str | list[int], **kwargs: object) -> object:
        sent.append(prompt)
        return '{"id":"record"}'

    adapter = LlamaCppJsonModel(
        llama=complete, template="qwen3", tokenizer=tokenize, context_size=4
    )

    assert adapter("evidence", SimpleSchema, max_new_tokens=1) == {
        "id": "record"
    }
    assert calls[1] == (b"evidence", False, False)
    assert [special for _, _, special in calls] == [True, False, True]
    assert sent == [[1, 2, 3]]

    with pytest.raises(ReasoningError, match="context budget"):
        adapter("evidence", SimpleSchema, max_new_tokens=2)

    assert sent == [[1, 2, 3]]


def test_large_string_bounds_do_not_expand_the_native_grammar() -> None:
    grammars: list[str] = []

    class Evidence(BaseModel):
        quote: str = Field(max_length=2048)

    adapter = LlamaCppJsonModel(
        llama=_completion_returning('{"quote":"source"}'),
        grammar_factory=lambda schema: grammars.append(schema),
    )
    assert adapter("evidence", Evidence) == {"quote": "source"}
    assert "maxLength" not in grammars[0]


if __name__ == "__main__":
    sys.exit(pytest.main(["--import-mode=importlib", __file__]))
