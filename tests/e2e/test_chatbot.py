"""Regressions for chatbot streaming and durable replay assertions."""

import asyncio
import json
from collections.abc import Mapping

import httpx
import pengolo
import pengolo_library
import pytest
from aiohttp import WSMsgType, test_utils, web
from assertions import require_json_object
from chatbot import (
    Generation,
    decode_generation,
    disconnect_after_first_content,
    replay_generation_events,
    require_denied_replay,
)
from clients import GatewayClient
from pengolo_library import execute_pengolo_mutation as pengolo_mutation


@pytest.mark.parametrize(
    ("status", "warned", "received", "accepted"),
    [
        ("completed", True, False, True),
        ("completed", False, False, False),
        ("completed", True, True, False),
        ("failed", True, False, False),
    ],
)
def test_private_graph_denial_requires_warning_and_no_model_evidence(
    status: str, warned: bool, received: bool, accepted: bool
) -> None:
    events = [
        {
            "kind": "content",
            "content": json.dumps(
                {
                    "_fixture": {"graph_context_received": received},
                }
            ),
        },
    ]
    if warned:
        events.append(
            {
                "kind": "activity",
                "content": json.dumps(
                    {
                        "type": "warning",
                        "source": "graph",
                    }
                ),
            }
        )
    page: dict[str, object] = {"status": status, "events": events}
    if accepted:
        assert pengolo.require_graph_unavailable(page) is True
    else:
        with pytest.raises(AssertionError):
            pengolo.require_graph_unavailable(page)


@pytest.mark.parametrize(
    ("status", "message", "accepted"),
    [
        (400, 'In field "reasoningEffort": Unknown field', True),
        (400, 'In field "modelAlias": Expected String', False),
        (503, 'In field "reasoningEffort": Unknown field', False),
    ],
)
def test_pengolo_input_denials_require_precise_graphql_validation(
    monkeypatch: pytest.MonkeyPatch, status: int, message: str, accepted: bool
) -> None:
    class ValidationGateway(GatewayClient):
        __slots__ = ()

        def __init__(self) -> None:
            pass

        async def request(
            self,
            token: str | None,
            query: str,
            variables: Mapping[str, object] | None = None,
            *,
            trace_id: str | None = None,
        ) -> httpx.Response:
            return httpx.Response(
                status, json={"errors": [{"message": message}]}
            )

    def fixture_token(actor: str) -> str:
        return "fixture-token"

    monkeypatch.setattr(pengolo, "authenticated_token", fixture_token)
    operation = pengolo.require_invalid_pengolo_input(
        ValidationGateway(),
        "sendPengolo",
        {"reasoningEffort": "high"},
        "reasoningEffort",
    )
    if accepted:
        asyncio.run(operation)
    else:
        with pytest.raises(AssertionError):
            asyncio.run(operation)


def test_pengolo_follows_backend_events_with_the_initiating_actor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class EventsGateway(GatewayClient):
        def __init__(self) -> None:
            pass

        async def execute(
            self,
            token: str,
            query: str,
            variables: Mapping[str, object] | None = None,
            *,
            trace_id: str | None = None,
        ) -> dict[str, object]:
            assert token == "token:shared-project-member"
            assert "pengoloEvents" in query
            assert variables == {
                "id": "member-generation",
                "after": 0,
                "temporary": False,
            }
            return {"pengoloEvents": {"status": "completed", "events": []}}

    def fixture_token(actor: str, *, tenant_id: str) -> str:
        assert tenant_id == pengolo.TENANT_ID
        return f"token:{actor}"

    monkeypatch.setattr(pengolo, "authenticated_token", fixture_token)
    assert asyncio.run(
        pengolo.completed_pengolo_generation(
            EventsGateway(), "member-generation", actor="shared-project-member"
        )
    ) == {"status": "completed", "events": []}


