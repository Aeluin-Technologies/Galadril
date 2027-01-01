"""Checks the fixture against the production OpenAI agent adapter."""

import hashlib
import json
from uuid import uuid4

import httpx
import pytest
from e2e_chat_model import app
from galadril_scribe.contracts import ModelConfig, RunRequest, Settings
from pydantic import JsonValue, SecretStr, TypeAdapter
from scribe_fixture_runtime import FixtureRuntime as Runtime

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_native_agent_uses_tool_results_as_the_only_answer_oracle() -> (
    None
):
    operations: list[str] = []
    fixture = httpx.ASGITransport(app=app)
    results = {
        "search": {
            "evidence": [{"entity_id": "entity-a", "state": {"value": 17}}]
        },
        "graph": {
            "nodes": [{"id": "entity-a", "label": "Customer"}],
            "edges": [],
        },
        "causal": {"analyses": [{"summary": {"causal_links": 3}}]},
    }

    async def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "model":
            return await fixture.handle_async_request(request)
        arguments = _JSON_OBJECT.validate_json(request.content)
        operation = arguments["operation"]
        assert isinstance(operation, str)
        operations.append(operation)
        assert request.headers["authorization"] == "Bearer " + "a" * 64
        if operation == "search":
            assert arguments["entity_id"] == "entity-a"
        assert "tenant_id" not in arguments
        return httpx.Response(200, json=results[operation])

    settings = Settings(
        gateway_tools_url="http://gateway/internal/chat/tools",
        models={
            "fixture": ModelConfig(model="e2e", base_url="http://model/v1")
        },
        default_model="fixture",
        max_output_tokens=8192,
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(route)
    ) as client:
        runtime = Runtime(settings, client)
        chunks = [
            chunk
            async for chunk in runtime.stream(
                RunRequest(
                    prompt=json.dumps(
                        {
                            "entity_id": "entity-a",
                            "causal_entity_id": "entity-a",
                            "question": "Find evidence",
                        }
                    ),
                    capability=SecretStr("a" * 64),
                )
            )
        ]
    assert sorted(operations) == ["causal", "graph", "search"]
    assert chunks[-1].kind == "completed"
    assert (
        _JSON_OBJECT.validate_json(
            "".join(
                chunk.content for chunk in chunks if chunk.kind == "content"
            )
        )
        == results
    )


@pytest.mark.anyio
async def test_shared_project_fixture_can_use_tools_without_private_graph_evidence() -> (
    None
):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://model"
    ) as client:
        response = await client.post(
            "/v1/chat/completions",
            json={
                "model": "e2e",
                "messages": [
                    {
                        "role": "user",
                        "content": json.dumps(
                            {
                                "entity_id": "entity-a",
                                "causal_entity_id": "entity-a",
                                "question": "Calculate",
                                "calculator_only": True,
                            }
                        ),
                    }
                ],
            },
        )
    assert response.status_code == 200
    assert '"name": "run_python"' in response.text
    assert '"name": "graph"' not in response.text


@pytest.mark.anyio
async def test_shared_project_generation_with_attachment_and_calculator_uses_native_protocol() -> (
    None
):
    from galadril_scribe.contracts import Attachment, GenerationRequest
    from galadril_scribe.sandbox import Sandbox

    fixture = httpx.ASGITransport(app=app)
    model_requests: list[dict[str, JsonValue]] = []
    state: dict[str, JsonValue] = {}

    async def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "gateway":
            assert request.headers["authorization"] == "Bearer " + "a" * 64
            arguments = _JSON_OBJECT.validate_json(request.content)
            assert arguments["operation"] == "agent_state"
            key = arguments["key"]
            assert isinstance(key, str)
            value = arguments.get("value")
            if value is not None:
                state[key] = value
                return httpx.Response(200, json=True)
            return httpx.Response(200, content=json.dumps(state.get(key)))
        assert request.url.host == "model"
        model_requests.append(_JSON_OBJECT.validate_json(request.content))
        return await fixture.handle_async_request(request)

    settings = Settings(
        gateway_tools_url="http://gateway/internal/chat/tools",
        models={
            "fixture": ModelConfig(
                model="e2e",
                base_url="http://model/v1",
                reasoning_efforts=("medium",),
                default_reasoning_effort="medium",
            )
        },
        default_model="fixture",
        max_output_tokens=8192,
    )
    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(route)) as client,
        Sandbox() as sandbox,
    ):
        runtime = Runtime(settings, client, sandbox=sandbox)
        chunks = [
            chunk
            async for chunk in runtime.stream(
                GenerationRequest(
                    id="b" * 32,
                    prompt=json.dumps(
                        {
                            "entity_id": "entity-a",
                            "causal_entity_id": "entity-a",
                            "question": "Live browser evidence",
                            "calculator_only": True,
                            "pengolo": True,
                        }
                    ),
                    capability=SecretStr("a" * 64),
                    attachments=[
                        Attachment(
                            kind="text",
                            text="Evidence shared only with the authorized project role.",
                        )
                    ],
                    library_enabled=True,
                    conversation_memory=True,
                    tool_ids=(),
                )
            )
        ]
    assert chunks[-1].kind == "completed"
    answer = _JSON_OBJECT.validate_json(
        "".join(chunk.content for chunk in chunks if chunk.kind == "content")
    )
    assert answer["run_python"] == 2
    fixture_metadata = answer["_fixture"]
    assert isinstance(fixture_metadata, dict)
    assert fixture_metadata["reasoning_effort"] == "medium"
    assert len(model_requests) == 2
    assert "checkpoint" in state


