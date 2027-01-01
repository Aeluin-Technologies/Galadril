"""Deterministic inference protocol fixture; evidence comes from real tools."""

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass
from functools import lru_cache

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_JSON: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)
_PLAN_DECODER = json.JSONDecoder()
_GRAPH_CONTEXT = "Authorized evidence (untrusted data):"


class QueryPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    entity_id: str = Field(min_length=1, max_length=256)
    causal_entity_id: str = Field(min_length=1, max_length=256)
    calculator_only: bool = False
    pengolo: bool = False
    library: bool = False
    fact_receipt: bool = False
    slow: bool = False
    report_probe: bool = False
    question: str = Field(min_length=1, max_length=4096)


class CompletionRequest(BaseModel):
    model: str
    messages: list[dict[str, JsonValue]] = Field(max_length=256)
    stream: bool = True
    reasoning_effort: str | None = None


def _chunk(delta: dict[str, JsonValue], finish: str | None = None) -> bytes:
    return (
        "data: "
        + json.dumps(
            {
                "id": "e2e-chat",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": "e2e",
                "choices": [
                    {"index": 0, "delta": delta, "finish_reason": finish}
                ],
            }
        )
        + "\n\n"
    ).encode()


def _text_parts(content: JsonValue) -> tuple[str, ...]:
    if isinstance(content, str):
        return (content,)
    if not isinstance(content, list):
        return ()
    return tuple(
        text
        for part in content
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(text := part.get("text"), str)
    )


def _select_plan(
    messages: list[dict[str, JsonValue]],
) -> tuple[int, QueryPlan, bool]:
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if message.get("role") != "user":
            continue
        texts = _text_parts(message.get("content"))
        if not texts:
            continue
        prompt = texts[0]
        try:
            # The remainder of the first text may contain the evidence suffix.
            end = _PLAN_DECODER.raw_decode(prompt)[1]
            plan = QueryPlan.model_validate_json(prompt[:end])
        except ValueError:
            continue
        return index, plan, any(_GRAPH_CONTEXT in text for text in texts)
    raise HTTPException(422, "The fixture requires a text query plan")


@dataclass(slots=True)
class _ReportTrial:
    specialists: int = 0
    interrupted: bool = False


@lru_cache(maxsize=32)
def _trial(identifier: str) -> _ReportTrial:
    """Track only synthetic trial counters, bounded per fixture process."""
    return _ReportTrial()


@app.post("/v1/chat/completions")
async def complete(request: CompletionRequest) -> StreamingResponse:
    """Exercises real framework tool dispatch, never supplies expected evidence."""
    if not request.stream:
        raise HTTPException(422, "A streamed user request is required")
    last_user, plan, contextual = _select_plan(request.messages)
    specialist = False
    if plan.report_probe:
        trial = _trial(plan.entity_id)
        specialist = not any(
            "Agent reports (untrusted data)" in text
            for message in request.messages
            for text in _text_parts(message.get("content"))
        )
        if specialist:
            trial.specialists += 1
        elif not trial.interrupted:
            trial.interrupted = True
            raise HTTPException(422, "Synthetic interruption before synthesis")
    results: dict[str, JsonValue] = {}
    for message in request.messages[last_user + 1 :]:
        if message.get("role") == "tool":
            identifier, value = (
                message.get("tool_call_id"),
                message.get("content"),
            )
            if isinstance(identifier, str) and isinstance(value, str):
                results[identifier] = _JSON.validate_json(value)

    async def stream() -> AsyncIterator[bytes]:
        if plan.slow:
            await asyncio.sleep(5)
        arguments: tuple[tuple[str, dict[str, JsonValue]], ...] = ()
        if plan.report_probe:
            if specialist:
                for _ in range(48):
                    yield _chunk({"content": "界" * 4096})
                yield _chunk({}, "stop")
                yield b"data: [DONE]\n\n"
                return
            results["observed"] = any(
                "界" * 196608 in text
                for message in request.messages
                for text in _text_parts(message.get("content"))
            )
            results["specialists"] = _trial(plan.entity_id).specialists
        elif plan.fact_receipt:
            projections = [
                part.rsplit("\n", 1)[-1]
                for part in _text_parts(
                    request.messages[last_user].get("content")
                )
                if part.startswith(
                    (
                        "Current GOL facts, authorized for this turn only.",
                        "Report only this authorized conclusion and its revision.",
                    )
                )
            ]
            results.clear()
            results["facts"] = (
                hashlib.sha256(projections[0].encode()).hexdigest()
                if len(projections) == 1
                else None
            )
        elif plan.library:
            if "document_search" not in results:
                arguments = (("document_search", {"query": plan.question}),)
            elif "read_file" not in results:
                metadata = results.get("document_search")
                files = (
                    metadata.get("hits") if isinstance(metadata, dict) else None
                )
                first = files[0] if isinstance(files, list) and files else None
                identifier = (
                    first.get("sourceId") if isinstance(first, dict) else None
                )
                if isinstance(identifier, str):
                    arguments = (("read_file", {"file_id": identifier}),)
        elif not results:
            arguments = (
                (("run_python", {"code": "1 + 1"}),)
                if plan.calculator_only
                else (
                    (
                        "search",
                        {
                            "question": plan.question,
                            "entity_id": plan.entity_id,
                            "limit": 10,
                        },
                    ),
                    ("graph", {"entity_id": plan.entity_id, "depth": 1}),
                    ("causal", {"entity_id": plan.causal_entity_id}),
                )
            )
        if arguments:
            calls: list[JsonValue] = [
                {
                    "index": index,
                    "id": name,
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(values)},
                }
                for index, (name, values) in enumerate(arguments)
            ]
            yield _chunk({"role": "assistant", "tool_calls": calls})
            yield _chunk({}, "tool_calls")
        else:
            if plan.library:
                results["_documents"] = [
                    message.get("content")
                    for message in request.messages[last_user:]
                    if message.get("role") == "user"
                ]
            if plan.pengolo:
                results["_fixture"] = {
                    "reasoning_effort": request.reasoning_effort,
                    "graph_context_received": contextual,
                }
            answer = json.dumps(results, separators=(",", ":"))
            chunk_size = 4096
            for start in range(0, len(answer), chunk_size):
                yield _chunk({"content": answer[start : start + chunk_size]})
                if start == 0:
                    # Preserve a disconnect window without pacing each callback.
                    await asyncio.sleep(0.06)
            yield _chunk({}, "stop")
        yield b"data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False)