def test_pengolo_reads_past_a_full_page_to_the_terminal_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PagedGateway(GatewayClient):
        def __init__(self) -> None:
            self.cursors: list[object] = []
            self.tenant = pengolo.TENANT_ID

        async def execute(
            self,
            token: str,
            query: str,
            variables: Mapping[str, object] | None = None,
            *,
            trace_id: str | None = None,
        ) -> dict[str, object]:
            assert token == f"member-token:{self.tenant}"
            assert variables is not None
            after = variables.get("after", 0)
            assert isinstance(after, int)
            self.cursors.append(after)
            upper = min(after + 64, 130)
            return {
                "pengoloEvents": {
                    "status": "completed" if upper == 130 else "running",
                    "events": [
                        {"sequence": sequence}
                        for sequence in range(after + 1, upper + 1)
                    ],
                },
            }

    def fixture_token(actor: str, *, tenant_id: str = pengolo.TENANT_ID) -> str:
        assert actor == "member"
        return f"member-token:{tenant_id}"

    monkeypatch.setattr(pengolo, "authenticated_token", fixture_token)
    gateway = PagedGateway()
    page = asyncio.run(
        pengolo.completed_pengolo_generation(
            gateway, "generation", actor="member"
        )
    )
    assert page is not None
    assert page["events"] == [
        {"sequence": sequence} for sequence in range(1, 131)
    ]
    assert gateway.cursors == [0, 64, 128]
    gateway.tenant = "isolated_e2e_tenant"
    tail = asyncio.run(
        pengolo.read_pengolo_events(
            gateway,
            "generation",
            actor="member",
            tenant=gateway.tenant,
            after=127,
        )
    )
    assert tail["events"] == [{"sequence": i} for i in range(128, 131)]
    assert gateway.cursors[-1] == 127


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_pengolo_terminal_failure_aborts_polling(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    calls = 0

    async def events(
        gateway: GatewayClient,
        identifier: str,
        *,
        actor: str,
        temporary: bool = False,
    ) -> dict[str, object]:
        nonlocal calls
        calls += 1
        assert actor == pengolo.UPLOADER_ID
        assert temporary
        return {"status": status, "events": []}

    monkeypatch.setattr(pengolo, "read_pengolo_events", events)

    async def exercise() -> None:
        gateway = GatewayClient()
        try:
            with pytest.raises(
                pengolo.GenerationFailure,
                match=f"Pengolo generation {status} after 0 events",
            ):
                await pengolo.eventually(
                    lambda: pengolo.completed_pengolo_generation(
                        gateway, "generation", temporary=True
                    ),
                    timeout_seconds=1,
                    description="terminal generation",
                    abort_on=(pengolo.GenerationFailure,),
                )
            assert calls == 1
        finally:
            await gateway.close()

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("terminal_frame", "error"),
    [
        (
            {
                "type": "next",
                "id": "chat",
                "payload": {
                    "data": {
                        "ask": {
                            "kind": "CONTENT",
                            "messageId": "generation",
                            "responseMessageId": "response",
                            "content": "first fragment",
                        }
                    }
                },
            },
            None,
        ),
        (
            {
                "type": "next",
                "id": "unrelated",
                "payload": {
                    "data": {
                        "ask": {
                            "kind": "CONTENT",
                            "messageId": "generation",
                            "responseMessageId": "response",
                        }
                    }
                },
            },
            "Unexpected chat subscription",
        ),
        ({"type": "error", "id": "chat"}, "Unexpected chat frame"),
        ({"type": "complete", "id": "chat"}, "Unexpected chat frame"),
        (
            {"type": "next", "id": "chat", "payload": {"errors": ["failed"]}},
            "Chatbot failed",
        ),
    ],
)
def test_stream_handles_keepalive_without_hiding_subscription_failures(
    monkeypatch: pytest.MonkeyPatch,
    terminal_frame: dict[str, object],
    error: str | None,
) -> None:
    async def exercise() -> None:
        received: list[dict[str, object]] = []
        disconnected: asyncio.Future[WSMsgType] = (
            asyncio.get_running_loop().create_future()
        )

        async def stream(request: web.Request) -> web.WebSocketResponse:
            assert request.headers.get("Origin") == (
                f"{request.scheme}://{request.host}"
            )
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            received.append(
                require_json_object(await socket.receive_str(), "init")
            )
            await socket.send_json({"type": "connection_ack"})
            await socket.send_json({"type": "pong"})
            received.append(
                require_json_object(await socket.receive_str(), "subscribe")
            )
            await socket.send_json({"type": "ping"})
            received.append(
                require_json_object(await socket.receive_str(), "pong")
            )
            await socket.send_json({"type": "pong"})
            await socket.send_json(terminal_frame)
            closing = await socket.receive(timeout=5)
            disconnected.set_result(closing.type)
            await socket.close()
            return socket

        application = web.Application()
        application.router.add_get("/graphql", stream)
        async with test_utils.TestServer(application) as server:
            monkeypatch.setattr(
                "chatbot.GATEWAY_URL", str(server.make_url("/graphql"))
            )
            if error is None:
                generation = await disconnect_after_first_content(
                    "fixture-token",
                    "conversation",
                    {"question": "find evidence"},
                )
                assert generation == Generation(
                    "conversation", "generation", "response"
                )
            else:
                with pytest.raises(AssertionError, match=error):
                    await disconnect_after_first_content(
                        "fixture-token",
                        "conversation",
                        {"question": "find evidence"},
                    )
            assert (
                await asyncio.wait_for(disconnected, timeout=5)
                == WSMsgType.CLOSE
            )
        assert [frame.get("type") for frame in received] == [
            "connection_init",
            "subscribe",
            "pong",
        ]

    asyncio.run(asyncio.wait_for(exercise(), timeout=10))