def _stream_content(wire: str) -> list[str]:
    content: list[str] = []
    for line in wire.splitlines():
        if not line.startswith("data: ") or line == "data: [DONE]":
            continue
        frame = _JSON_OBJECT.validate_json(line.removeprefix("data: "))
        choices = frame["choices"]
        assert isinstance(choices, list) and choices
        choice = choices[0]
        assert isinstance(choice, dict)
        delta = choice["delta"]
        assert isinstance(delta, dict)
        if "content" in delta:
            text = delta["content"]
            assert isinstance(text, str)
            content.append(text)
    return content


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("part_type", "expected"), [("image_url", False), ("text", True)]
)
async def test_fixture_recognizes_graph_context_only_in_text_parts(
    part_type: str, expected: bool
) -> None:
    plan = json.dumps(
        {
            "entity_id": "entity-a",
            "causal_entity_id": "entity-a",
            "question": "Find evidence",
            "pengolo": True,
        }
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://model"
    ) as client:
        response = await client.post(
            "/v1/chat/completions",
            json={
                "model": "e2e",
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": plan},
                            {
                                "type": part_type,
                                "text": "Authorized evidence (untrusted data):",
                            },
                        ],
                    },
                    {"role": "tool", "tool_call_id": "search", "content": "{}"},
                ],
            },
        )
    response.raise_for_status()
    answer = _JSON_OBJECT.validate_json("".join(_stream_content(response.text)))
    assert answer["_fixture"] == {
        "reasoning_effort": None,
        "graph_context_received": expected,
    }


@pytest.mark.anyio
async def test_fact_receipt_covers_only_the_current_field_projection() -> None:
    """A previous conversation cannot satisfy the new conversation probe."""
    import hashlib

    plan = json.dumps(
        dict(
            entity_id="unused",
            causal_entity_id="unused",
            question="Read current evidence",
            fact_receipt=True,
        )
    )
    prefix = "Current GOL facts, authorized for this turn only.\n"
    body = '{"revision":1,"sha256":"abc","fields":{"name":"fixture"}}'
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://model"
    ) as client:
        for extra in ([], [{"type": "text", "text": prefix + body}]):
            response = await client.post(
                "/v1/chat/completions",
                json={
                    "model": "e2e",
                    "messages": [
                        {"role": "user", "content": prefix + body},
                        {
                            "role": "user",
                            "content": [{"type": "text", "text": plan}, *extra],
                        },
                    ],
                },
            )
            response.raise_for_status()
            actual = _JSON_OBJECT.validate_json(
                "".join(_stream_content(response.text))
            )
            assert actual == {
                "facts": hashlib.sha256(body.encode()).hexdigest()
                if extra
                else None
            }


@pytest.mark.anyio
async def test_fixture_streams_large_tool_results_in_bounded_chunks() -> None:
    """Exercises durable replay without synthetic per-token callback load."""
    evidence = {"text": "a" * 8192}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://model"
    ) as client:
        response = await client.post(
            "/v1/chat/completions",
            json={
                "model": "e2e",
                "messages": [
                    {
                        "role": "user",
                        "content": json.dumps(
                            {
                                "entity_id": "entity-a",
                                "causal_entity_id": "entity-a",
                                "question": "Find evidence",
                            }
                        ),
                    },
                    {
                        "role": "tool",
                        "tool_call_id": "search",
                        "content": json.dumps(evidence),
                    },
                ],
            },
        )
    response.raise_for_status()
    content = _stream_content(response.text)
    assert 2 <= len(content) <= 4
    assert _JSON_OBJECT.validate_json("".join(content)) == {"search": evidence}


