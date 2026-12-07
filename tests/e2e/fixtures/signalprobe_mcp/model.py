"""Use the advertised tool in one completion and forward its actual result."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, JsonValue, TypeAdapter
from signalprobe_contract import CALL_ID, MODEL_TOOL

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_JSON = TypeAdapter(JsonValue)


class Completion(BaseModel):
    messages: list[dict[str, JsonValue]] = Field(max_length=32)
    tools: list[dict[str, JsonValue]] = Field(
        default_factory=list, max_length=128
    )
    stream: bool = True


def _chunk(delta: dict[str, JsonValue], finish: str | None = None) -> bytes:
    payload = {
        "id": "signalprobe-model",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "signalprobe",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }
    return f"data: {json.dumps(payload)}\n\n".encode()


def _tool_reply(messages: list[dict[str, JsonValue]]) -> JsonValue:
    for message in reversed(messages):
        if message.get("role") == "user":
            break
        if (
            message.get("role") == "tool"
            and message.get("tool_call_id") == CALL_ID
        ):
            reply = message.get("content")
            if not isinstance(reply, str):
                raise HTTPException(422, "Expected one Signalprobe tool result")
            return _JSON.validate_json(reply)
    return None


def _advertised(tools: list[dict[str, JsonValue]]) -> bool:
    return any(
        isinstance(definition := tool.get("function"), dict)
        and definition.get("name") == MODEL_TOOL
        for tool in tools
    )


def _input_text(messages: list[dict[str, JsonValue]]) -> str:
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            texts = (content,)
        elif isinstance(content, list):
            texts = tuple(
                text
                for part in content
                if isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(text := part.get("text"), str)
            )
        else:
            texts = ()
        for text in texts:
            if text.startswith("Count exactly this text: "):
                return text.removeprefix("Count exactly this text: ")
        break
    raise HTTPException(
        422, "Expected a standalone synthetic Signalprobe observation"
    )


@app.post("/v1/chat/completions")
async def complete(request: Completion) -> StreamingResponse:
    """The controlled model never generates an expected tool result by itself."""
    if not request.stream:
        raise HTTPException(422, "A streamed completion is required")
    reply = _tool_reply(request.messages)
    arguments = None
    if reply is None:
        if not _advertised(request.tools):
            raise HTTPException(
                422, "Signalprobe is absent from the model's approved tools"
            )
        arguments = json.dumps({"text": _input_text(request.messages)})

    async def stream() -> AsyncIterator[bytes]:
        if arguments is None:
            yield _chunk({"content": json.dumps({"signalprobe": reply})})
            yield _chunk({}, "stop")
        else:
            yield _chunk(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": CALL_ID,
                            "type": "function",
                            "function": {
                                "name": MODEL_TOOL,
                                "arguments": arguments,
                            },
                        }
                    ],
                }
            )
            yield _chunk({}, "tool_calls")
        yield b"data: [DONE]\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000, access_log=False)