def test_replay_waits_for_completion_and_decodes_ordered_fragments() -> None:
    first = {"sequence": 1, "kind": "content", "content": '{"answer":'}
    second = {"sequence": 2, "kind": "content", "content": '"évidence"}'}
    assert decode_generation([first, second]) is None
    assert decode_generation(
        [first, second, {"sequence": 3, "kind": "completed", "content": ""}]
    ) == {"answer": "évidence"}


@pytest.mark.parametrize(
    "events",
    [
        [{"sequence": True, "kind": "content", "content": "{}"}],
        [{"sequence": 1, "kind": [], "content": "{}"}],
        [
            {"sequence": 1, "kind": "content", "content": '{"secret":'},
            {"sequence": 2, "kind": "completed", "content": ""},
        ],
        [{"sequence": 1, "kind": "failed", "content": ""}],
        [{"sequence": 2, "kind": "content", "content": "{}"}],
        [
            {"sequence": 1, "kind": "content", "content": "{}"},
            {"sequence": 1, "kind": "completed", "content": ""},
        ],
        [
            {"sequence": 1, "kind": "completed", "content": "{}"},
            {"sequence": 2, "kind": "content", "content": "{}"},
        ],
    ],
)
def test_replay_rejects_failed_missing_duplicate_or_late_events(
    events: list[dict[str, object]],
) -> None:
    with pytest.raises(AssertionError):
        decode_generation(events)


@pytest.mark.parametrize(
    ("status", "path", "message", "data", "denied"),
    [
        (200, ["generationEvents"], "Authorization denied", None, True),
        (200, ["otherField"], "Authorization denied", None, False),
        (503, ["generationEvents"], "Authorization denied", None, False),
        (200, ["generationEvents"], "Database unavailable", None, False),
        (
            200,
            ["generationEvents"],
            "Authorization denied",
            {"event": "visible"},
            False,
        ),
    ],
)
def test_replay_denial_requires_the_expected_gateway_field_error(
    status: int, path: list[str], message: str, data: object, denied: bool
) -> None:
    body = json.dumps(
        {"data": data, "errors": [{"path": path, "message": message}]}
    ).encode()
    if denied:
        require_denied_replay(status, body, reasons=("Authorization denied",))
    else:
        with pytest.raises(AssertionError):
            require_denied_replay(
                status, body, reasons=("Authorization denied",)
            )