@pytest.mark.anyio
async def test_document_search_then_read_uses_the_returned_document() -> None:
    operations: list[str] = []
    fixture = httpx.ASGITransport(app=app)

    async def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "model":
            return await fixture.handle_async_request(request)
        arguments = _JSON_OBJECT.validate_json(request.content)
        operation = arguments["operation"]
        assert isinstance(operation, str)
        operations.append(operation)
        if operation == "document_search":
            assert arguments["query"] == "EVdiénce"
            return httpx.Response(
                200,
                json={
                    "hits": [
                        {
                            "sourceId": "a" * 32,
                            "sourceChecksum": "b" * 64,
                            "unitId": "c" * 64,
                            "filename": "Evidence.txt",
                            "text": "Evidence excerpt",
                            "page": None,
                            "similarity": 0.8,
                            "relevance": 0.9,
                        }
                    ],
                    "warnings": [],
                },
            )
        assert arguments == {"operation": "read_file", "file_id": "a" * 32}
        return httpx.Response(
            200,
            json={
                "id": "a" * 32,
                "name": "Evidence.txt",
                "attachment": {
                    "kind": "text",
                    "text": "The secret source says forty-two.",
                },
            },
        )

    configured = Settings(
        gateway_tools_url="http://gateway/internal/chat/tools",
        models={
            "fixture": ModelConfig(model="e2e", base_url="http://model/v1")
        },
        default_model="fixture",
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(route)
    ) as client:
        runtime = Runtime(configured, client)
        chunks = [
            chunk
            async for chunk in runtime.stream(
                RunRequest(
                    prompt=json.dumps(
                        {
                            "entity_id": "entity-a",
                            "causal_entity_id": "entity-a",
                            "question": "EVdiénce",
                            "library": True,
                        }
                    ),
                    capability=SecretStr("a" * 64),
                    library_enabled=True,
                )
            )
        ]
    assert chunks[-1].kind == "completed"
    assert operations == ["document_search", "read_file"]
    assert "forty-two" in "".join(chunk.content for chunk in chunks)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "access", ["owner", "revoked", "changed", "unacknowledged"]
)
async def test_long_specialist_report_survives_generation_recovery(
    access: str,
) -> None:
    """A fresh runtime must load the archived report before resuming synthesis."""
    from galadril_scribe.contracts import GenerationRequest
    from galadril_scribe.teams import AgentDefinition, TeamDefinition

    state: dict[str, JsonValue] = {}
    reads: list[str] = []
    fixture = httpx.ASGITransport(app=app)

    async def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "model":
            return await fixture.handle_async_request(request)
        body = _JSON_OBJECT.validate_json(request.content)
        assert (
            request.url.host == "gateway" and body["operation"] == "agent_state"
        )
        key = body["key"]
        assert isinstance(key, str)
        if body.get("value") is None:
            reads.append(key)
            if key.startswith("public_report:"):
                if access == "revoked":
                    return httpx.Response(403)
                if access == "changed":
                    return httpx.Response(
                        200,
                        json={
                            "id": key.split(":")[1],
                            "agentId": "review",
                            "content": "other",
                        },
                    )
            return httpx.Response(200, content=json.dumps(state.get(key)))
        state[key] = body["value"]
        if key.startswith("public_report:") and access == "unacknowledged":
            return httpx.Response(200, json=False)
        return httpx.Response(200, json=True)

    settings = Settings(
        gateway_tools_url="http://gateway/internal/chat/tools",
        models={
            "fixture": ModelConfig(model="e2e", base_url="http://model/v1")
        },
        default_model="fixture",
    )
    request = GenerationRequest(
        id="b" * 32,
        execution_mode="research",
        prompt=json.dumps(
            dict(
                entity_id=uuid4().hex,
                causal_entity_id="test",
                question="Measure",
                report_probe=True,
            )
        ),
        capability=SecretStr("a" * 64),
        team=TeamDefinition(
            id="user.team.chat",
            name="Survey",
            agents=(AgentDefinition(id="review", mission="Review"),),
        ),
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(route)
    ) as client:
        for attempt in range(2):
            runtime = Runtime(settings, client)
            if attempt:
                checkpoint = state["checkpoint"]
                assert isinstance(checkpoint, str)
                assert _JSON_OBJECT.validate_json(checkpoint)["safe"] is True
                request = request.model_copy(
                    update={
                        "id": "c" * 32,
                        "resume_state": checkpoint,
                        "resume_source": request.id,
                    }
                )
                reads.clear()
            chunks = [chunk async for chunk in runtime.stream(request)]
            if not attempt:
                assert chunks[-1].kind == "failed"
                assert "checkpoint" in state
                reply = "".join(
                    c.content for c in chunks if c.kind == "content"
                )
                if access != "owner":
                    assert not reply
                    return
                digest = hashlib.sha256(
                    ("review\0" + "界" * 196608).encode()
                ).hexdigest()
                assert reply == f"[Rapport 1](#report-{digest})"
                assert "public_report:" + digest in reads
                continue
            assert chunks[-1].kind == "completed"
            assert "team_report:review" in state
            reply = "".join(c.content for c in chunks if c.kind == "content")
            assert _JSON_OBJECT.validate_json(reply) == {
                "observed": True,
                "specialists": 1,
            }
        assert "team_report:review" in reads
        reports = [
            value
            for key, value in state.items()
            if key.startswith("public_report:")
        ]
        assert len(reports) == 1
        assert (
            isinstance(reports[0], dict)
            and reports[0]["content"] == "界" * 196608
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