def test_replay_follows_all_bounded_pages() -> None:
    class PagedGateway(GatewayClient):
        def __init__(self) -> None:
            self.cursors: list[int] = []

        async def execute(
            self,
            token: str,
            query: str,
            variables: Mapping[str, object] | None = None,
            *,
            trace_id: str | None = None,
        ) -> dict[str, object]:
            assert variables is not None
            after = variables.get("after")
            assert isinstance(after, int)
            self.cursors.append(after)
            return {
                "generationEvents": [
                    {"sequence": index, "kind": "content", "content": ""}
                    for index in range(after + 1, min(after + 65, 132))
                ]
            }

    gateway = PagedGateway()
    events = asyncio.run(
        replay_generation_events(
            gateway,
            "token",
            Generation("conversation", "generation", "response"),
        )
    )
    assert len(events) == 131
    assert gateway.cursors == [0, 64, 128]


@pytest.mark.parametrize(
    ("response", "expected"),
    [(True, True), (False, False)],
)
@pytest.mark.parametrize(
    ("field", "input_type", "value"),
    [
        ("deletePengoloFile", "PengoloFileInput", {"id": "file-id"}),
        (
            "deletePengoloProject",
            "PengoloProjectDeletionInput",
            {"id": "project-id", "revision": 3},
        ),
    ],
)
def test_pengolo_mutation_preserves_boolean_acknowledgements(
    monkeypatch: pytest.MonkeyPatch,
    response: object,
    expected: bool,
    field: str,
    input_type: str,
    value: dict[str, object],
) -> None:
    class MutationGateway(GatewayClient):
        def __init__(self) -> None:
            pass

        async def execute(
            self,
            token: str,
            query: str,
            variables: Mapping[str, object] | None = None,
            *,
            trace_id: str | None = None,
        ) -> dict[str, object]:
            assert token == "fixture-token"
            assert f"{field}(input: $input)" in query
            assert f"{input_type}!" in query
            assert variables == {"input": value}
            return {field: response}

    def authenticated_token(actor: str, *, tenant_id: str) -> str:
        assert tenant_id == "isolated_e2e_tenant"
        assert actor == "fixture-uploader"
        return "fixture-token"

    monkeypatch.setattr(
        pengolo_library, "authenticated_token", authenticated_token
    )
    result = asyncio.run(
        pengolo_mutation(
            MutationGateway(),
            field,
            value,
            actor="fixture-uploader",
            tenant="isolated_e2e_tenant",
        )
    )
    assert result is expected


@pytest.mark.parametrize(
    "response", [True, False, 1, None, [], "true", "false"]
)
def test_pengolo_object_mutations_reject_scalar_responses(
    monkeypatch: pytest.MonkeyPatch, response: object
) -> None:
    class MutationGateway(GatewayClient):
        def __init__(self) -> None:
            pass

        async def execute(
            self,
            token: str,
            query: str,
            variables: Mapping[str, object] | None = None,
            *,
            trace_id: str | None = None,
        ) -> dict[str, object]:
            return {"finishPengoloUpload": response}

    def authenticated_token(actor: str, *, tenant_id: str) -> str:
        assert tenant_id == "debug_tenant"
        return "fixture-token"

    monkeypatch.setattr(
        pengolo_library, "authenticated_token", authenticated_token
    )
    with pytest.raises(AssertionError, match="must be an object"):
        asyncio.run(
            pengolo_library.execute_pengolo_object_mutation(
                MutationGateway(), "finishPengoloUpload", {"id": "file-id"}
            )
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
