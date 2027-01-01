"""Contracts for deterministic E2E orchestration helpers."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import shlex
import signal
import sqlite3
import ssl
import sys
import tarfile
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager, closing, nullcontext
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Literal, cast
from uuid import NAMESPACE_URL, uuid4, uuid5

import authentication as e2e_authentication
import clients as e2e_clients
import environment as e2e_environment
import httpx
import orjson
import pipeline_causal as e2e_pipeline_causal
import pipeline_ingestion as e2e_pipeline_ingestion
import pytest
from assertions import (
    complete_tempo_trace,
    eventually,
    require_mapping,
    require_sequence,
    require_tempo_ray_spans,
    tempo_service_names,
)
from clients import (
    VISION_RUNTIME_READY_TIMEOUT_SECONDS,
    lineage_statuses_complete,
    require_pipeline_execution_not_failed,
    statuses_by_step,
)
from environment import (
    PIPELINE_LIFECYCLE_TIMEOUT_SECONDS,
    CommandFailure,
    ComposeEnvironment,
    configuration_archive,
    image_loader_command,
    pipeline_environment,
    runfile,
)
from galadril_pipeline.config import StepType
from galadril_pipeline.events import (
    EventStatus,
    Failure,
    ResourceClass,
    StepResult,
)
from galadril_pipeline.telemetry_contract import (
    SPAN_VISION_STEP_DISPATCH,
    SPAN_VISION_STEP_EXECUTE,
    ErrorCode,
    VisionPhase,
)
from pipeline_measurements import Measurement, capture
from pydantic import JsonValue, TypeAdapter
from vision_cpu_fixture import VisionCpuMode, vision_cpu_configuration

E2E_COMPOSE = Path(__file__).parent / "environment" / "compose.yaml"
E2E_CONNECTORS = Path(__file__).parent / "fixtures" / "connectors.yaml"
E2E_OTEL_COLLECTOR = Path(__file__).parent / "fixtures" / "otel-collector.yaml"
_JSON = TypeAdapter(JsonValue)


def _json_object(raw: bytes | str, label: str) -> dict[str, object]:
    """Parse a fixture payload before asserting its named fields."""
    return require_mapping(_JSON.validate_json(raw), label)


@asynccontextmanager
async def _gateway_client(
    monkeypatch: pytest.MonkeyPatch,
    respond: Callable[[httpx.Request], httpx.Response],
) -> AsyncGenerator[e2e_clients.GatewayClient]:
    """Exercise the real Gateway client against an in-process HTTP transport."""
    client_type = httpx.AsyncClient
    tls = ssl.create_default_context()

    def fake_tls_context() -> ssl.SSLContext:
        return tls

    def client(
        *,
        timeout: float,
        verify: ssl.SSLContext | bool = True,
        limits: httpx.Limits | None = None,
    ) -> httpx.AsyncClient:
        return client_type(
            timeout=timeout,
            verify=verify,
            limits=limits or httpx.Limits(),
            transport=httpx.MockTransport(respond),
        )

    with monkeypatch.context() as context:
        context.setattr(e2e_clients, "gateway_tls_context", fake_tls_context)
        context.setattr(e2e_clients.httpx, "AsyncClient", client)
        gateway = e2e_clients.GatewayClient()
        try:
            yield gateway
        finally:
            await gateway.close()


def test_fixture_clearance_grant_is_public_and_preserves_existing_clearance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fixture authority must keep tenant scope and existing classifications."""
    statements: list[tuple[str, tuple[object, ...]]] = []

    class Connection:
        async def __aenter__(self) -> Connection:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> None:
            statements.append((" ".join(query.split()), parameters))

    async def connect(dsn: str) -> Connection:
        assert dsn == e2e_clients.POSTGRES_DSN
        return Connection()

    monkeypatch.setattr(e2e_clients.psycopg.AsyncConnection, "connect", connect)
    asyncio.run(e2e_clients.seed_public_clearances("sales-a", "sales-b"))

    ((query, parameters),) = statements
    assert parameters == (e2e_clients.TENANT_ID, ["sales-a", "sales-b"])
    assert "INSERT INTO iam_ifc_clearances" in query
    assert "0, ARRAY[]::TEXT[]" in query
    assert query.endswith("ON CONFLICT (tenant_id, user_id) DO NOTHING")


def test_pipeline_probe_rejects_a_malformed_outbox_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only a PostgreSQL integer zero proves that the outbox is drained."""
    correlation_id = str(uuid4())

    class Cursor:
        def __init__(self, query: str) -> None:
            self.query = query

        async def fetchone(self) -> tuple[object, ...]:
            if "authz_outbox" in self.query:
                return (0.25,)
            assert "JOIN eskg_events" in self.query
            assert "event.event_id = state.event_id" in self.query
            assert "event.tenant_id = state.tenant_id" in self.query
            assert "event.event_time = state.event_time" in self.query
            assert "state.state_type = 'E2E_OBSERVATION'" in self.query
            return ("entity", {"label": "example"})

        async def fetchall(self) -> list[tuple[str, str, str, None]]:
            return [
                (step, "completed", correlation_id, None)
                for step in ("infer", "resolve", "sink")
            ]

    class Connection:
        async def __aenter__(self) -> Connection:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def execute(
            self, query: str, _parameters: tuple[str, ...]
        ) -> Cursor:
            return Cursor(query)

    async def connect(_dsn: str) -> Connection:
        return Connection()

    monkeypatch.setattr(e2e_clients.psycopg.AsyncConnection, "connect", connect)
    with pytest.raises(
        AssertionError, match="PostgreSQL count must be an integer"
    ):
        asyncio.run(e2e_clients.read_pipeline_state())


@pytest.mark.parametrize(
    ("rows", "ready"),
    [
        ([], False),
        ([("sink", "completed", None, False)], False),
        ([("sink", "completed", None, True)], True),
        ([("infer", "failed", "effect denied", False)], None),
    ],
)
def test_causal_upload_requires_its_own_sink_and_drained_grants(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[tuple[str, str, str | None, bool]],
    ready: bool | None,
) -> None:
    key = f"{e2e_clients.TENANT_ID}/raw/default/nonce/e2e-record-18.txt"

    class Connection:
        async def __aenter__(self) -> Connection:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def execute(
            self, query: str, parameters: tuple[str, ...]
        ) -> Connection:
            assert "authz_outbox" in query
            assert "storage_path" in query
            assert f"s3://lake/{key}" in parameters
            return self

        async def fetchall(self) -> list[tuple[str, str, str | None, bool]]:
            return rows

    async def connect(_dsn: str) -> Connection:
        return Connection()

    monkeypatch.setattr(e2e_clients.psycopg.AsyncConnection, "connect", connect)
    if ready is None:
        with pytest.raises(e2e_clients.PipelineExecutionError, match="infer"):
            asyncio.run(e2e_clients.causal_upload_committed(key))
    else:
        assert asyncio.run(e2e_clients.causal_upload_committed(key)) is ready


@pytest.mark.parametrize("status", [200, 404, 403])
def test_s3_probe_distinguishes_absence_from_denial(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    """Close the SDK client on every path and propagate non-404 failures."""
    calls: list[str] = []
    key = f"{e2e_clients.TENANT_ID}/raw/default/nonce/source.txt"

    class Client:
        async def __aenter__(self) -> Client:
            calls.append("open")
            return self

        async def __aexit__(self, *_: object) -> None:
            calls.append("close")

        async def head_object(
            self, *, Bucket: str, Key: str
        ) -> dict[str, dict[str, str]]:
            assert (Bucket, Key) == ("lake", key)
            calls.append("head")
            if status != 200:
                headers: dict[str, str] = {}
                raise e2e_clients.ClientError(
                    {
                        "Error": {"Code": str(status), "Message": "fixture"},
                        "ResponseMetadata": {
                            "HTTPStatusCode": status,
                            "RequestId": "fixture",
                            "HostId": "fixture",
                            "HTTPHeaders": headers,
                            "RetryAttempts": 0,
                        },
                    },
                    "HeadObject",
                )
            return {"Metadata": {"tenant-id": e2e_clients.TENANT_ID}}

        async def get_object_tagging(
            self, *, Bucket: str, Key: str
        ) -> dict[str, list[dict[str, str]]]:
            assert (Bucket, Key) == ("lake", key)
            calls.append("tags")
            return {"TagSet": [{"Key": "source", "Value": "fixture"}]}

    class Session:
        def client(self, service: str, **_configuration: object) -> Client:
            assert service == "s3"
            return Client()

    monkeypatch.setattr(e2e_clients.aioboto3, "Session", Session)
    if status == 403:
        with pytest.raises(e2e_clients.ClientError):
            asyncio.run(e2e_clients.read_s3_object(key))
    else:
        result = asyncio.run(e2e_clients.read_s3_object(key))
        if status == 200:
            assert result == e2e_clients.S3ObjectEvidence(
                metadata={"tenant-id": e2e_clients.TENANT_ID},
                tags={"source": "fixture"},
            )
        else:
            assert result is None

    assert calls == (
        ["open", "head", "tags", "close"]
        if status == 200
        else ["open", "head", "close"]
    )


def test_tempo_decode_error_does_not_log_trace_contents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep the decoding error without echoing private span attributes."""
    client_type = httpx.AsyncClient

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=b'{"privateMarker":"unclosed trace content'
        )

    def client(*, timeout: float) -> httpx.AsyncClient:
        return client_type(
            timeout=timeout, transport=httpx.MockTransport(respond)
        )

    monkeypatch.setattr(e2e_clients.httpx, "AsyncClient", client)
    with pytest.raises(ValueError) as error:
        asyncio.run(e2e_clients.read_tempo_trace("fixture-trace"))
    assert "privateMarker" not in str(error.value)


def test_causal_dispatch_continues_the_completed_sink_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The causal command must carry the same admitted input as its parent."""
    source_key = f"{e2e_clients.TENANT_ID}/raw/default/nonce/source.txt"
    record: dict[str, JsonValue] = {"storage_path": f"s3://lake/{source_key}"}
    result = StepResult(
        correlation_id=uuid4(),
        tenant_id=e2e_clients.TENANT_ID,
        pipeline=f"{e2e_clients.TENANT_ID}/{e2e_clients.PIPELINE_ID}/revision",
        step="sink",
        step_type=StepType.SINK,
        resource_class=ResourceClass.CPU,
        admission="original-gol-admission",
        command_id=uuid4(),
        status=EventStatus.COMPLETED,
        duration_seconds=0.1,
        output={"record": record},
    )

    class Connection:
        async def __aenter__(self) -> Connection:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def execute(self, *_: object) -> Connection:
            return self

        async def fetchall(self) -> list[tuple[object, ...]]:
            return [
                (
                    result.pipeline,
                    result.model_dump(mode="json"),
                    result.correlation_id,
                    "signed-source-lineage",
                )
            ]

    async def connect(*_: object) -> Connection:
        return Connection()

    published: list[e2e_clients.PipelineCommand] = []
    completed: list[bool] = []

    async def authorize(
        phase: str, body: Mapping[str, object]
    ) -> Mapping[str, object]:
        assert body["sourceObjectId"] == f"raw:{source_key}"
        assert body["pipelineRevisionId"] == "revision"
        assert body["blockId"] == "causal"
        if "lineage" in body:
            assert body["lineage"] == "signed-source-lineage"
            command = uuid5(result.correlation_id, "e2e:causal")
            assert body["commandId"] == str(uuid5(command, "dispatch"))
            assert body["commandId"] != str(command)
            return {"admission": "renewed"}
        assert body["admission"] == "renewed"
        if phase == "runtime":
            return {"contextId": "ctx", "generationId": "gen"}
        if "effects" in body:
            (effect,) = require_sequence(body["effects"], "effects")
            assert require_mapping(effect, "transfer")["handoff"] == {
                "blockId": "causal",
                "commandId": str(uuid5(result.correlation_id, "e2e:causal")),
            }
            return {
                "allowed": True,
                "permit": "held",
                "receipts": ["signed-command"],
            }
        assert body["completion"] == "held"
        assert published and body["succeeded"] is True
        completed.append(True)
        return {"allowed": True}

    def publish(command: e2e_clients.PipelineCommand, _trace_id: str) -> None:
        published.append(command)

    monkeypatch.setattr(e2e_clients.psycopg.AsyncConnection, "connect", connect)
    monkeypatch.setattr(e2e_clients, "_publish_causal_command", publish)
    asyncio.run(
        e2e_clients.publish_causal_command(
            "entity_one",
            source_key=source_key,
            trace_id="trace",
            authorize=authorize,
        )
    )

    (command,) = published
    assert command.causation_id == result.event_id
    assert command.admission is None
    assert command.lineage == "signed-command"
    assert completed == [True]
    assert command.payload == {"target": "entity:entity_one", "record": record}


def _authentication_response(
    headers: dict[str, str], *, path: str = "/auth/start", status: int = 200
) -> httpx.Response:
    return httpx.Response(
        status,
        headers=headers,
        request=httpx.Request("GET", "https://dashboard.invalid" + path),
    )


def test_authentication_budget_merges_only_current_authentication_windows() -> (
    None
):
    """Out-of-order responses cannot replenish a shared source-IP budget."""
    budget = e2e_authentication.AuthenticationRateBudget()

    async def observe(
        reset: str, remaining: str, path: str = "/auth/start"
    ) -> None:
        await budget.observe(
            _authentication_response(
                {
                    "X-RateLimit-Reset": reset,
                    "X-RateLimit-Remaining": remaining,
                },
                path=path,
            )
        )

    async def exercise() -> None:
        await observe("2000", "24")
        await observe("2000", "40")
        assert budget.remaining_requests == 24
        await observe("2000", "10")
        await observe("1000", "0")
        assert budget.reset_at_ms == 2000
        assert budget.remaining_requests == 10
        await observe("3000", "49")
        assert budget.reset_at_ms == 3000
        assert budget.remaining_requests == 49
        await observe("4000", "0", "/login")
        assert budget.reset_at_ms == 3000
        assert budget.remaining_requests == 49

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "headers",
    (
        {},
        {"X-RateLimit-Reset": "3000"},
        {"X-RateLimit-Remaining": "0"},
        {"X-RateLimit-Reset": "invalid", "X-RateLimit-Remaining": "0"},
        {"X-RateLimit-Reset": "3000", "X-RateLimit-Remaining": "NaN"},
        {"X-RateLimit-Reset": "3000", "X-RateLimit-Remaining": "-1"},
        {"X-RateLimit-Reset": "-1", "X-RateLimit-Remaining": "0"},
        {"X-RateLimit-Reset": "3000", "X-RateLimit-Remaining": "1.5"},
    ),
)
def test_authentication_budget_keeps_valid_state_on_missing_or_invalid_headers(
    headers: dict[str, str],
) -> None:
    budget = e2e_authentication.AuthenticationRateBudget()

    async def exercise() -> None:
        await budget.observe(
            _authentication_response(
                {
                    "X-RateLimit-Reset": "2000",
                    "X-RateLimit-Remaining": "12",
                }
            )
        )
        await budget.observe(_authentication_response(headers))

    asyncio.run(exercise())
    assert budget.reset_at_ms == 2000
    assert budget.remaining_requests == 12


@pytest.mark.parametrize(
    "remaining,reset,now,expected",
    (
        (30, 61000, 1.0, []),
        (29, 61000, 1.0, [60.1]),
        (0, 2000, 1.0, [1.1]),
        (0, 1000, 2.0, []),
    ),
)
def test_authentication_budget_reserves_a_complete_login_before_sending_requests(
    remaining: int,
    reset: int,
    now: float,
    expected: list[float],
) -> None:
    budget = e2e_authentication.AuthenticationRateBudget()
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    async def exercise() -> None:
        await budget.observe(
            _authentication_response(
                {
                    "X-RateLimit-Reset": str(reset),
                    "X-RateLimit-Remaining": str(remaining),
                }
            )
        )
        await budget.reserve(clock=lambda: now, sleep=sleep)

    asyncio.run(exercise())
    assert sleeps == pytest.approx(expected)
    assert budget.remaining_requests == (30 if remaining == 30 else None)


def test_authentication_budget_rejects_an_unbounded_server_reset_deadline() -> (
    None
):
    budget = e2e_authentication.AuthenticationRateBudget()
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    async def exercise() -> None:
        await budget.observe(
            _authentication_response(
                {
                    "X-RateLimit-Reset": "61001",
                    "X-RateLimit-Remaining": "0",
                }
            )
        )
        with pytest.raises(AssertionError, match="rate limit reset"):
            await budget.reserve(clock=lambda: 1.0, sleep=sleep)

    asyncio.run(exercise())
    assert sleeps == []
    assert budget.remaining_requests == 0


@pytest.mark.parametrize(
    "throttled,expired", [(False, False), (True, False), (False, True)]
)
def test_authentication_login_observes_every_auth_response_and_never_retries_429(
    monkeypatch: pytest.MonkeyPatch,
    throttled: bool,
    expired: bool,
) -> None:
    """The transport hook accounts for the final session check as well as redirects."""
    requests: list[str] = []
    claims = {
        "sub": "actor",
        "tenant_id": "tenant",
        "token_use": "access",
        "acr": "urn:galadril:webauthn:uv",
        "mfa_generation": 0,
        "iss": "https://aeluin.gravitalia.com",
        "aud": "galadril",
        "exp": 2_000_000_000,
    }
    token = (
        "header."
        + base64.urlsafe_b64encode(json.dumps(claims).encode())
        .decode()
        .rstrip("=")
        + ".signature"
    )

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        headers = {
            "X-RateLimit-Reset": "1000",
            "X-RateLimit-Remaining": str(50 - len(requests)),
        }
        if throttled:
            return httpx.Response(429, headers=headers)
        if request.url.path == "/auth/start":
            assert (
                request.extensions.get("timeout") == httpx.Timeout(10).as_dict()
            )
            return httpx.Response(
                303, headers={**headers, "Location": "/auth/callback?code=once"}
            )
        if request.url.path == "/auth/callback":
            assert (
                request.extensions.get("timeout")
                == httpx.Timeout(10, read=15).as_dict()
            )
            if expired:
                raise httpx.ReadTimeout("upstream stalled", request=request)
            headers.update(
                {
                    "Location": "/",
                    "Set-Cookie": f"__Host-galadril-token={token}; Secure; Path=/",
                }
            )
            return httpx.Response(303, headers=headers)
        assert request.url.path == "/auth/session"
        return httpx.Response(200, headers=headers)

    original_client = httpx.AsyncClient

    def client(
        *,
        verify: ssl.SSLContext,
        timeout: float,
        event_hooks: dict[
            str, list[Callable[[httpx.Response], Awaitable[None]]]
        ],
    ) -> httpx.AsyncClient:
        return original_client(
            verify=verify,
            timeout=timeout,
            event_hooks=event_hooks,
            transport=httpx.MockTransport(respond),
        )

    async def private(
        _url: str, _body: Mapping[str, object] | None, _method: str
    ) -> dict[str, object]:
        raise AssertionError("Unexpected private provisioning")

    async def provision(
        _session: e2e_authentication.AuthenticationSessions,
        _user: str,
        _tenant: str,
    ) -> tuple[str, str]:
        return "actor@example.invalid", "test-password"

    monkeypatch.setattr(e2e_authentication.httpx, "AsyncClient", client)
    monkeypatch.setattr(
        e2e_authentication.AuthenticationSessions, "provision", provision
    )
    session = e2e_authentication.AuthenticationSessions(
        private,
        "https://dashboard.invalid",
        "unused",
        ssl.create_default_context(),
    )

    async def exercise() -> None:
        if throttled:
            with pytest.raises(AssertionError, match="HTTP 429"):
                await session.login("actor", "tenant")
        elif expired:
            with pytest.raises(httpx.ReadTimeout) as timeout:
                await session.login("actor", "tenant")
            assert timeout.value.__notes__ == [
                "Authentication redirect timed out at /auth/callback"
            ]
        else:
            login = await session.login("actor", "tenant")
            assert login.token == token

    asyncio.run(exercise())
    expected = ["/auth/start"]
    if not throttled:
        expected.append("/auth/callback")
        if not expired:
            expected.append("/auth/session")
    assert requests == expected
    assert session.rate_budget.remaining_requests == 50 - (
        len(requests) - int(expired)
    )


def test_pipeline_fixture_retains_the_production_hydra_contract() -> None:
    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as archive:
        config = archive.extractfile("proxy/envoy.yaml")
        assert config is not None
        source = config.read().decode()
        assert "remote_jwks:" in source
        assert "issuer: https://aeluin.gravitalia.com" in source
        assert "local_jwks:" not in source


@pytest.mark.parametrize(
    "errors,status,accepted",
    (
        (
            [
                {
                    "message": "Wording can change",
                    "extensions": {"code": "FORBIDDEN"},
                    "path": ["administration", "createRole"],
                }
            ],
            200,
            True,
        ),
        ([{"message": "Authorization denied"}], 200, False),
        (
            [
                {
                    "extensions": {"code": "INTERNAL_ERROR"},
                    "path": ["administration", "createRole"],
                }
            ],
            200,
            False,
        ),
        (
            [
                {
                    "extensions": {"code": "FORBIDDEN"},
                    "path": ["administration", "createUser"],
                }
            ],
            200,
            False,
        ),
        (
            [
                {
                    "extensions": {"code": "FORBIDDEN"},
                    "path": ["administration", "createRole"],
                }
            ],
            503,
            False,
        ),
        (
            [
                {
                    "extensions": {"code": "FORBIDDEN"},
                    "path": ["administration", "createRole"],
                }
            ],
            401,
            False,
        ),
        (
            [
                {
                    "extensions": {"code": "FORBIDDEN"},
                    "path": ["administration", "createRole"],
                },
                {
                    "extensions": {"code": "INTERNAL_ERROR"},
                    "path": ["administration", "createRole"],
                },
            ],
            200,
            False,
        ),
        ([], 200, False),
        (["FORBIDDEN"], 200, False),
    ),
)
def test_graphql_forbidden_requires_public_code_exact_path_and_successful_transport(
    errors: list[object],
    status: int,
    accepted: bool,
) -> None:
    """An outage, unrelated field failure or legacy text cannot prove access denial."""

    def check() -> None:
        error = e2e_clients.GraphQLOperationError(errors, status)
        assert isinstance(error, AssertionError)
        error.require_forbidden(("administration", "createRole"))

    if accepted:
        check()
    else:
        with pytest.raises(AssertionError):
            check()


@pytest.mark.parametrize("code", ("REQUEST_FAILED", "DESTINATION_UNAVAILABLE"))
def test_search_rejection_requires_an_empty_field_and_scoped_error(
    code: str,
) -> None:
    error = {
        "path": ["documentSearch"],
        "extensions": {"code": code},
    }
    e2e_clients.GraphQLOperationError([error], 200).require_search_rejection()
    for failure in (
        e2e_clients.GraphQLOperationError([error], 503),
        e2e_clients.GraphQLOperationError([error], 200, partial_data=True),
        e2e_clients.GraphQLOperationError([{**error, "path": ["upload"]}], 200),
        e2e_clients.GraphQLOperationError(
            [
                {
                    "path": ["documentSearch"],
                    "extensions": {"code": "UPLOAD_UNAVAILABLE"},
                }
            ],
            200,
        ),
        e2e_clients.GraphQLOperationError([error, error], 200),
    ):
        with pytest.raises(AssertionError):
            failure.require_search_rejection()


@pytest.mark.parametrize("status", (200, 503))
def test_gateway_client_preserves_structured_graphql_error_contract(
    monkeypatch: pytest.MonkeyPatch,
    status: int,
) -> None:
    errors = [
        {
            "message": "Safe public message",
            "extensions": {"code": "FORBIDDEN"},
            "path": ["administration", "createRole"],
        }
    ]

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"data": None, "errors": errors})

    async def exercise() -> None:
        async with _gateway_client(monkeypatch, respond) as gateway:
            with pytest.raises(e2e_clients.GraphQLOperationError) as denied:
                await gateway.execute(
                    "fixture-token",
                    'mutation { administration { createRole(roleName: "role") } }',
                )
            assert "GraphQL operation failed" in str(denied.value)
            assert "Safe public message" in str(denied.value)
            if status == 200:
                denied.value.require_forbidden(("administration", "createRole"))
            else:
                with pytest.raises(AssertionError):
                    denied.value.require_forbidden(
                        ("administration", "createRole")
                    )

    asyncio.run(exercise())


def test_orchestration_uses_the_declared_compose_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevents remote executor versions from changing the deployment graph."""
    commands: list[tuple[str, ...]] = []

    async def record_run(command: Sequence[str], **_kwargs: object) -> str:
        commands.append(tuple(command))
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    asyncio.run(ComposeEnvironment().close())
    assert commands
    executable = Path(commands[0][0])
    assert executable == runfile("infrastructure/docker/docker-compose")
    assert executable.name == "docker-compose" and executable.is_file()


def test_proxy_volume_contains_its_own_server_credentials() -> None:
    """Avoids overlapping mounts and keeps private keys out of app volumes."""
    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as archive:
        for directory in ("identity", "public"):
            for filename in ("cert.pem", "key.pem", "ca.pem"):
                credential = archive.getmember(f"proxy/{directory}/{filename}")
                assert credential.isfile()
                assert credential.mode == 0o444
        assert not any(
            name.endswith("key.pem")
            and not name.startswith(("proxy/", "hydra/"))
            for name in archive.getnames()
        )


def test_application_ports_are_published_only_by_proxies() -> None:
    """Rejects Docker's incompatible port publishing and shared network mode."""
    source = E2E_COMPOSE.read_text()
    for name in ("gateway", "registry", "intake", "scribe"):
        block = re.split(
            r"\n  [^ ]", source.split(f"\n  {name}:\n", 1)[1], maxsplit=1
        )[0]
        assert "ports:" not in block
        assert "network_mode: service:api-proxy" in block
    runtime = source.split("\nx-vision-runtime: &vision-runtime\n", 1)[1].split(
        "\nservices:\n", 1
    )[0]
    assert "ports:" not in runtime
    assert "network_mode: service:api-proxy" in runtime
    for name in (
        "vision-cpu-ingress",
        "vision-cpu-worker",
        "vision-cpu-command-worker",
        "vision-cpu-causal-worker",
    ):
        block = re.split(
            r"\n  [^ ]", source.split(f"\n  {name}:\n", 1)[1], maxsplit=1
        )[0]
        assert "<<: *vision-runtime" in block
        assert "ports:" not in block


def test_e2e_inherits_the_shipped_compose_services() -> None:
    source = E2E_COMPOSE.read_text()
    for name in (
        "gateway",
        "registry",
        "intake",
        "scribe",
        "mcp",
        "api-proxy",
        "tempo",
    ):
        block = re.split(
            r"\n  [^ ]", source.split(f"\n  {name}:\n", 1)[1], maxsplit=1
        )[0]
        assert "extends:" in block
    assert "\n  vision:\n" not in source
    assert "local/galadril-vision:e2e" not in source
    assert "image: local/galadril-vision-native-ingress:e2e" in source
    assert "image: local/galadril-vision-native-local-fixture:e2e" in source


def test_e2e_runs_workspace_tools_through_the_real_mcp_without_a_native_fallback() -> (
    None
):
    source = E2E_COMPOSE.read_text()
    assert "image: local/galadril-mcp:e2e" in source
    assert "SCRIBE_WORKSPACE_MCP_URL: !reset" not in source
    assert "mcp:\n        condition: service_started" in source


def test_e2e_target_reserves_sufficient_remote_resources_and_time() -> None:
    """Keeps Docker, Ray, and infrastructure viable on remote executors."""
    build = runfile("tests/e2e/BUILD.bazel").read_text(encoding="utf-8")
    testing = runfile("build/testing.bzl").read_text(encoding="utf-8")

    macro = runfile("tests/e2e/pipeline_test.bzl").read_text(encoding="utf-8")
    lifecycle = re.search(
        r'pipeline_e2e_test\(\s*name = "pipeline_lifecycle_test",(?P<attributes>.*?)\n\)',
        build,
        re.DOTALL,
    )
    assert lifecycle is not None
    assert "vision = True" in lifecycle.group("attributes")
    assert 'timeout = "eternal"' in macro
    assert "exec_properties = DOCKER_E2E_TEST_EXEC_PROPERTIES," in macro
    assert '"test.EstimatedComputeUnits": "6"' in testing
    empirical_timeout = e2e_environment.EMPIRICAL_STATE_TIMEOUT_SECONDS
    assert empirical_timeout >= 2 * 60 * 60
    assert PIPELINE_LIFECYCLE_TIMEOUT_SECONDS >= 2 * empirical_timeout + 3600

    configuration = runfile(".bazelrc").read_text(encoding="utf-8")
    timeout = re.search(
        r"^test:ci --test_timeout=-1,-1,-1,(\d+)$", configuration, re.MULTILINE
    )
    assert timeout is not None
    assert int(timeout.group(1)) >= PIPELINE_LIFECYCLE_TIMEOUT_SECONDS + 900


def test_vision_runtime_gets_a_cold_start_budget() -> None:
    """Allows embedded Ray to register and import its actors once."""
    assert VISION_RUNTIME_READY_TIMEOUT_SECONDS == 300.0


def test_ci_requires_remote_builds_tests_and_coverage() -> None:
    """Keep wheel builds, tests and LCOV aggregation on BuildBuddy."""
    configuration = runfile(".bazelrc").read_text(encoding="utf-8")
    directives = {
        line.strip()
        for line in configuration.splitlines()
        if line.startswith(("build:ci", "test:ci", "coverage:ci"))
    }
    required = {
        "build:ci --config=remote",
        "build:ci --spawn_strategy=remote",
        "build:ci --strategy=TestRunner=remote",
        "build:ci --noremote_local_fallback",
        "coverage:ci --strategy=CoverageReport=remote",
        "coverage:ci --noexperimental_split_coverage_postprocessing",
        "coverage:ci --experimental_fetch_all_coverage_outputs",
    }
    assert required <= directives
    assert (
        "coverage:ci --experimental_split_coverage_postprocessing"
        not in directives
    )
    assert not any(line.endswith("=local") for line in directives)
    # Registering the image platforms here would give unrelated tests
    # the network access required by the Licorne source wheel.
    for line in directives:
        if line.startswith(
            ("build:ci ", "build:ci-test ", "test:ci ", "coverage:ci ")
        ):
            assert "--config=ci-push" not in line
            assert "rbe_network_linux" not in line


def test_ci_fails_on_the_first_test_failure() -> None:
    """Prevents a retry from turning an infrastructure failure into green CI."""
    configuration = runfile(".bazelrc").read_text(encoding="utf-8")
    attempts = re.findall(
        r"^test(?::ci)?\s+--flaky_test_attempts=(\d+)\s*$",
        configuration,
        re.MULTILINE,
    )
    assert attempts == ["1"]


def _stub_vision_groups(
    monkeypatch: pytest.MonkeyPatch,
    members_for: Callable[[str], list[object] | str],
) -> dict[str, object]:
    """Provide concrete Kafka group observations through the admin boundary."""
    configuration: dict[str, object] = {}

    @dataclass(frozen=True, slots=True)
    class Description:
        members: list[object] | str

    class Future:
        def __init__(self, group_id: str) -> None:
            self._group_id = group_id

        def result(self, timeout: float | None = None) -> Description:
            assert timeout == 3.0
            return Description(members_for(self._group_id))

    class Admin:
        def __init__(self, settings: dict[str, object]) -> None:
            configuration.update(settings)

        def describe_consumer_groups(
            self, group_ids: list[str], *, request_timeout: float
        ) -> dict[str, Future]:
            assert request_timeout == 3.0
            return {group_id: Future(group_id) for group_id in group_ids}

    async def database_ready() -> bool:
        return True

    monkeypatch.setattr(e2e_clients, "AdminClient", Admin)
    monkeypatch.setattr(e2e_clients, "vision_database_ready", database_ready)
    return configuration


@pytest.mark.parametrize("valid_members", [True, False])
def test_vision_kafka_probe_has_a_transport_deadline(
    monkeypatch: pytest.MonkeyPatch, valid_members: bool
) -> None:
    """Bounds broker waits and rejects malformed readiness observations."""
    configuration = _stub_vision_groups(
        monkeypatch, lambda _group: [object()] if valid_members else "malformed"
    )

    if valid_members:
        assert asyncio.run(e2e_clients.vision_runtime_ready())
    else:
        with pytest.raises(
            AssertionError, match="Kafka group members must be a list"
        ):
            asyncio.run(e2e_clients.vision_runtime_ready())
    assert configuration == {
        "bootstrap.servers": "127.0.0.1:19092",
        "request.timeout.ms": 3000,
        "socket.timeout.ms": 3000,
    }


@pytest.mark.parametrize(
    ("database_state", "reason"),
    [
        ("timeout", "PostgreSQL connection timed out"),
        ("schema_pending", "PostgreSQL schema is incomplete"),
        ("ready", "Kafka consumer groups are not ready"),
    ],
)
def test_vision_runtime_reports_the_unready_dependency(
    monkeypatch: pytest.MonkeyPatch, database_state: str, reason: str
) -> None:
    """Preserves dependency-specific evidence across readiness retries."""
    kafka_probes: list[str] = []

    async def probe_database() -> bool | None:
        if database_state == "timeout":
            raise e2e_clients.psycopg.errors.ConnectionTimeout("socket timeout")
        return True if database_state == "ready" else None

    def probe_consumers(_groups: tuple[str, ...]) -> None:
        kafka_probes.append("kafka")

    monkeypatch.setattr(e2e_clients, "vision_database_ready", probe_database)
    monkeypatch.setattr(e2e_clients, "_vision_consumers_ready", probe_consumers)

    with pytest.raises(RuntimeError, match=reason):
        asyncio.run(e2e_clients.vision_runtime_ready())
    assert kafka_probes == (["kafka"] if database_state == "ready" else [])


def test_operations_require_a_previous_real_login() -> None:
    """Prevents fixture callers from silently manufacturing an identity."""
    with pytest.raises(RuntimeError, match="has not authenticated"):
        e2e_clients.authenticated_token("never-authenticated")


def test_e2e_uses_hydra_discovery_instead_of_a_fixture_signing_key() -> None:
    """Keeps end-to-end authentication on the production verification path."""
    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as archive:
        config = archive.extractfile("proxy/envoy.yaml")
        assert config is not None
        content = config.read().decode()
        assert "remote_jwks:" in content
        assert "local_jwks:" not in content
        assert "proxy/jwks.json" not in archive.getnames()


def test_lineage_statuses_are_grouped_without_losing_transitions() -> None:
    """Makes lifecycle failures readable without weakening exact assertions."""
    events = [
        {"step": "infer", "status": "accepted"},
        {"step": "infer", "status": "completed"},
        {"step": "sink", "status": "running"},
    ]

    assert statuses_by_step(events) == {
        "infer": {"accepted", "completed"},
        "sink": {"running"},
    }


def test_lineage_waits_for_all_required_statuses() -> None:
    """Terminal events may arrive before other partitions are consumed."""
    required = {
        "infer": frozenset({"accepted", "running", "completed"}),
        "resolve": frozenset({"running", "completed"}),
        "sink": frozenset({"running", "completed"}),
    }
    observed = {
        "infer": {"completed"},
        "resolve": {"completed"},
        "sink": {"completed"},
    }

    assert not lineage_statuses_complete(observed, required)
    observed["infer"].update({"accepted", "running"})
    observed["resolve"].add("running")
    observed["sink"].add("running")
    assert lineage_statuses_complete(observed, required)


def test_eventually_retries_false_readiness_until_publication() -> None:
    observations = iter((False, None, True))
    calls = 0

    async def observe() -> bool | None:
        nonlocal calls
        calls += 1
        return next(observations)

    result = asyncio.run(
        eventually(
            observe,
            timeout_seconds=3,
            description="document publication",
        )
    )
    assert result is True
    assert calls == 3


@pytest.mark.parametrize("value", [0, "", [], {}])
def test_eventually_preserves_completed_empty_results(value: object) -> None:
    async def observe() -> object:
        return value

    assert (
        asyncio.run(
            eventually(
                observe, timeout_seconds=1, description="completed result"
            )
        )
        is value
    )


def test_eventually_bounds_one_stuck_observation() -> None:
    """Ensures one blocked probe cannot bypass the polling deadline."""

    async def blocked() -> str | None:
        await asyncio.Event().wait()
        return None

    async def exercise() -> None:
        with pytest.raises(
            AssertionError, match="Timed out waiting for blocked probe"
        ):
            await asyncio.wait_for(
                eventually(
                    blocked,
                    timeout_seconds=0.01,
                    description="blocked probe",
                ),
                timeout=0.1,
            )

    asyncio.run(exercise())


def test_eventually_propagates_terminal_pipeline_failure() -> None:
    """A durable step failure must not consume the entire lifecycle budget."""

    async def failed() -> None:
        require_pipeline_execution_not_failed(
            [("resolve", "failed", "Pipeline execution unavailable")]
        )

    async def exercise() -> None:
        with pytest.raises(e2e_clients.PipelineExecutionError, match="resolve"):
            await eventually(
                failed,
                timeout_seconds=1.0,
                description="empirical pipeline",
                abort_on=(e2e_clients.PipelineExecutionError,),
            )

    asyncio.run(exercise())


def test_eventually_keeps_progress_when_the_final_read_hits_the_deadline() -> (
    None
):
    calls = 0

    async def probe() -> str | None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("observed generation running")
        await asyncio.Event().wait()
        return None

    with pytest.raises(AssertionError, match="observed generation running"):
        asyncio.run(
            eventually(probe, timeout_seconds=0.9, description="generation")
        )
    assert calls == 2


def test_pipeline_failure_preserves_step_and_error() -> None:
    """Makes terminal actor failures actionable instead of timing out opaquely."""
    with pytest.raises(
        e2e_clients.PipelineExecutionError,
        match="infer: model fixture unavailable",
    ):
        require_pipeline_execution_not_failed(
            [("infer", "failed", "model fixture unavailable")]
        )
    require_pipeline_execution_not_failed([("infer", "completed", None)])


def test_lineage_probe_closes_consumer_when_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner closes the Kafka consumer before cancellation returns."""
    started = Event()
    closed = Event()
    poll_wait = Event()

    class Consumer:
        def __init__(self, _configuration: dict[str, object]) -> None:
            pass

        def subscribe(self, topics: list[str]) -> None:
            assert topics == ["pipeline.lineage.v1"]

        def poll(self, timeout: float) -> None:
            started.set()
            poll_wait.wait(timeout)

        def close(self) -> None:
            closed.set()

    monkeypatch.setattr(e2e_clients, "Consumer", Consumer)

    async def exercise() -> None:
        operation = asyncio.create_task(
            e2e_clients.consume_lineage(
                {"infer": frozenset({"completed"})},
                "expected-correlation",
                1.0,
            )
        )
        assert await asyncio.to_thread(started.wait, 1.0)
        operation.cancel()
        with pytest.raises(asyncio.CancelledError):
            await operation
        assert closed.is_set()

    asyncio.run(exercise())


def test_lineage_probe_limits_poll_to_remaining_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A final Kafka poll cannot consume the next scenario's time budget."""
    times = iter((0.0, 0.8, 1.0))
    polls: list[float] = []
    closed = Event()

    class Clock:
        def monotonic(self) -> float:
            return next(times)

    class Consumer:
        def __init__(self, _configuration: dict[str, object]) -> None:
            pass

        def subscribe(self, topics: list[str]) -> None:
            assert topics == ["pipeline.lineage.v1"]

        def poll(self, timeout: float) -> None:
            polls.append(timeout)

        def close(self) -> None:
            closed.set()

    monkeypatch.setattr(e2e_clients, "time", Clock())
    monkeypatch.setattr(e2e_clients, "Consumer", Consumer)
    with pytest.raises(AssertionError, match="Missing lineage statuses"):
        asyncio.run(
            e2e_clients.consume_lineage(
                {"infer": frozenset({"completed"})},
                "expected-correlation",
                1.0,
            )
        )
    assert polls == pytest.approx([0.2])
    assert closed.is_set()


class _KafkaProbeMessage:
    def __init__(self, value: bytes | None) -> None:
        self._value = value

    def value(self) -> bytes | None:
        return self._value

    def error(self) -> None:
        return None


class _KafkaProbe:
    """Records the ordered broker reads and the final close."""

    def __init__(self, topic: str, values: list[bytes | None]) -> None:
        self._topic = topic
        self._messages = iter(map(_KafkaProbeMessage, values))
        self.closed = False

    def connect(self, _configuration: dict[str, object]) -> _KafkaProbe:
        return self

    def subscribe(self, topics: list[str]) -> None:
        assert topics == [self._topic]

    def poll(self, timeout: float) -> _KafkaProbeMessage | None:
        assert 0 < timeout <= 0.5
        return next(self._messages, None)

    def close(self) -> None:
        self.closed = True


def test_lineage_probe_ignores_other_commands_and_tenants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only matching events can satisfy the expected transitions."""
    tenant = e2e_clients.TENANT_ID
    correlation = str(uuid4())
    pipeline = f"{tenant}/{e2e_clients.PIPELINE_ID}/revision"

    def event(
        status: str, tenant_id: str, correlation_id: str, pipeline_id: str
    ) -> bytes:
        return json.dumps(
            {
                "tenant_id": tenant_id,
                "correlation_id": correlation_id,
                "pipeline": pipeline_id,
                "step": "infer",
                "status": status,
            }
        ).encode()

    broker = _KafkaProbe(
        "pipeline.lineage.v1",
        [
            None,
            b"[]",
            event("running", tenant, correlation, pipeline),
            event("completed", tenant, str(uuid4()), pipeline),
            event("completed", "another-tenant", correlation, pipeline),
            event("completed", tenant, correlation, f"{tenant}/other/revision"),
            event("completed", tenant, correlation, pipeline),
        ],
    )
    monkeypatch.setattr(e2e_clients, "Consumer", broker.connect)
    observed = asyncio.run(
        e2e_clients.consume_lineage(
            {"infer": frozenset({"running", "completed"})}, correlation, 1.0
        )
    )
    assert [entry["status"] for entry in observed] == ["running", "completed"]
    assert [
        (entry["tenant_id"], entry["correlation_id"], entry["pipeline"])
        for entry in observed
    ] == [(tenant, correlation, pipeline)] * 2
    assert broker.closed


def test_dead_letter_probe_ignores_other_pipelines_and_tenants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The terminal result remains bound to the fixture tenant and pipeline."""
    tenant = e2e_clients.TENANT_ID

    def failure(tenant_id: str, pipeline_id: str) -> StepResult:
        return StepResult(
            correlation_id=uuid4(),
            tenant_id=tenant_id,
            pipeline=f"{tenant_id}/{pipeline_id}/revision",
            step="infer",
            step_type=StepType.INFERENCE,
            resource_class=ResourceClass.CPU,
            command_id=uuid4(),
            status=EventStatus.FAILED,
            duration_seconds=0.1,
        )

    expected = failure(tenant, e2e_clients.PIPELINE_ID)
    broker = _KafkaProbe(
        "pipeline.dead-letter.v1",
        [
            None,
            failure("another-tenant", e2e_clients.PIPELINE_ID)
            .model_dump_json()
            .encode(),
            failure(tenant, "other").model_dump_json().encode(),
            expected.model_dump_json().encode(),
        ],
    )
    monkeypatch.setattr(e2e_clients, "Consumer", broker.connect)
    assert asyncio.run(e2e_clients.consume_dead_letter()) == expected
    assert broker.closed


def test_causal_result_requires_the_same_command_and_analysis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unrelated executions and stale analyses cannot prove this command."""
    tenant = e2e_clients.TENANT_ID
    correlation_id = uuid4()
    entity_id = "expected-entity"
    target = f"entity:{entity_id}"

    def summary(cache_key: str, observation_count: int) -> str:
        value: dict[str, JsonValue] = {
            "cache_key": cache_key,
            "target": target,
            "causal_links": 1,
            "validated_effects": 1,
            "entity_scope_size": 1,
            "event_scope_size": observation_count,
            "observation_count": observation_count,
            "effect_sizes": [],
            "confidence_scores": [],
            "lag_seconds": [],
            "p_values": [],
            "q_values": [],
            "stabilities": [],
            "counterfactual_flags": [],
        }
        return json.dumps({"gol_value": value})

    with closing(sqlite3.connect(":memory:")) as database:
        json_value = TypeAdapter(JsonValue)

        def decode_json_columns(
            cursor: sqlite3.Cursor, row: tuple[object, ...]
        ) -> tuple[object, ...]:
            return tuple(
                json_value.validate_json(value)
                if column[0] in {"result", "result_summary"}
                and isinstance(value, str)
                else value
                for column, value in zip(cursor.description, row, strict=True)
            )

        database.row_factory = decode_json_columns
        database.executescript(
            """
            CREATE TABLE causal_runs (
                tenant_id TEXT, target TEXT, cache_key TEXT, status TEXT,
                result_summary TEXT, created_at INTEGER
            );
            CREATE TABLE pipeline_executions (
                tenant_id TEXT, correlation_id TEXT, command_id TEXT, step TEXT,
                status TEXT, error TEXT, result TEXT, created_at INTEGER
            );
            """
        )
        database.execute(
            "INSERT INTO causal_runs VALUES (?, ?, ?, 'success', ?, 1)",
            (
                tenant,
                target,
                "completed-analysis",
                summary("completed-analysis", 30),
            ),
        )
        database.execute(
            "INSERT INTO causal_runs VALUES (?, ?, ?, 'success', ?, 2)",
            (tenant, target, "stale-analysis", summary("stale-analysis", 15)),
        )
        for owner, observed_entity, correlation, order in (
            (tenant, entity_id, correlation_id, 1),
            (tenant, "unrelated-entity", uuid4(), 2),
            ("another-tenant", entity_id, correlation_id, 3),
        ):
            command_id = uuid5(correlation, "e2e:causal")
            result = StepResult(
                correlation_id=correlation,
                tenant_id=owner,
                entity_id=observed_entity,
                pipeline=f"{owner}/{e2e_clients.PIPELINE_ID}/revision",
                step="causal",
                step_type=StepType.CAUSAL,
                resource_class=ResourceClass.CAUSAL,
                command_id=command_id,
                status=EventStatus.COMPLETED,
                duration_seconds=0.1,
                output={"data": {"cache_key": "completed-analysis"}},
            )
            status = "completed" if order == 1 else "failed"
            database.execute(
                """
                INSERT INTO pipeline_executions
                VALUES (?, ?, ?, 'causal', ?, ?, ?, ?)
                """,
                (
                    owner,
                    str(correlation),
                    str(command_id),
                    status,
                    None if status == "completed" else "unrelated failure",
                    result.model_dump_json() if status == "completed" else None,
                    order,
                ),
            )

        class Cursor:
            def __init__(self, value: sqlite3.Cursor) -> None:
                self._value = value

            async def fetchone(self) -> tuple[object, ...] | None:
                row = cast(object, self._value.fetchone())
                if row is None:
                    return None
                assert isinstance(row, tuple)
                return cast(tuple[object, ...], row)

        class Connection:
            async def __aenter__(self) -> Connection:
                return self

            async def __aexit__(self, *_: object) -> None:
                return None

            async def execute(
                self, query: str, parameters: tuple[str | bool | None, ...]
            ) -> Cursor:
                return Cursor(
                    database.execute(query.replace("%s", "?"), parameters)
                )

        async def connect(_dsn: str) -> Connection:
            return Connection()

        monkeypatch.setattr(
            e2e_clients.psycopg.AsyncConnection, "connect", connect
        )
        outcome = asyncio.run(e2e_clients.read_causal_state(entity_id))
        assert outcome is not None
        assert outcome["observation_count"] == 30

        def exact_result(entity: str = entity_id) -> dict[str, object] | None:
            return asyncio.run(
                e2e_clients.read_causal_state(
                    entity, correlation_id=str(correlation_id)
                )
            )

        assert exact_result() == outcome
        assert (
            asyncio.run(
                e2e_clients.read_causal_state(
                    entity_id, correlation_id=str(uuid4())
                )
            )
            is None
        )
        with pytest.raises(
            AssertionError, match="does not match the command scope"
        ):
            exact_result("unrelated-entity")

        command = str(uuid5(correlation_id, "e2e:causal"))
        set_status = """
            UPDATE pipeline_executions SET status = ?
            WHERE tenant_id = ? AND command_id = ?
        """
        database.execute(set_status, ("running", tenant, command))
        assert exact_result() is None
        database.execute(set_status, ("completed", tenant, command))

        database.execute(
            "UPDATE causal_runs SET status = 'failed' WHERE cache_key = ?",
            ("completed-analysis",),
        )
        with pytest.raises(
            AssertionError, match="Amarth causal run did not succeed"
        ):
            exact_result()
        database.execute(
            "UPDATE causal_runs SET status = 'success', result_summary = ? WHERE cache_key = ?",
            (summary("stale-analysis", 15), "completed-analysis"),
        )
        with pytest.raises(
            AssertionError, match="Amarth evidence does not match"
        ):
            exact_result()
        reason = "insufficient_temporal_support"
        skip = {
            "status": "skipped",
            "cache_key": "completed-analysis",
            "reason": reason,
        }
        database.execute(
            "UPDATE causal_runs SET status = 'skipped', result_summary = ? WHERE cache_key = ?",
            (
                json.dumps(
                    {
                        "gol_value": {**skip, "target": target},
                        "gol_receipt": "fixture",
                    }
                ),
                "completed-analysis",
            ),
        )
        with pytest.raises(AssertionError, match="skip evidence differs"):
            exact_result()
        database.execute(
            "UPDATE pipeline_executions SET result = json_set(result, '$.output.data', json(?)) "
            "WHERE tenant_id = ? AND command_id = ?",
            (json.dumps(skip), tenant, command),
        )
        with pytest.raises(e2e_clients.CausalSkipped, match=reason):
            exact_result()
        with pytest.raises(AssertionError, match="Unexpected Amarth"):
            e2e_clients.CausalSkipped("completed-analysis", "unknown")

        database.execute(
            "UPDATE causal_runs SET status = 'success', result_summary = ? WHERE cache_key = ?",
            (summary("completed-analysis", 30), "completed-analysis"),
        )
        with pytest.raises(AssertionError, match="abstention"):
            exact_result()
        with pytest.raises(AssertionError, match="abstention"):
            asyncio.run(e2e_clients.read_causal_state(entity_id))
        database.execute(
            "UPDATE pipeline_executions SET result = json_set(result, '$.output.data.reason', ?) "
            "WHERE tenant_id = ? AND command_id = ?",
            ("cache_hit", tenant, command),
        )
        assert exact_result() == outcome

        database.execute(
            "DELETE FROM causal_runs WHERE cache_key = ?",
            ("completed-analysis",),
        )
        assert exact_result() is None


@pytest.mark.parametrize(
    ("probe", "rows", "expected"),
    [
        (
            e2e_clients.read_causal_cohort,
            [("sink", "failed", "effect denied")],
            "sink: effect denied",
        ),
        (
            lambda: e2e_clients.read_causal_state(
                "entity_one", correlation_id=str(uuid4())
            ),
            [("causal", "failed", "effect denied", None)],
            "causal: effect denied",
        ),
        (
            lambda: e2e_clients.read_causal_state(
                "entity_one",
                correlation_id=str(uuid4()),
                scope=e2e_clients.CausalScope(
                    revision="pinned", step="discover"
                ),
            ),
            [
                (
                    "discover",
                    "failed",
                    Failure(
                        code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER
                    ).model_dump_json(),
                    None,
                )
            ],
            "discover: access_denied phase=handler",
        ),
        (
            lambda: e2e_clients.read_trial_states(24),
            [(0,), ("empirical_resolve", "failed", "effect denied")],
            "empirical_resolve: effect denied states=0/24 authz_outbox=0",
        ),
        (
            lambda: e2e_clients.read_trial_states(24),
            [
                (3,),
                (
                    "empirical_resolve",
                    "failed",
                    Failure(
                        code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER
                    ).model_dump_json(),
                ),
            ],
            "empirical_resolve: access_denied phase=handler states=0/24 authz_outbox=3",
        ),
        (
            lambda: e2e_clients.read_trial_states(24),
            [(0,), ("empirical_resolve", "failed", '{"private":"sentinel"}')],
            "empirical_resolve: invalid failure diagnostic states=0/24 authz_outbox=0",
        ),
    ],
)
def test_causal_observations_propagate_durable_failure(
    monkeypatch: pytest.MonkeyPatch,
    probe: Callable[[], Awaitable[object]],
    rows: list[tuple[object, ...] | None],
    expected: str,
) -> None:
    """Separates a failed command from an incomplete causal observation."""
    responses = iter(rows)

    class Connection:
        async def __aenter__(self) -> Connection:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def execute(self, *_: object) -> Connection:
            return self

        async def fetchall(self) -> list[tuple[str, ...]]:
            return []

        async def fetchone(self) -> tuple[object, ...] | None:
            return next(responses)

    async def connect(*_: object) -> Connection:
        return Connection()

    monkeypatch.setattr(e2e_clients.psycopg.AsyncConnection, "connect", connect)

    async def exercise() -> object:
        return await probe()

    with pytest.raises(e2e_clients.PipelineExecutionError) as failure:
        asyncio.run(exercise())
    assert str(failure.value) == f"Vision pipeline execution failed: {expected}"
    if "access_denied" in expected:
        assert failure.value.diagnostic is not None
        assert failure.value.diagnostic.code is ErrorCode.ACCESS_DENIED
        assert failure.value.diagnostic.phase is VisionPhase.HANDLER
    else:
        assert failure.value.diagnostic is None


def test_tempo_service_names_read_otlp_resource_attributes() -> None:
    """Ensures trace assertions use Tempo's OTLP response structure."""
    trace = {
        "batches": [
            {
                "resource": {
                    "attributes": [
                        {
                            "key": "service.name",
                            "value": {"stringValue": "galadril-vision"},
                        }
                    ]
                }
            }
        ]
    }

    assert tempo_service_names(trace) == {"galadril-vision"}


def test_tempo_trace_waits_for_every_required_service() -> None:
    """A queryable trace can precede export of its other service spans."""
    batches = [
        {
            "resource": {
                "attributes": [
                    {
                        "key": "service.name",
                        "value": {"stringValue": "galadril-vision"},
                    }
                ]
            }
        }
    ]
    partial: dict[str, object] = {"batches": batches}
    required = frozenset({"galadril-intake", "galadril-vision"})

    assert complete_tempo_trace(None, required) is None
    assert complete_tempo_trace(partial, required) is None

    complete: dict[str, object] = {
        "batches": [
            *batches,
            {
                "resource": {
                    "attributes": [
                        {
                            "key": "service.name",
                            "value": {"stringValue": "galadril-intake"},
                        }
                    ]
                }
            },
        ]
    }
    assert complete_tempo_trace(complete, required) is complete


def test_tempo_trace_requires_the_exact_dispatch_for_each_ray_execution() -> (
    None
):
    """Tempo can expose a worker span before its parent reaches storage."""

    def span(
        name: str, span_id: str, command_id: str, parent_id: str = ""
    ) -> dict[str, object]:
        return {
            "name": name,
            "spanId": span_id,
            "parentSpanId": parent_id,
            "attributes": [
                {
                    "key": "messaging.message.id",
                    "value": {"stringValue": command_id},
                }
            ],
        }

    first_dispatch = span(SPAN_VISION_STEP_DISPATCH, "dispatch-1", "one")
    first_execution = span(
        SPAN_VISION_STEP_EXECUTE, "execute-1", "one", "dispatch-1"
    )
    second_dispatch = span(SPAN_VISION_STEP_DISPATCH, "dispatch-2", "two")
    second_execution = span(
        SPAN_VISION_STEP_EXECUTE, "execute-2", "two", "dispatch-2"
    )
    wrong_parent = {**second_execution, "parentSpanId": "dispatch-1"}
    spans = [first_dispatch, first_execution]
    trace = {"batches": [{"scopeSpans": [{"spans": spans}]}]}
    expected = frozenset({"one", "two"})

    with pytest.raises(AssertionError, match="1 of 2 command"):
        require_tempo_ray_spans(trace, expected)
    spans.append(second_execution)
    with pytest.raises(AssertionError, match="1 of 2 command"):
        require_tempo_ray_spans(trace, expected)
    spans[-1:] = [second_dispatch, wrong_parent]
    with pytest.raises(AssertionError, match="1 of 2 command"):
        require_tempo_ray_spans(trace, expected)
    spans[-1] = second_execution
    require_tempo_ray_spans(trace, expected)


def _attributes(values: Mapping[str, str]) -> list[dict[str, object]]:
    return [
        {"key": key, "value": {"stringValue": value}}
        for key, value in values.items()
    ]


def _resource(language: str, instance: str = "fixture") -> dict[str, object]:
    return {
        "attributes": _attributes(
            {
                "service.name": "galadril-intake",
                "service.version": "1",
                "service.instance.id": instance,
                "deployment.environment.name": "test",
                "telemetry.sdk.language": language,
            }
        )
    }


def test_intake_trace_requires_connected_w3c_handoffs() -> None:
    """A shared trace alone cannot prove a Camel to Bronze handoff."""
    from intake_telemetry import require_intake_trace

    trace_id = "ab" * 16

    def span(name: str, identity: str, parent: str) -> dict[str, object]:
        return {
            "name": name,
            "traceId": trace_id,
            "spanId": identity * 8,
            "parentSpanId": parent * 8,
        }

    route = span("galadril.intake.observation.ingest", "01", "")
    route["kind"] = "SPAN_KIND_INTERNAL"
    routes = [route]
    message = span("kafka.message.process", "02", "01")
    observation = span("intake.process_object", "cd", "02")
    ingress = span("vision.ingress.kafka", "04", "cd")
    trace = {
        "batches": [
            {
                "resource": _resource("java"),
                "scopeSpans": [{"spans": routes}],
            },
            {
                "resource": _resource("rust"),
                "scopeSpans": [{"spans": [message, observation]}],
            },
            {
                "resource": {
                    "attributes": _attributes(
                        {"service.name": "galadril-vision"}
                    )
                },
                "scopeSpans": [{"spans": [ingress, dict(route)]}],
            },
        ]
    }
    require_intake_trace(trace, trace_id, "cd" * 8)
    for identity in ("01", "cd", "05"):
        routes.append({**route, "spanId": identity * 8})
        with pytest.raises(AssertionError, match="Duplicate|Camel"):
            require_intake_trace(trace, trace_id, "cd" * 8)
        routes.pop()
    with pytest.raises(AssertionError):
        require_intake_trace(trace, trace_id, "ef" * 8)
    for link in (message, observation, ingress):
        original = link["parentSpanId"]
        link["parentSpanId"] = "ee" * 8
        with pytest.raises(AssertionError):
            require_intake_trace(trace, trace_id)
        link["parentSpanId"] = original
    message["parentSpanId"] = ""
    with pytest.raises(AssertionError, match="Camel route parent"):
        require_intake_trace(trace, trace_id)
    message["parentSpanId"] = base64.b64encode(bytes.fromhex("01" * 8)).decode()
    require_intake_trace(trace, trace_id)
    for field in ("attributes", "events", "links"):
        route[field] = _attributes({"private": "secret"})
        with pytest.raises(AssertionError, match="Camel") as violation:
            require_intake_trace(trace, trace_id)
        assert "secret" not in str(violation.value)
        del route[field]
    route["traceId"] = "ab" * 15 + "ac"
    with pytest.raises(AssertionError):
        require_intake_trace(trace, trace_id)


def test_intake_metrics_accept_reexports_and_reject_unbounded_tags() -> None:
    """Prove the sampled histogram, owner, units and exact dimension set."""
    from intake_telemetry import intake_signals

    labels = {
        "galadril.intake.engine": "jvm",
        "galadril.intake.operation": "read",
        "galadril.intake.outcome": "denied",
    }
    point: dict[str, object] = {
        "attributes": _attributes(labels),
        "startTimeUnixNano": "80",
        "timeUnixNano": "100",
        "count": "1",
        "sum": 0.003,
        "explicitBounds": [0.01],
        "bucketCounts": ["1", "0"],
    }
    metric: dict[str, object] = {
        "name": "galadril.intake.operation.duration",
        "unit": "s",
        "histogram": {"dataPoints": [point]},
    }
    scope = {"scope": {"name": "io.micrometer"}, "metrics": [metric]}
    batch: dict[str, object] = {
        "resource": _resource("java"),
        "scopeMetrics": [scope],
    }

    def signals() -> set[tuple[str, str]]:
        line = json.dumps({"resourceMetrics": [batch]})
        return intake_signals([line, line], "jvm", 90)

    assert signals() == {("read", "denied")}
    for key in (*labels, "tenant"):
        point["attributes"] = _attributes({**labels, key: "secret"})
        with pytest.raises(AssertionError) as failure:
            signals()
        assert "secret" not in str(failure.value)
    point["attributes"] = _attributes(labels)
    for record, field, invalid in (
        (point, "count", "0"),
        (point, "bucketCounts", ["2", "0"]),
        (metric, "unit", "ms"),
        (metric, "name", "messaging.process.duration"),
        (batch, "resource", _resource("rust")),
    ):
        original = record[field]
        record[field] = invalid
        with pytest.raises(AssertionError):
            signals()
        record[field] = original
    point["timeUnixNano"] = "89"
    assert not signals()


def _operation_export(
    end: int,
    count: int,
    *,
    instance: str = "fixture",
    start: int = 10,
    outcome: str = "retry",
    operation: str = "inspect",
) -> str:
    point = {
        "attributes": _attributes(
            {
                "galadril.intake.engine": "native",
                "galadril.intake.operation": operation,
                "galadril.intake.outcome": outcome,
            }
        ),
        "startTimeUnixNano": str(start),
        "timeUnixNano": str(end),
        "count": str(count),
        "sum": count * 0.1,
        "bucketCounts": [str(count)],
    }
    metric = {
        "name": "galadril.intake.operation.duration",
        "unit": "s",
        "histogram": {"dataPoints": [point]},
    }
    batch = {
        "resource": _resource("java", instance),
        "scopeMetrics": [{"metrics": [metric]}],
    }
    return json.dumps({"resourceMetrics": [batch]})


def test_only_new_attempts_prove_recovery_even_across_rotation() -> None:
    """Compare cumulative counts per process, series start and dimension set."""
    from intake_telemetry import IntakeCheckpoint, intake_signals

    before = _operation_export(80, 1)
    repeated = _operation_export(110, 1)
    increase = _operation_export(120, 2)
    assert not intake_signals([repeated, before], "native", 100)
    checkpoint = IntakeCheckpoint.capture([before], "native")
    baseline = checkpoint.counts

    def fresh(*lines: str) -> set[tuple[str, str]]:
        return intake_signals(lines, "native", 100, baseline=baseline)

    assert not fresh(repeated)
    assert not fresh(_operation_export(90, 2), increase)
    assert fresh(increase, repeated) == {("inspect", "retry")}
    assert fresh(_operation_export(110, 1, start=101)) == {("inspect", "retry")}
    assert fresh(_operation_export(110, 1, instance="other")) == {
        ("inspect", "retry")
    }
    assert fresh(_operation_export(110, 1, outcome="absent")) == {
        ("inspect", "absent")
    }


def test_only_rust_owns_broker_metrics_in_every_runtime() -> None:
    """The bridge must never emit a second messaging counter or duration."""
    from intake_telemetry import expected_signals, intake_signals

    labels = _attributes({"messaging.process.status": "success"})
    counter: dict[str, object] = {
        "attributes": labels,
        "timeUnixNano": "100",
        "asInt": "2",
    }
    duration = {
        "attributes": labels,
        "timeUnixNano": "100",
        "count": "2",
        "sum": 0.1,
        "bucketCounts": ["2"],
    }
    owner = {"name": "galadril.intake.kafka"}
    scope = {
        "scope": owner,
        "metrics": [
            {
                "name": "messaging.process.duration",
                "unit": "s",
                "histogram": {"dataPoints": [duration]},
            },
            {
                "name": "messaging.process.count",
                "sum": {"isMonotonic": True, "dataPoints": [counter]},
            },
        ],
    }
    batch = {"resource": _resource("rust"), "scopeMetrics": [scope]}

    def signals(engine: str) -> set[tuple[str, str]]:
        line = json.dumps({"resourceMetrics": [batch]})
        return intake_signals([line], engine)

    for engine in ("jvm", "native"):
        assert signals(engine) == {
            ("messaging.process.count", "success"),
            ("messaging.process.duration", "success"),
        }
        assert signals(engine) < expected_signals()
    counter["asInt"] = "0"
    with pytest.raises(AssertionError):
        signals("jvm")
    counter["asInt"] = "1"
    owner["name"] = "duplicate"
    with pytest.raises(AssertionError):
        signals("native")


def test_native_heap_gauges_and_route_histogram_are_distinct() -> None:
    """Reject missing samples, engine substitutions and excess dimensions."""
    from intake_telemetry import expected_signals, intake_signals

    tags = {"galadril.intake.engine": "native"}
    gauge: dict[str, object] = {
        "attributes": _attributes(tags),
        "timeUnixNano": "100",
        "asDouble": 1024.0,
    }
    duration = {
        "attributes": _attributes(
            {**tags, "galadril.intake.outcome": "success"}
        ),
        "timeUnixNano": "100",
        "count": "1",
        "sum": 0.1,
        "bucketCounts": ["1"],
    }
    metrics: list[dict[str, object]] = [
        {
            "name": "galadril.intake.heap." + name,
            "unit": "By",
            "gauge": {"dataPoints": [gauge]},
        }
        for name in ("used", "committed")
    ]
    metrics.append(
        {
            "name": "galadril.intake.route.duration",
            "unit": "s",
            "histogram": {"dataPoints": [duration]},
        }
    )
    batch = {
        "resource": _resource("java"),
        "scopeMetrics": [{"metrics": metrics}],
    }

    def signals(engine: str) -> set[tuple[str, str]]:
        line = json.dumps({"resourceMetrics": [batch]})
        return intake_signals([line], engine)

    assert signals("native") == {
        ("heap.used", "sample"),
        ("heap.committed", "sample"),
        ("route", "success"),
    }
    assert signals("native") < expected_signals()
    for engine in ("jvm", "unknown"):
        with pytest.raises(AssertionError):
            signals(engine)
    for value in (0, -1, True, "123"):
        gauge["asDouble"] = value
        with pytest.raises(AssertionError):
            signals("native")
    gauge["asDouble"] = 1024
    gauge["attributes"] = _attributes({**tags, "extra": "value"})
    with pytest.raises(AssertionError):
        signals("native")


def test_tempo_native_commands_require_kafka_and_gateway_parents() -> None:
    """Rejects missing, misplaced, and reordered native command relationships."""
    from assertions import require_tempo_native_spans

    def span(
        name: str, span_id: str, parent: str, command: str = ""
    ) -> dict[str, object]:
        attributes: list[dict[str, object]] = [
            {"key": "messaging.message.id", "value": {"stringValue": command}}
        ]
        if name == "http.server.request":
            attributes.append(
                {
                    "key": "http.response.status_code",
                    "value": {"intValue": "200"},
                }
            )
        return {
            "name": name,
            "spanId": span_id,
            "parentSpanId": parent,
            "attributes": attributes,
        }

    def batch(
        service: str, spans: list[dict[str, object]]
    ) -> dict[str, object]:
        return {
            "resource": {
                "attributes": [
                    {"key": "service.name", "value": {"stringValue": service}}
                ]
            },
            "scopeSpans": [{"spans": spans}],
        }

    intake = [
        span("kafka.message.process", "notification", ""),
        span("intake.process_object", "intake", "notification"),
    ]
    vision = [span("vision.ingress.kafka", "ingress", "intake")]
    proxy: list[dict[str, object]] = []
    gateway: list[dict[str, object]] = []
    previous = "ingress"
    ordered = ("infer", "resolve", "sink")
    for command in ordered:
        consume = f"consume-{command}"
        vision.append(span("vision.command.consume", consume, previous))
        vision.append(span("vision.command.handle", command, consume, command))
        rpc = f"rpc-{command}"
        vision.append(span("vision.gol.rpc", rpc, command))
        request = f"request-{command}"
        forwarded = f"proxy-{command}"
        proxy.append(span("gateway_tools", forwarded, rpc))
        gateway.append(span("http.server.request", request, forwarded))
        gateway.append(span("gol.http.effect", f"effect-{command}", request))
        previous = command
    trace = {
        "batches": [
            batch("galadril-intake", intake),
            batch("galadril-vision", vision),
            batch("api-proxy", proxy),
            batch("galadril-gateway", gateway),
        ]
    }
    require_tempo_native_spans(trace, ordered)
    with pytest.raises(AssertionError, match="1 of 3 commands"):
        require_tempo_native_spans(trace, ("infer", "sink", "resolve"))
    forwarded = proxy.pop()
    with pytest.raises(AssertionError, match="2 of 3 commands"):
        require_tempo_native_spans(trace, ordered)
    proxy.append(forwarded)
    rpc = vision.pop()
    with pytest.raises(AssertionError, match="2 of 3 commands"):
        require_tempo_native_spans(trace, ordered)
    vision.append(rpc)
    parent = gateway.pop()
    with pytest.raises(AssertionError, match="2 of 3 commands"):
        require_tempo_native_spans(trace, ordered)
    vision.append(parent)
    with pytest.raises(AssertionError, match="2 of 3 commands"):
        require_tempo_native_spans(trace, ordered)


def test_tempo_failure_reports_only_error_span_names() -> None:
    """Keeps exported error details and trace payloads out of test failures."""
    from assertions import tempo_error_spans

    trace = {
        "batches": [
            {
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "name": "ray.dispatch",
                                "status": {"code": 2, "message": "private"},
                            },
                            {
                                "name": "mcp.client.call",
                                "status": {"code": "STATUS_CODE_ERROR"},
                            },
                            {
                                "name": "pipeline.claim",
                                "status": {"code": "STATUS_CODE_OK"},
                            },
                            {
                                "name": "unsafe parameterized span name",
                                "status": {"code": 2},
                            },
                        ]
                    }
                ]
            }
        ]
    }
    assert tempo_error_spans(trace) == ("mcp.client.call", "ray.dispatch")


def test_image_loader_command_does_not_require_executable_runfile(
    tmp_path: Path,
) -> None:
    """Keeps remotely materialized OCI launchers usable without mode bits."""
    loader = tmp_path / "load_gateway.sh"
    loader.write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    loader.chmod(0o644)

    assert image_loader_command(loader) == ("/bin/bash", str(loader))


def test_application_image_loads_have_a_dedicated_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keeps large OCI imports independent of ordinary command deadlines."""
    deadlines: list[float | None] = []

    async def record_run(_command: object, **kwargs: object) -> str:
        deadline = kwargs.get("timeout_seconds")
        deadlines.append(deadline if isinstance(deadline, float) else None)
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    monkeypatch.setattr(e2e_environment, "runfile", Path)

    monkeypatch.setenv(
        "GALADRIL_E2E_IMAGES",
        "gateway intake_jvm registry vision scribe mcp chat_model studio",
    )

    async def exercise() -> None:
        await ComposeEnvironment().load_images()

    asyncio.run(exercise())
    assert deadlines == [
        600.0,
        600.0,
        600.0,
        1200.0,
        600.0,
        600.0,
        600.0,
        600.0,
    ]


def test_control_plane_imports_and_starts_only_declared_application_services(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keeps control-plane tests independent of worker and assistant images."""
    commands: list[tuple[str, ...]] = []

    async def record_run(command: tuple[str, ...], **_kwargs: object) -> str:
        commands.append(command)
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    monkeypatch.setattr(e2e_environment, "runfile", Path)
    monkeypatch.setenv("GALADRIL_E2E_IMAGES", "gateway registry studio")

    async def exercise() -> None:
        environment = ComposeEnvironment()
        await environment.load_images()
        await environment.start_core()

    asyncio.run(exercise())
    assert [
        Path(command[1]).stem
        for command in commands
        if command[0] == "/bin/bash"
    ] == [
        "load_gateway",
        "load_registry",
        "load_studio",
    ]
    assert commands[-1][-4:] == ("gateway", "hydra", "kratos", "studio")


@pytest.mark.parametrize("recovery", [False, True])
def test_execution_listener_probe_is_local_to_upload_recovery(
    monkeypatch: pytest.MonkeyPatch, recovery: bool
) -> None:
    """Unrelated stacks must never poll the test listener or wait for its health."""
    commands: list[tuple[str, ...]] = []

    async def record_run(command: tuple[str, ...], **_kwargs: object) -> str:
        commands.append(command)
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    monkeypatch.setenv(
        "GALADRIL_E2E_IMAGES", "gateway registry studio execution"
    )
    key = "GALADRIL_E2E_EXECUTION_RECOVERY"
    monkeypatch.delenv(key, raising=False)
    if recovery:
        monkeypatch.setenv(key, "1")

    async def exercise() -> None:
        environment = ComposeEnvironment()
        await environment.start_core()
        if recovery:
            async with environment.inspection_outage("execution"):
                assert commands[-1][-2:] == ("stop", "execution")

    asyncio.run(exercise())
    shared = E2E_COMPOSE.with_name("execution.yaml")
    probe = E2E_COMPOSE.with_name("execution-recovery.yaml")
    assert "gateway-ready" not in shared.read_text(encoding="utf-8")
    assert commands
    for command in commands:
        assert str(shared) in command
        assert (str(probe) in command) is recovery
        if recovery:
            assert command.index(str(shared)) < command.index(str(probe))
    if recovery:
        build = runfile("tests/e2e/BUILD.bazel").read_text(encoding="utf-8")
        upload = build.split('name = "execution_upload_test"', 1)[1].split(
            "\n)", 1
        )[0]
        assert build.count(key) == 1
        assert f'"{key}": "1"' in upload
        assert commands[-1][-5:] == (
            "up",
            "--detach",
            "--no-deps",
            "--wait",
            "execution",
        )
        assert 'test: ["CMD", "/live", "gateway-ready"]' in probe.read_text(
            encoding="utf-8"
        )


def test_pipeline_uses_one_camel_image_and_defaults_to_jvm() -> None:
    """All declaring scenarios select the same two supported image profiles."""
    macro = runfile("tests/e2e/pipeline_test.bzl").read_text()
    assert 'intake_engine = "jvm"' in macro
    assert 'images.append("intake_" + intake_engine)' in macro
    build = runfile("tests/e2e/BUILD.bazel").read_text()
    assert build.count('repo_tags = ["local/galadril-intake:e2e"]') == 1


def test_camel_bootstrap_and_avro_are_isolated_from_other_workloads() -> None:
    """The non-root Bronze owner can read only its dedicated fixture volumes."""
    compose = E2E_COMPOSE.read_text()
    intake = compose.split("\n  intake:\n", 1)[1].split(
        "\n  vision-cpu-ingress:", 1
    )[0]
    assert "volumes: !override" in intake
    assert "source: e2e-application" not in intake
    assert "AWS_SECRET_ACCESS_KEY" not in intake
    assert intake.count("source: e2e-intake-config") == 2
    for target in (
        "/run/ingestion-secrets",
        "/run/ingestion-delivery",
        "/e2e",
        "/schemas",
    ):
        assert f"target: {target}\n        read_only: true" in intake
    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as bundle:
        bootstrap = bundle.extractfile("intake-config/connectors.yaml")
        assert bootstrap is not None
        settings = bootstrap.read()
        assert b"galadril-e2e" in settings
        assert b"s3-notification" in settings
        assert b"postgres:" not in settings
        assert b"spicedb:" not in settings
        for path in (
            "intake-config/connectors.yaml",
            "intake-config/avro/text.avsc",
            "ingestion-secrets/intake-key",
            "ingestion-delivery/kafka-key",
        ):
            assert bundle.getmember(path).mode & 0o004


@pytest.mark.parametrize("fail_stop", [False, True])
def test_science_switch_fences_workers_before_ray(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fail_stop: bool
) -> None:
    """Replace only the three worker lanes, once and on unchanged revisions."""
    monkeypatch.setenv("GALADRIL_E2E_SCIENTIFIC", "1")
    monkeypatch.setenv("GALADRIL_E2E_VISION_CPU_MODE", "rust-local")
    monkeypatch.setenv(
        "GALADRIL_E2E_IMAGES",
        "intake_jvm vision_postgres_admin vision_native_local_fixture vision_native_ray_cpu_fixture",
    )
    revisions = {"debug_tenant": "a" * 40, "isolated_e2e_tenant": "b" * 40}
    services = e2e_environment.scientific_configuration(
        revisions, VisionCpuMode.LOCAL
    ).services
    ingress, *lanes = services
    old = tuple(str(i) * 64 for i in range(1, 4))
    ids = {ingress: "a" * 64, **dict(zip(lanes, old, strict=True))}
    command_topics: dict[str, int] = {}
    events: list[str] = []
    schema = tmp_path / "schema.sql"
    schema.write_bytes(b"fixture")

    def fixture_file(name: str) -> Path:
        return schema if name.endswith(".sql") else Path(name)

    monkeypatch.setattr(e2e_environment, "runfile", fixture_file)

    async def ready(*_args: object) -> bool:
        return True

    async def journal(**parameters: object) -> None:
        assert parameters["schema"] == b"fixture"
        events.append("journal")

    async def command(args: tuple[str, ...], **_kwargs: object) -> str:
        if "topic" in args and "create" in args:
            for topic in args:
                if topic.startswith("pipeline.commands."):
                    assert topic not in command_topics
                    command_topics[topic] = int(
                        args[args.index("--partitions") + 1]
                    )
        if "ps" in args:
            return ids[args[-1]]
        if args[:2] == ("docker", "inspect"):
            if args[3] == "{{.Config.Image}}":
                profile = "local" if args[-1] in old else "ray-cpu"
                return f"local/galadril-vision-native-{profile}-fixture:e2e"
            return "running 0 3000000000 4294967296"
        if args[:2] == ("docker", "stop"):
            assert args[-3:] == old
            events.append("stop")
            if fail_stop:
                raise CommandFailure("stop failed")
        if args[:2] == ("docker", "rm"):
            assert args[2:] == old
            events.append("remove")
        if "--no-deps" in args and "up" in args:
            assert args[-3:] == tuple(lanes)
            assert ingress not in args and "vision-authz-relay" not in args
            events.append("ray")
            for i, lane in enumerate(lanes, 4):
                ids[lane] = str(i) * 64
        return ""

    monkeypatch.setattr(e2e_environment, "_run", command)
    monkeypatch.setattr(e2e_environment, "prepare_ray_journal", journal)
    monkeypatch.setattr(e2e_environment, "vision_runtime_ready", ready)
    monkeypatch.setattr(
        ComposeEnvironment, "streaming_vision_ingress_ready", ready
    )

    async def exercise() -> None:
        environment = ComposeEnvironment()
        with pytest.raises(ValueError):
            await environment.switch_scientific_to_ray(revisions)
        local = await environment.start_scientific_vision(revisions)
        with pytest.raises(ValueError):
            await environment.switch_scientific_to_ray(
                {**revisions, "debug_tenant": "c" * 40}
            )
        assert events == []
        if fail_stop:
            with pytest.raises(CommandFailure):
                await environment.switch_scientific_to_ray(revisions)
        else:
            ray = await environment.switch_scientific_to_ray(revisions)
            assert local.native.profiles == ray.native.profiles
        with pytest.raises(ValueError):
            await environment.switch_scientific_to_ray(revisions)
        with pytest.raises(ValueError):
            await environment.start_scientific_vision(revisions)

    asyncio.run(exercise())
    assert command_topics == {
        "pipeline.commands.cpu.v1": 4,
        "pipeline.commands.gpu.v1": 1,
        "pipeline.commands.causal.v1": 1,
    }
    assert events == (
        ["stop"] if fail_stop else ["stop", "remove", "journal", "ray"]
    )


def test_science_protects_only_derived_modules_under_a_new_revision() -> None:
    def authority(payload: bytes) -> dict[str, object]:
        with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
            stream = archive.extractfile("application/gol-authorities.json")
            assert stream is not None
            return _json_object(stream.read(), "GOL authority")

    original = authority(configuration_archive())
    assert (
        authority(configuration_archive(scientific=True, science_denial=True))
        == original
    )
    with pytest.raises(ValueError):
        configuration_archive(science_denial=True)
    scoped = authority(configuration_archive(scientific=True))
    assert scoped == authority(configuration_archive(scientific=True))
    revision = scoped.pop("revision")
    assert revision != original.pop("revision")
    floors = require_mapping(scoped["module_floors"], "floors")
    for module in ("science.machine", "science.river"):
        assert floors.pop(module) == dict(
            classification="Restricted",
            compartments=[],
            purposes=None,
            destinations=None,
        )
    assert scoped == original


def test_science_mount_and_classification_are_opt_in() -> None:
    override = runfile("tests/e2e/environment/scientific.yaml").read_text()
    assert "scientific-policy:/run/acquisition:ro" in override
    assert (
        "GALADRIL_ACQUISITION_POLICY_FILE: /run/acquisition/policy.json"
        in override
    )

    def floors(scientific: bool) -> dict[str, object]:
        data = configuration_archive(scientific=scientific)
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            runtime = archive.extractfile("application/gol-runtime.json")
            assert runtime is not None
            body = _json_object(runtime.read(), "GOL runtime")
            return require_mapping(body["ingress_floors"], "source floors")

    original = floors(False)
    extended = floors(True)
    for tenant in ("debug_tenant", "isolated_e2e_tenant"):
        floor = require_mapping(
            extended.pop(f"{tenant}/science"), "science floor"
        )
        assert floor["classification"] == "Restricted"
    assert extended == original


@pytest.mark.parametrize("mode", list(VisionCpuMode))
def test_science_publications_pin_both_tenants(mode: VisionCpuMode) -> None:
    revisions = {"debug_tenant": "a" * 40, "isolated_e2e_tenant": "b" * 40}
    config = e2e_environment.scientific_configuration(revisions, mode)
    assert (config.ray_journal is not None) == (mode is VisionCpuMode.RAY)
    native = config.native
    assert native.ingress["tenants"] == list(revisions)
    assert native.command_worker is not None
    assert native.causal_worker is not None
    assert native.worker["command_concurrency"] == 1
    assert native.causal_worker["command_concurrency"] == 1
    assert native.command_worker["command_concurrency"] == 2
    runtime = require_mapping(native.command_worker["runtime"], "CPU runtime")
    assert runtime["worker_limit"] == runtime["queue_capacity"] == 2
    assert runtime["capacity"] == runtime["tenant_capacity"]
    capacity = require_mapping(runtime["capacity"], "CPU budget")
    assert capacity["cpu_millis"] == 2000
    assert capacity["memory_bytes"] == 2 << 30
    assert config.limits("vision-cpu-command-worker") == (3, 4 << 30)
    expected = {
        f"{tenant}-{step}"
        for tenant in revisions
        for step in ("infer", "resolve", "sink", "discover")
    }
    assert set(native.profiles) == expected
    for worker in (native.worker, native.command_worker, native.causal_worker):
        assert worker is not None
        for binding in require_sequence(worker["publications"], "publications"):
            item = require_mapping(binding, "binding")
            tenant, step = item["tenant"], item["step"]
            assert isinstance(tenant, str)
            alias = f"{tenant}-{step}"
            expected.remove(alias)
            assert item["profile"] == alias
            assert item["revision"] == revisions[tenant]
            assert native.profiles[alias] == {
                "pipeline_id": "observations",
                "tenant_id": tenant,
                "step_id": step,
                "revision_id": revisions[tenant],
            }
    assert not expected
    with pytest.raises(ValueError):
        e2e_environment.scientific_configuration(
            {"debug_tenant": "a" * 40}, mode
        )
    with pytest.raises(ValueError):
        e2e_environment.scientific_configuration(
            {**revisions, "debug_tenant": "HEAD"}, mode
        )


@pytest.mark.parametrize("engine", ["jvm", "native"])
def test_intake_engine_provisions_one_notification_group(
    monkeypatch: pytest.MonkeyPatch, engine: str
) -> None:
    """Consumer group and Compose service stay fixed across binaries."""
    commands: list[tuple[str, ...]] = []

    async def record_run(command: tuple[str, ...], **_kwargs: object) -> str:
        commands.append(command)
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    monkeypatch.setattr(e2e_environment, "runfile", Path)
    monkeypatch.setenv("GALADRIL_E2E_INTAKE", engine)
    monkeypatch.setenv("GALADRIL_E2E_IMAGES", f"intake_{engine}")

    async def exercise() -> None:
        environment = ComposeEnvironment()
        await environment.load_images()
        await environment.start_core()

    asyncio.run(exercise())
    assert [cmd for cmd in commands if cmd[0] == "/bin/bash"] == [
        ("/bin/bash", f"tests/e2e/load_intake_{engine}.sh")
    ]
    assert commands[-1][-1] == "intake"
    assert "s3-notification" in commands[-2]
    assert "create" in commands[-2]
    assert commands[-3][-1] == "redpanda"
    monkeypatch.setenv("GALADRIL_E2E_IMAGES", "intake_jvm intake_native")
    with pytest.raises(ValueError, match="one Intake"):
        ComposeEnvironment()
    monkeypatch.setenv("GALADRIL_E2E_IMAGES", "intake_debug")
    with pytest.raises(ValueError, match="Intake image"):
        ComposeEnvironment()


def test_compose_startup_includes_cold_image_pull_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allows clean remote executors to pull dependencies before startup."""
    deadlines: list[float | None] = []

    async def record_run(_command: object, **kwargs: object) -> str:
        deadline = kwargs.get("timeout_seconds")
        deadlines.append(deadline if isinstance(deadline, float) else None)
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)

    asyncio.run(ComposeEnvironment().start_core())
    assert deadlines == [1200.0, 1200.0]


@pytest.mark.parametrize("mode", tuple(VisionCpuMode))
def test_cpu_vision_provisions_input_and_result_topics_before_starting(
    monkeypatch: pytest.MonkeyPatch,
    mode: VisionCpuMode,
) -> None:
    """Starts the fixture independently of implicit Kafka topic creation."""
    commands: list[tuple[str, ...]] = []

    async def record_run(command: tuple[str, ...], **_kwargs: object) -> str:
        commands.append(command)
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    monkeypatch.setattr(e2e_environment, "runfile", Path)
    monkeypatch.setenv("GALADRIL_E2E_IMAGES", "vision_postgres_admin")
    settings = vision_cpu_configuration(mode, "tenant", "pipeline", "a" * 32)

    asyncio.run(ComposeEnvironment().start_cpu_vision(settings))

    provision, create_topics, configuration, startup = commands
    assert provision[-1] == "vision-postgres-admin"
    assert configuration[:2] == ("docker", "run")
    assert "e2e.raw" in create_topics
    assert "pipeline.commands.gpu.v1" in create_topics
    assert "pipeline.results.v1" in create_topics
    assert "pipeline.lineage.v1" in create_topics
    assert startup[-2:] == ("vision-cpu-ingress", "vision-cpu-worker")


def test_science_progress_retains_both_lanes_without_payloads() -> None:
    query = e2e_environment.SCIENCE_EXECUTION_PROGRESS
    for marker in (
        "debug_tenant",
        "isolated_e2e_tenant",
        "retry_pending",
        "crossed_hour",
        "claim_to_update_ms",
        "p50_ms",
        "p95_ms",
        "longest_ms",
        "span_ms",
        "sink_effect_committed",
        "prepared_admission_sha256 IS NOT NULL",
        "LIMIT 96",
    ):
        assert marker in query
    assert "GROUP BY" in query
    for private in (
        "command_id",
        "correlation_id",
        "error",
        "payload",
        "result",
        "receipt",
    ):
        assert private not in query


def test_failure_artifact_keeps_pipeline_progress_without_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retain workflow progress when a timeout has no emitted failure event."""
    progress = {
        "executions": [{"step": "infer", "status": "completed", "count": 1}],
        "entity_count": 0,
        "outbox_count": 0,
    }

    async def diagnostics(
        _environment: ComposeEnvironment, name: str
    ) -> object:
        return progress if name == "pipeline" else {}

    monkeypatch.setattr(
        ComposeEnvironment, "_postgres_diagnostics", diagnostics
    )
    _stub_collector_log(monkeypatch, [])
    monkeypatch.setattr(e2e_environment, "runfile", Path)

    artifact = asyncio.run(ComposeEnvironment().failure_artifact())

    assert artifact["failure_events"] == []
    assert artifact["pipeline"] == progress


def test_cpu_timeout_reports_scoped_kafka_offsets() -> None:
    """Keep the other offset observations if one topic is unavailable."""

    class Probe:
        def get_watermark_offsets(
            self, partition: e2e_clients.TopicPartition, timeout: float
        ) -> tuple[int, int]:
            assert partition.partition == 0
            assert timeout == 1.0
            if partition.topic == "pipeline.results.v1":
                raise e2e_clients.KafkaException("unavailable")
            return (0, 3) if partition.topic == "e2e.raw" else (0, 2)

    assert e2e_clients.cpu_topic_offsets(Probe()) == {
        "s3-notification": (0, 2),
        "e2e.raw": (0, 3),
        "pipeline.commands.gpu.v1": (0, 2),
        "pipeline.results.v1": None,
        "pipeline.lineage.v1": (0, 2),
    }


@pytest.mark.parametrize(
    ("bucket", "event_name", "key", "matches"),
    [
        ("lake", "s3:ObjectCreated:Copy", "tenant%2Fraw%2Fcase.txt", True),
        (
            "lake",
            "s3:ObjectCreated:Copy",
            "tenant%2F_registry%2Fcase.txt",
            False,
        ),
        ("staging", "s3:ObjectCreated:Copy", "tenant%2Fraw%2Fcase.txt", False),
        ("lake", "s3:ObjectRemoved:Delete", "tenant%2Fraw%2Fcase.txt", False),
    ],
)
def test_cpu_notification_matches_only_promoted_object(
    bucket: str, event_name: str, key: str, matches: bool
) -> None:
    """Distinguish the benchmark observation from control-plane writes."""
    payload = json.dumps(
        {
            "Records": [
                {
                    "eventName": event_name,
                    "s3": {"bucket": {"name": bucket}, "object": {"key": key}},
                }
            ]
        }
    ).encode("utf-8")
    assert (
        e2e_clients.cpu_notification_matches(payload, "tenant/raw/case.txt")
        is matches
    )


@pytest.mark.parametrize("live_admission", [False, True])
def test_cpu_ingress_proof_requires_released_kafka_lineage(
    live_admission: bool,
) -> None:
    """The broker proof retains the handoff and excludes the live admission."""
    key = "debug_tenant/raw/default/observation.txt"
    identity = "debug_tenant/e2e_pipeline/revision"
    command = e2e_clients.PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="debug_tenant",
        pipeline=identity,
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
        admission="live-admission" if live_admission else None,
        lineage=None if live_admission else "durable-handoff",
        payload={"record": {"storage_path": f"s3://lake/{key}"}},
    )
    if live_admission:
        with pytest.raises(
            e2e_clients.PipelineExecutionError, match="released source"
        ):
            e2e_clients.require_cpu_ingress_command(command, identity, key)
    else:
        e2e_clients.require_cpu_ingress_command(command, identity, key)


_PROMOTED_KEY = "debug_tenant/raw/default/observation.txt"
_PROMOTION = (
    b'{"Records":[{"eventName":"s3:ObjectCreated:Copy","s3":'
    b'{"bucket":{"name":"lake"},"object":'
    b'{"key":"debug_tenant%2Fraw%2Fdefault%2Fobservation.txt"}}}]}'
)
_TRACE_PARENT = "00-" + "ab" * 16 + "-" + "cd" * 8 + "-01"
_PREVIOUS = e2e_clients.CpuIngressEvidence(50, 7, 9, 3, 35)
_DELIVERY_HEADERS = (
    ("galadril-tenant-id", b"debug_tenant"),
    ("galadril-pipeline-id", b"e2e_pipeline"),
    ("galadril-pipeline-revision", b"revision"),
    ("galadril-ingestion-mac", bytes(32)),
)


@dataclass(frozen=True)
class _BrokerRecord:
    position: int | None
    body: bytes | None
    stream: str = "s3-notification"
    milliseconds: int = 100
    observation: bytes | None = None
    failure: str | None = None

    def offset(self) -> int | None:
        return self.position

    def value(self) -> bytes | None:
        return self.body

    def error(self) -> str | None:
        return self.failure

    def topic(self) -> str:
        return self.stream

    def timestamp(self) -> tuple[int, int]:
        return 1, self.milliseconds

    def key(self) -> bytes | None:
        return self.observation

    def headers(self) -> list[tuple[str, bytes]]:
        return [
            *_DELIVERY_HEADERS,
            ("ce_specversion", b"1.0"),
            ("ce_id", self.observation or b""),
            ("ce_source", b"urn:galadril:intake"),
            ("ce_type", b"io.galadril.ingestion.observation.v1"),
            ("content-type", b"application/avro"),
            ("traceparent", _TRACE_PARENT.encode()),
        ]


class _PartitionProbe:
    """Provide one finite stream and capture seeks without contacting Kafka."""

    def __init__(
        self,
        records: Sequence[_BrokerRecord | None],
        *,
        window: tuple[int, int] | None = (0, 100),
        raw: int = 10,
        commands: int = 4,
    ) -> None:
        self.records = iter(records)
        self.bounds: dict[str, tuple[int, int] | None] = {
            "s3-notification": window,
            "e2e.raw": (0, raw),
            "pipeline.commands.gpu.v1": (0, commands),
        }
        self.seeks: dict[str, int] = {}
        self.closed = False

    def connect(self, options: Mapping[str, object]) -> _PartitionProbe:
        assert options["enable.auto.commit"] is False
        assert options["allow.auto.create.topics"] is False
        return self

    def get_watermark_offsets(
        self, partition: e2e_clients.TopicPartition, timeout: float
    ) -> tuple[int, int] | None:
        assert partition.partition == 0 and timeout > 0
        return self.bounds.get(partition.topic)

    def assign(self, partitions: Sequence[e2e_clients.TopicPartition]) -> None:
        assert all(p.partition == 0 for p in partitions)
        self.seeks = {p.topic: p.offset for p in partitions}

    def poll(self, timeout: float) -> _BrokerRecord | None:
        assert 0 < timeout <= 0.5
        try:
            return next(self.records)
        except StopIteration:
            pytest.fail("Consumer read past the fixture evidence")

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("initial", [True, False])
def test_notification_boundary_tracks_the_exact_message(
    monkeypatch: pytest.MonkeyPatch, initial: bool
) -> None:
    """Ignore errors, tombstones and unrelated copies in a bounded window."""
    broker = _PartitionProbe(
        [
            None,
            _BrokerRecord(36, _PROMOTION, failure="unavailable"),
            _BrokerRecord(None, _PROMOTION),
            _BrokerRecord(37, None),
            _BrokerRecord(51, _PROMOTION.replace(b"default", b"foreign")),
            _BrokerRecord(52, _PROMOTION),
        ],
        raw=0 if initial else 10,
        commands=0 if initial else 4,
    )
    monkeypatch.setattr(e2e_clients, "Consumer", broker.connect)
    previous = None if initial else _PREVIOUS
    end = asyncio.run(
        e2e_clients.notification_boundary(_PROMOTED_KEY, previous)
    )
    assert end == 53
    assert broker.seeks == {"s3-notification": 36}
    assert broker.closed


@pytest.mark.parametrize(
    ("window", "first"),
    [(None, None), ((5, 5), None), ((8, 10), 8), ((0, 100), 36)],
)
def test_notification_boundary_rejects_missing_or_late_evidence(
    monkeypatch: pytest.MonkeyPatch,
    window: tuple[int, int] | None,
    first: int | None,
) -> None:
    """A later arrival cannot retroactively satisfy the earlier snapshot."""
    records: list[_BrokerRecord] = []
    if first is not None and window is not None:
        records.append(_BrokerRecord(window[1], _PROMOTION))
    broker = _PartitionProbe(records, window=window)
    monkeypatch.setattr(e2e_clients, "Consumer", broker.connect)
    with pytest.raises(LookupError, match="Missing test notification"):
        asyncio.run(e2e_clients.notification_boundary(_PROMOTED_KEY, None))
    assert broker.seeks == ({} if first is None else {"s3-notification": first})
    assert broker.closed


@pytest.mark.parametrize(("raw", "commands"), [(11, 4), (10, 5), (9, 4)])
def test_notification_boundary_rejects_changed_output_watermarks(
    monkeypatch: pytest.MonkeyPatch, raw: int, commands: int
) -> None:
    broker = _PartitionProbe(
        [_BrokerRecord(52, _PROMOTION)], raw=raw, commands=commands
    )
    monkeypatch.setattr(e2e_clients, "Consumer", broker.connect)
    with pytest.raises(AssertionError, match="Unexpected delivery"):
        asyncio.run(e2e_clients.notification_boundary(_PROMOTED_KEY, _PREVIOUS))
    assert broker.closed


@pytest.mark.parametrize(
    "changed",
    [
        None,
        "record_id",
        "tenant_id",
        "source",
        "lineage.idempotency_key",
        "lineage.correlation_id",
        "lineage.traceparent",
        "raw_payload.content",
        "raw_payload.authz.gol_admission",
        "payload_ref.hash_algorithm",
        "payload_ref.content_hash",
        "payload_ref.size_bytes",
    ],
)
def test_ingress_proof_requires_the_original_bytes_and_lineage(
    monkeypatch: pytest.MonkeyPatch, changed: str | None
) -> None:
    """Verify every recorded claim independently, including UTF-8 byte length."""
    pipeline = "debug_tenant/e2e_pipeline/revision"
    content = "mesure étalon"
    body = content.encode()
    source = uuid5(NAMESPACE_URL, f"source-object:s3://lake/{_PROMOTED_KEY}#v1")
    key = str(uuid5(NAMESPACE_URL, f"observation:{source}:0"))

    async def head(path: str) -> e2e_clients.S3ObjectEvidence:
        assert path == _PROMOTED_KEY
        return e2e_clients.S3ObjectEvidence({}, {}, '"v1"')

    command = e2e_clients.PipelineCommand(
        correlation_id=uuid4(),
        tenant_id="debug_tenant",
        pipeline=pipeline,
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.GPU,
        lineage="durable-handoff",
        payload={
            "record": {
                "storage_path": f"s3://lake/{_PROMOTED_KEY}",
                "record_id": key,
                "tenant_id": "debug_tenant",
                "source": "e2e_text",
                "raw_payload": {"content": content, "authz": {}},
                "lineage": {
                    "idempotency_key": key,
                    "correlation_id": str(source),
                    "traceparent": _TRACE_PARENT,
                },
                "payload_ref": {
                    "hash_algorithm": "SHA256",
                    "content_hash": hashlib.sha256(body).hexdigest(),
                    "size_bytes": len(body),
                },
            }
        },
    )
    if changed:
        *parents, field = changed.split(".")
        target = require_mapping(command.payload["record"], "record")
        for parent in parents:
            target = require_mapping(target[parent], parent)
        target[field] = len(content) if field == "size_bytes" else "other"

    broker = _PartitionProbe(
        [
            _BrokerRecord(52, _PROMOTION),
            _BrokerRecord(
                10, b"\0\0\0\0\x07\xff", "e2e.raw", 125, key.encode()
            ),
            _BrokerRecord(
                4,
                command.model_dump_json().encode(),
                "pipeline.commands.gpu.v1",
            ),
        ]
    )
    monkeypatch.setattr(e2e_clients, "Consumer", broker.connect)
    monkeypatch.setattr(e2e_clients, "read_s3_object", head)
    operation = e2e_clients.consume_cpu_ingress(
        pipeline, _PROMOTED_KEY, body, previous=_PREVIOUS
    )
    if changed:
        with pytest.raises(
            e2e_clients.PipelineExecutionError, match="changed the observation"
        ):
            asyncio.run(operation)
    else:
        assert asyncio.run(operation) == e2e_clients.CpuIngressEvidence(
            52, 7, 10, 4, 25
        )
    assert broker.seeks == {
        "s3-notification": 51,
        "e2e.raw": 10,
        "pipeline.commands.gpu.v1": 4,
    }
    assert broker.closed


def test_bronze_wire_requires_exact_binary_cloud_event() -> None:
    """Reject ambiguous trust, cross-tenant inputs and JSON transport changes."""
    identity = "debug_tenant/e2e_pipeline/revision"
    key = b"39a9b829-1662-5e55-b21c-23228a28f553"
    value = b"\0\0\0\0\x01\xff"
    headers = _BrokerRecord(0, value, "e2e.raw", observation=key).headers()
    headers = [header for header in headers if header[0] != "traceparent"]

    def validate(
        entries: list[tuple[str, bytes]], payload: bytes = value
    ) -> int:
        return e2e_clients.require_bronze_frame(
            identity, key, key, payload, entries
        )

    assert validate(headers) == 1
    with pytest.raises(e2e_clients.PipelineExecutionError):
        validate(list(_DELIVERY_HEADERS))
    with pytest.raises(e2e_clients.PipelineExecutionError):
        e2e_clients.require_bronze_frame(
            identity, key, key, value, dict(headers)
        )
    for index, (name, data) in enumerate(headers):
        before, after = headers[:index], headers[index + 1 :]
        for entries in (
            before + after,
            [*before, (name, b"other"), *after],
            [*headers, (name.upper(), data)],
        ):
            with pytest.raises(e2e_clients.PipelineExecutionError):
                validate(entries)
    for payload in (b"", b"{}", b"AAAAAAH/", bytes(6)):
        with pytest.raises(e2e_clients.PipelineExecutionError):
            validate(headers, payload)
    with pytest.raises(e2e_clients.PipelineExecutionError):
        validate([*headers, ("ce_other", b"untrusted")])
    with pytest.raises(e2e_clients.PipelineExecutionError):
        e2e_clients.require_bronze_frame(
            identity, key, b"foreign", value, headers
        )


def test_cpu_intake_group_progress_limits_fields() -> None:
    """Keep the exact notification partition and omit broker member identities."""
    output = json.dumps(
        [
            {
                "group_name": "galadril-e2e",
                "members": 1,
                "members_details": [{"host": "private-host"}],
                "partitions": [
                    {
                        "topic": "other",
                        "partition": 0,
                        "current_offset": 99,
                        "log_end_offset": 99,
                    },
                    {
                        "topic": "s3-notification",
                        "partition": 0,
                        "current_offset": 4,
                        "log_end_offset": 17,
                    },
                ],
            }
        ]
    )
    assert e2e_environment.intake_group_progress(output) == {
        "members": 1,
        "committed_offset": 4,
    }


def test_cpu_intake_failure_reasons_drop_payload_and_instance_ids() -> None:
    """Only vetted metric dimensions survive, once per cumulative series."""
    from intake_telemetry import IntakeCheckpoint

    def export(operation: str, outcome: str, count: int) -> str:
        return _operation_export(
            20,
            count,
            instance="private-host",
            operation=operation,
            outcome=outcome,
        )

    checkpoint = IntakeCheckpoint.capture(
        [
            export("publish", "error", 1),
            export("publish", "error", 2),
            export("inspect", "retry", 1),
            export("read", "denied", 1),
            export("transfer", "success", 3),
        ],
        "native",
    )
    assert checkpoint.failure_stages() == {
        "publish.error": 2,
        "inspect.retry": 1,
        "read.denied": 1,
    }
    with pytest.raises(AssertionError) as failure:
        IntakeCheckpoint.capture([export("private-key", "error", 1)], "native")
    assert "private-key" not in str(failure.value)


@pytest.mark.parametrize("state", ["restarting 1", "exited 0", "running 1"])
def test_vision_ingress_startup_rejects_restarts(
    monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    container = "a" * 12

    async def record_run(command: tuple[str, ...], **_kwargs: object) -> str:
        if command[:2] == ("docker", "inspect"):
            assert command[-1] == container
            return f"{state} 3000000000 4294967296"
        assert command[-4:] == ("ps", "--all", "--quiet", "vision-cpu-ingress")
        return container

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    with pytest.raises(
        AssertionError, match="runtime state for vision-cpu-ingress"
    ):
        asyncio.run(ComposeEnvironment().streaming_vision_ingress_ready())


def test_vision_ingress_ready_requires_the_structured_startup_event(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container = "a" * 12
    body = {"stringValue": "Vision source ingress ready"}
    records = [
        {"eventName": "unexpected", "body": body},
        {
            "eventName": "service.ready",
            "body": {"stringValue": "Another service ready"},
        },
    ]

    async def record_run(command: tuple[str, ...], **_kwargs: object) -> str:
        if command[:2] == ("docker", "inspect"):
            assert command[-1] == container
            return "running 0 3000000000 4294967296"
        if command[-3] == "cp":
            assert command[-2] == "otel-collector:/tmp/galadril-e2e-logs.jsonl"
            Path(command[-1]).write_text(
                "service.ready Vision source ingress ready\n"
                + json.dumps(
                    {"resourceLogs": [{"scopeLogs": [{"logRecords": records}]}]}
                ),
                encoding="utf-8",
            )
            return ""
        assert command[-4:] == ("ps", "--all", "--quiet", "vision-cpu-ingress")
        return container

    monkeypatch.setattr(e2e_environment, "_run", record_run)

    async def exercise() -> None:
        environment = ComposeEnvironment()
        assert await environment.streaming_vision_ingress_ready() is None
        records.append({"eventName": "service.ready", "body": body})
        assert await environment.streaming_vision_ingress_ready() is True

    asyncio.run(exercise())


def test_streaming_vision_workers_preserve_the_started_ingress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[tuple[str, ...]] = []
    revision = "a" * 32

    async def record_run(command: tuple[str, ...], **kwargs: object) -> str:
        commands.append(command)
        if command[:2] == ("docker", "run"):
            payload = kwargs.get("input_bytes")
            assert isinstance(payload, bytes)
            with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
                assert set(archive.getnames()) == {
                    "vision-cpu-worker.json",
                    "vision-cpu-profiles.json",
                }
                profile_file = archive.extractfile("vision-cpu-profiles.json")
                assert profile_file is not None
                profiles = _json_object(
                    profile_file.read(), "scientific profiles"
                )
                profile = require_mapping(
                    profiles["cpu-inference"], "inference profile"
                )
                assert profile["revision_id"] == revision
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    settings = vision_cpu_configuration(
        VisionCpuMode.LOCAL, "tenant", "pipeline", revision
    )
    asyncio.run(ComposeEnvironment().start_streaming_vision_workers(settings))

    install, startup = commands
    assert install[:2] == ("docker", "run")
    assert startup[-3:] == ("up", "--detach", "vision-cpu-worker")


def test_compose_diagnostics_and_cleanup_have_recovery_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allows an overloaded daemon to report and remove failed services."""
    deadlines: list[float | None] = []

    async def record_run(_command: object, **kwargs: object) -> str:
        deadline = kwargs.get("timeout_seconds")
        deadlines.append(deadline if isinstance(deadline, float) else None)
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)
    environment = ComposeEnvironment()

    async def exercise() -> None:
        await environment.logs()
        await environment.close()

    asyncio.run(exercise())
    assert deadlines
    assert set(deadlines) == {90.0}


def test_compose_diagnostics_expose_outbox_worker_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keeps terminal E2E failures actionable without runner access."""
    commands: list[tuple[str, ...]] = []

    async def record_run(command: Sequence[str], **_kwargs: object) -> str:
        commands.append(tuple(command))
        return ""

    monkeypatch.setattr(e2e_environment, "_run", record_run)

    asyncio.run(ComposeEnvironment().logs())

    rendered = "\n".join(" ".join(command) for command in commands)
    assert "attempts" in rendered
    assert "next_retry_at" in rendered
    assert "rolbypassrls" in rendered
    assert "application_name" in rendered
    assert "find /tmp/ray" not in rendered
    assert "worker-*.err" in rendered
    assert commands[-1][-2].endswith(":/tmp/galadril-e2e-logs.jsonl")


def _stub_collector_log(
    monkeypatch: pytest.MonkeyPatch, lines: Sequence[str]
) -> None:
    """Supply collector output at the Compose copy boundary."""

    async def copy_log(command: Sequence[str], **_kwargs: object) -> str:
        assert command[-3] == "cp"
        assert command[-2] == "otel-collector:/tmp/galadril-e2e-logs.jsonl"
        Path(command[-1]).write_text("\n".join(lines), encoding="utf-8")
        return ""

    monkeypatch.setattr(e2e_environment, "_run", copy_log)


@pytest.mark.parametrize(
    ("case", "stage"),
    [
        ("matching", "gateway live_binding"),
        ("wrong", "unknown"),
        ("missing", "unknown"),
    ],
)
def test_review_failure_retains_the_exact_effect_denial(
    monkeypatch: pytest.MonkeyPatch, case: str, stage: str
) -> None:
    """Refused requests stay refused. Never emit a foreign trace or raw header."""
    occurrence = str(uuid4())
    other = str(uuid4()) if case == "wrong" else occurrence
    batch = _resolution_batch("wrong_code", other)

    async def transport(command: Sequence[str], **_options: object) -> str:
        if command[-3] == "cp":
            if case != "missing":
                Path(command[-1]).write_text(
                    _resolution_copy(batch, "prior", 1), encoding="utf-8"
                )
            return ""
        assert command[-2:] == ("effect", "review")
        return "denied/" + occurrence

    async def flush(delay: float) -> None:
        assert delay == 6.0

    monkeypatch.setattr(e2e_environment, "_run", transport)
    monkeypatch.setattr(e2e_environment.asyncio, "sleep", flush)
    with pytest.raises(CommandFailure) as failure:
        asyncio.run(
            ComposeEnvironment().review_request("effect", {"effects": []})
        )
    assert str(failure.value) == f"{stage} — GOL worker effect returned 403"


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        ("dependencies", "dependencies"),
        ("provenance", "provenance"),
        ("admission", "admission"),
        ("unknown", None),
    ],
)
def test_review_denial_requires_the_predicted_phase(
    reported: str, expected: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An expired command or ambiguous telemetry cannot pass either control."""
    occurrence = str(uuid4())
    batch = _resolution_batch("wrong_code", occurrence)

    async def transport(command: Sequence[str], **_options: object) -> str:
        if command[-3] == "cp":
            payload = _resolution_copy(batch, "prior", 1)
            Path(command[-1]).write_text(
                payload.replace('"live_binding"', json.dumps(reported)),
                encoding="utf-8",
            )
            return ""
        assert command[-2:] == ("effect", "review")
        return "denied/" + occurrence

    async def flush(delay: float) -> None:
        assert delay == 6.0

    monkeypatch.setattr(e2e_environment, "_run", transport)
    monkeypatch.setattr(e2e_environment.asyncio, "sleep", flush)
    with pytest.raises(CommandFailure) as failure:
        asyncio.run(
            ComposeEnvironment().review_request("effect", {"effects": []})
        )
    denied = failure.value
    assert isinstance(denied, e2e_environment.ReviewDenied)
    assert denied.phase == expected
    for phase in ("dependencies", "provenance"):
        if expected == phase:
            denied.require_phase(phase)
        else:
            with pytest.raises(AssertionError):
                denied.require_phase(phase)


def test_review_preserves_the_worker_numeric_wire(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gateway authenticates all proposal numbers, including unread fields."""
    body = {
        "effects": [
            {
                "proposal": {
                    "licorne_residual": 1.0e-7,
                    "resolution_scores": [1.0e-5, 0.125, -0.0],
                }
            }
        ]
    }
    sent: list[bytes] = []

    async def transport(
        command: Sequence[str], *, input_bytes: bytes, **_options: object
    ) -> str:
        assert command[-2:] == ("effect", "review")
        sent.append(input_bytes)
        return "{}"

    monkeypatch.setattr(e2e_environment, "_run", transport)
    asyncio.run(ComposeEnvironment().review_request("effect", body))
    assert sent == [orjson.dumps(body)]


def _resolution_batch(case: str, occurrence: str) -> dict[str, object]:
    """Build the Gateway records and any conflicting correlation evidence."""
    owner: dict[str, object] = {
        "eventName": "galadril.gol.worker.failed",
        "traceId": "ab" * 16,
        "spanId": "01" * 8,
        "attributes": _attributes(
            {
                "galadril.error.code": "access_denied"
                if case == "wrong_code"
                else "unavailable",
                "galadril.error.occurrence_id": str(uuid4())
                if case == "wrong_occurrence"
                else occurrence,
            }
        ),
    }
    effect: dict[str, object] = {
        "traceId": "cd" * 16 if case == "wrong_trace" else owner["traceId"],
        "spanId": "02" * 8 if case == "wrong_span" else owner["spanId"],
        "attributes": _attributes(
            {
                "event.name": "gol.worker.effect.denied",
                "phase": "private"
                if case == "unknown_phase"
                else "live_binding",
                "reason": "Unavailable",
                "archive_error": {
                    "private": "private",
                    "timeout": "Some(Timeout)",
                }.get(case, "Some(Expired)"),
            }
        ),
    }
    records = [effect, owner]
    if case in {"duplicate_attribute", "duplicate_typed_attribute"}:
        duplicate = _attributes({"galadril.error.occurrence_id": occurrence})
        if case == "duplicate_typed_attribute":
            duplicate[0]["value"] = {"intValue": "1"}
        records.append(
            {
                **owner,
                "attributes": [
                    *require_sequence(owner["attributes"], "owner attributes"),
                    *duplicate,
                ],
            }
        )
    if case == "no_span":
        del owner["spanId"]
    if case == "two_phases":
        records.append(effect)
    if case == "two_owners":
        records.append({**owner, "spanId": "03" * 8})
    service = "other" if case == "wrong_service" else "galadril-gateway"
    return {
        "resource": {"attributes": _attributes({"service.name": service})},
        "scopeLogs": [{"logRecords": records}],
    }


def _resolution_copy(
    batch: Mapping[str, object], case: str, copies: int
) -> str:
    """Render one collector snapshot, including delayed or damaged output."""
    payload = json.dumps({"resourceLogs": [batch]}) + "\n"
    if (copies == 1 and case != "prior") or case == "empty":
        payload = ""
    elif case == "truncated":
        payload += payload[:-4]
    elif case == "duplicate_json":
        payload += '{"resourceLogs": [],"resourceLogs": []}\n'
    elif case == "corrupt_batch":
        payload += '{"resourceLogs": [null]}\n'
    elif case == "oversize":
        payload += " " * (4 * 1024 * 1024) + "\n"
    elif case == "no_delimiter":
        payload = payload.rstrip()
    return payload


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("expired", "begin live_binding expired"),
        ("timeout", "begin live_binding timeout"),
        ("private", "begin live_binding unknown"),
        ("wrong_trace", "gateway_only"),
        ("wrong_span", "gateway_only"),
        ("unknown_phase", "unknown_phase"),
        ("two_phases", "ambiguous_phase"),
        ("two_owners", "ambiguous_gateway"),
        ("no_span", "span_missing"),
        ("wrong_service", "gateway_missing"),
        ("wrong_code", "gateway_missing"),
        ("wrong_occurrence", "gateway_missing"),
        ("empty", "gateway_missing"),
        ("copy_failed", "collector_missing"),
        ("prior", "begin live_binding expired"),
        ("partial_copy", "collector_missing"),
        ("truncated", "collector_invalid"),
        ("duplicate_json", "collector_invalid"),
        ("corrupt_batch", "collector_invalid"),
        ("duplicate_attribute", "collector_invalid"),
        ("duplicate_typed_attribute", "collector_invalid"),
        ("oversize", "collector_limit"),
        ("no_delimiter", "collector_invalid"),
        ("two_rows", "ambiguous_ledger"),
        ("invalid", "ledger_missing"),
        ("probe_failure", "probe_failed"),
    ],
)
def test_resolve_failure_matches_only_the_late_gateway_span(
    monkeypatch: pytest.MonkeyPatch, case: str, expected: str
) -> None:
    """Preserve the original snapshot and never publish private fields."""
    occurrence = str(uuid4())
    progress = {
        "executions": [
            {
                "step": "resolve",
                "status": "failed",
                "count": 2 if case == "two_rows" else 1,
            }
        ]
    }
    batch = _resolution_batch(case, occurrence)
    copies = 0

    async def diagnostics(
        _environment: ComposeEnvironment, name: str
    ) -> object:
        if name == "resolution":
            if case == "probe_failure":
                raise RuntimeError("private")
            return "private" if case == "invalid" else occurrence
        return progress if name == "pipeline" else {}

    async def copy_log(command: Sequence[str], **options: object) -> str:
        nonlocal copies
        assert command[-3] == "cp"
        copies += 1
        path = Path(command[-1])
        if copies > 1 and case == "copy_failed":
            return ""
        payload = _resolution_copy(batch, case, copies)
        path.write_text(payload, encoding="utf-8")
        if case == "partial_copy" and copies > 1 and options.get("check", True):
            raise CommandFailure("private")
        return ""

    async def wait_for_batch(delay: float) -> None:
        assert delay == 6.0

    monkeypatch.setattr(
        ComposeEnvironment, "_postgres_diagnostics", diagnostics
    )
    monkeypatch.setattr(e2e_environment, "_run", copy_log)
    monkeypatch.setattr(e2e_environment.asyncio, "sleep", wait_for_batch)
    artifact = asyncio.run(ComposeEnvironment().failure_artifact())
    if case == "prior":
        assert artifact["failure_events"] == [
            {
                "event": "galadril.gol.worker.failed",
                "code": ErrorCode.UNAVAILABLE,
                "occurrence_id": occurrence,
                "trace_id": "ab" * 16,
            }
        ]
    else:
        assert artifact["failure_events"] == []
    assert artifact["pipeline"] == progress
    assert artifact.get("resolution_evidence") == expected
    assert copies == (
        1 if case in {"two_rows", "invalid", "probe_failure"} else 2
    )
    for private in (occurrence, "private", "ab" * 16, "01" * 8):
        assert private not in json.dumps(artifact["resolution_evidence"])
        if case != "prior":
            assert private not in json.dumps(artifact)


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("policy", "gateway pinned_policy Transfer Relationship"),
        ("wrong-span", "gateway pinned_policy"),
        ("wrong-trace", "gateway pinned_policy"),
        ("wrong-occurrence", None),
        ("wrong-service", None),
        ("unknown", "gateway pinned_policy"),
        ("conflict", "gateway pinned_policy"),
        ("dependency", "gateway dependencies Relationship"),
        ("invariant", "gateway write_invariant Relationship"),
        (
            "write-down",
            "gateway write_invariant Flow WriteDown symbol identity_state fresh same_generation",
        ),
        ("bad-proposal", "gateway write_proposal_validation InvalidJson"),
        ("private-proposal", "gateway write_proposal_validation"),
        ("other-proposal", "gateway write_proposal_validation"),
        ("foreign-write", "gateway write_invariant Flow"),
        ("conflict-write", "gateway write_invariant Flow"),
        ("unknown-write", "gateway write_invariant Flow"),
        ("read-snapshot", "gateway relationship_revision"),
        ("unknown-stage", "gateway"),
        ("foreign-stage", "gateway write_invariant"),
        ("late-policy", "gateway pinned_policy Transfer Relationship"),
        ("late-owner", None),
        ("checkpoint", "gateway checkpoint"),
        ("resume", "gateway resume"),
        ("open", "gateway open"),
    ],
)
def test_trial_denial_requires_exact_gateway_evidence(
    monkeypatch: pytest.MonkeyPatch, case: str, expected: str | None
) -> None:
    """Parallel resolved rows must never borrow another command's denial."""
    failure = Failure(code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER)
    span = "01" * 8
    identity = uuid4() if case == "wrong-occurrence" else failure.occurrence_id

    def event(
        name: str, parent: str, fields: dict[str, str]
    ) -> dict[str, object]:
        return {
            "traceId": "ab" * 16,
            "spanId": parent,
            "eventName": name,
            "attributes": _attributes(fields),
        }

    policy = {
        "event.name": "gol.worker.policy.denied",
        "operation": "Transfer",
        "reason": "private actor" if case == "unknown" else "Relationship",
        "archive": "pinned",
    }
    phase = {
        "dependency": "dependencies",
        "invariant": "write_invariant",
        "read-snapshot": "relationship_revision",
        "unknown-stage": "private stage",
        "foreign-stage": "write_invariant",
    }.get(case, "pinned_policy")
    if case in {"dependency", "invariant"}:
        policy = {
            "event.name": f"gol.worker.{case}.denied",
            "reason": "Relationship",
        }
    entries = [
        event("", "02" * 8 if case == "wrong-span" else span, policy),
        event(
            "",
            span,
            {
                "event.name": "gol.worker.effect.denied",
                "phase": phase,
            },
        ),
        event(
            "galadril.gol.worker.failed",
            span,
            {
                "galadril.error.code": "access_denied",
                "galadril.error.occurrence_id": str(identity),
            },
        ),
    ]
    if case in {"checkpoint", "resume", "open"}:
        entries[1] = event(
            "", span, {"event.name": f"gol.worker.{case}.denied"}
        )
    if case.endswith("-proposal"):
        entries[0] = event(
            "",
            "02" * 8 if case == "other-proposal" else span,
            {
                "event.name": "gol.worker.write_contract.denied",
                "reason": "private value"
                if case == "private-proposal"
                else "InvalidJson",
            },
        )
        entries[1] = event(
            "",
            span,
            {
                "event.name": "gol.worker.effect.denied",
                "phase": "write_proposal_validation",
            },
        )
    if case == "write-down" or case.endswith("-write"):
        entries[0] = event(
            "",
            span,
            {
                "event.name": "gol.worker.invariant.denied",
                "reason": "Flow",
                "write_scope": "identity_state",
                "input_receipt": "fresh",
                "reader": "same_generation",
            },
        )
        entries[1] = event(
            "",
            span,
            {
                "event.name": "gol.worker.effect.denied",
                "phase": "write_invariant",
            },
        )
        detail = {
            "event.name": "gol.authorization.write.denied",
            "reason": "private name"
            if case == "unknown-write"
            else "WriteDown",
            "operation": "Write",
            "target_kind": "symbol",
        }
        entries.append(
            event("", "02" * 8 if case == "foreign-write" else span, detail)
        )
        if case == "conflict-write":
            entries.append(event("", span, {**detail, "reason": "Restriction"}))
    if case == "wrong-trace":
        entries[0]["traceId"] = "cd" * 16
    if case == "conflict":
        entries.append(event("", span, {**policy, "reason": "Cedar"}))
    service = (
        "galadril-vision" if case == "wrong-service" else "galadril-gateway"
    )
    batch = {
        "resource": {"attributes": _attributes({"service.name": service})},
        "scopeLogs": [{"logRecords": entries}],
    }

    async def diagnostics(
        _environment: ComposeEnvironment, _name: str
    ) -> object:
        return {}

    monkeypatch.setattr(
        ComposeEnvironment, "_postgres_diagnostics", diagnostics
    )
    initial = batch
    if case == "late-policy":
        initial = {
            **batch,
            "scopeLogs": [{"logRecords": entries[-1:]}],
        }
    _stub_collector_log(monkeypatch, [json.dumps({"resourceLogs": [initial]})])
    environment = ComposeEnvironment()
    first = asyncio.run(environment.trial_denial(failure))
    if case == "late-policy":
        assert first == "gateway"
    elif case == "late-owner":
        assert first == "gateway pinned_policy Transfer Relationship"
        entries.append({**entries[-1], "spanId": "03" * 8})
    else:
        assert first == expected
    _stub_collector_log(monkeypatch, [json.dumps({"resourceLogs": [batch]})])
    artifact = asyncio.run(environment.failure_artifact())
    assert artifact.get("trial_decision") == expected
    if expected is not None:
        _stub_collector_log(monkeypatch, [])
        cleared = asyncio.run(environment.failure_artifact())
        assert "trial_decision" not in cleared
        assert asyncio.run(environment.trial_denial(failure)) is None


def test_science_denial_requires_one_end_to_end_occurrence() -> None:
    """No parallel delivery, missing parent or scheduled retry proves a decision."""
    failure = Failure(code=ErrorCode.ACCESS_DENIED, phase=VisionPhase.HANDLER)
    worker = e2e_environment.PipelineFailureEvent(
        event=e2e_environment.EVENT_GOL_WORKER_FAILED,
        code=failure.code,
        occurrence_id=str(failure.occurrence_id),
        trace_id="ab" * 16,
    )
    handler = e2e_environment.PipelineFailureEvent(
        event=e2e_environment.EVENT_VISION_STEP_FAILED,
        code=failure.code,
        occurrence_id=str(failure.occurrence_id),
        trace_id="ab" * 16,
        phase=VisionPhase.HANDLER,
        attempt=0,
    )
    result = handler.copy()
    result.update(phase=VisionPhase.RESULT, retry_scheduled=False)
    foreign = worker.copy()
    foreign["occurrence_id"] = str(uuid4())
    matches = e2e_environment.resolution_trace_matches
    assert matches([result, worker, handler, foreign], failure)
    assert not matches([worker, handler], failure)
    assert not matches([foreign, handler, result], failure)
    assert not matches([worker, worker, handler, result], failure)
    worker["trace_id"] = "cd" * 16
    assert not matches([worker, handler, result], failure)
    worker["trace_id"] = "ab" * 16
    result["retry_scheduled"] = True
    assert not matches([worker, handler, result], failure)


def test_pipeline_diagnostics_retain_only_structured_failure_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    occurrence = str(uuid4())
    attributes = {
        "galadril.error.code": {"stringValue": "access_denied"},
        "galadril.error.occurrence_id": {"stringValue": occurrence},
        "galadril.vision.phase": {"stringValue": "handler"},
        "galadril.pipeline.attempt": {"intValue": "1"},
        "galadril.vision.retry_scheduled": {"boolValue": False},
        "galadril.audit.principal_id": {"stringValue": "private actor"},
    }
    entries = [
        {
            "eventName": "galadril.vision.step.failed",
            "traceId": base64.b64encode(bytes.fromhex("ab" * 16)).decode(),
            "body": {"stringValue": "private receipt"},
            "attributes": [
                {"key": key, "value": value}
                for key, value in attributes.items()
            ],
        },
        {"eventName": "galadril.audit.authorization.decided"},
    ]
    logs = json.dumps(
        {"resourceLogs": [{"scopeLogs": [{"logRecords": entries}]}]}
    )
    _stub_collector_log(monkeypatch, (logs, "partial {"))
    assert asyncio.run(ComposeEnvironment().pipeline_failure_events()) == [
        {
            "event": "galadril.vision.step.failed",
            "code": ErrorCode.ACCESS_DENIED,
            "occurrence_id": occurrence,
            "trace_id": "ab" * 16,
            "phase": VisionPhase.HANDLER,
            "attempt": 1,
            "retry_scheduled": False,
        }
    ]


@pytest.mark.parametrize(
    "case",
    ("complete", "missing-phase", "unrelated", "split-trace", "private-trace"),
)
def test_pipeline_failure_correlation_accepts_otlp_trace_ids(
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """The ingestion assertion joins the native origin and confirmed result phases to the dead letter."""
    failure = Failure(code=ErrorCode.INTERNAL, phase=VisionPhase.EXECUTE)
    observed_id = uuid4() if case == "unrelated" else failure.occurrence_id
    entries: list[dict[str, object]] = []
    for phase in (
        VisionPhase.EXECUTE,
        VisionPhase.RESULT,
    ):
        if case == "missing-phase" and phase is VisionPhase.RESULT:
            continue
        attributes: list[dict[str, object]] = [
            {
                "key": "galadril.error.code",
                "value": {"stringValue": failure.code},
            },
            {
                "key": "galadril.error.occurrence_id",
                "value": {"stringValue": str(observed_id)},
            },
            {"key": "galadril.vision.phase", "value": {"stringValue": phase}},
            {"key": "galadril.pipeline.attempt", "value": {"intValue": "0"}},
        ]
        if phase is VisionPhase.RESULT:
            attributes.append(
                {
                    "key": "galadril.vision.retry_scheduled",
                    "value": {"boolValue": False},
                }
            )
        entries.append(
            {
                "eventName": "galadril.vision.step.failed",
                "traceId": (
                    "cd" * 16
                    if case == "split-trace" and phase is VisionPhase.RESULT
                    else "ab" * 16
                ),
                "attributes": attributes,
            }
        )
    logs = json.dumps(
        {"resourceLogs": [{"scopeLogs": [{"logRecords": entries}]}]}
    )
    _stub_collector_log(monkeypatch, (logs,))

    tenant = e2e_clients.TENANT_ID
    terminal = StepResult(
        correlation_id=uuid4(),
        tenant_id=tenant,
        pipeline=f"{tenant}/{e2e_clients.PIPELINE_ID}/revision",
        step="infer",
        step_type=StepType.INFERENCE,
        resource_class=ResourceClass.CPU,
        command_id=uuid4(),
        status=EventStatus.FAILED,
        duration_seconds=0.1,
        failure=failure,
    )
    broker = _KafkaProbe(
        "pipeline.dead-letter.v1", [terminal.model_dump_json().encode()]
    )
    monkeypatch.setattr(e2e_clients, "Consumer", broker.connect)

    def respond(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            assert request.url.path == "/staging/input"
            return httpx.Response(200)
        query = _json_object(request.content, "GraphQL request").get("query")
        assert isinstance(query, str)
        if "requestStagingUpload" in query:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "requestStagingUpload": {
                            "uploadUrl": "https://127.0.0.1:18080/staging/input",
                            "headers": [
                                {"name": "if-none-match", "value": "*"}
                            ],
                            "stagingKey": f"{tenant}/staging/nonce",
                        }
                    }
                },
            )
        assert "completeUpload" in query
        return httpx.Response(
            200,
            json={
                "data": {
                    "completeUpload": f"{tenant}/raw/default/nonce/e2e-failing-record.txt",
                }
            },
        )

    async def wait_for_event[T](
        operation: Callable[[], Awaitable[T | None]],
        *,
        timeout_seconds: float,
        description: str,
    ) -> T:
        assert timeout_seconds in (45.0, 60.0)
        return await eventually(
            operation, timeout_seconds=0.1, description=description
        )

    monkeypatch.setattr(e2e_pipeline_ingestion, "eventually", wait_for_event)

    async def failure_trace(
        trace_id: str, services: frozenset[str], commands: tuple[str, ...]
    ) -> dict[str, object]:
        assert trace_id == "ab" * 16
        assert services == frozenset(
            {"galadril-intake", "galadril-vision", "galadril-gateway"}
        )
        assert commands == (str(terminal.command_id),)
        return {
            "fixture": "private diagnostic fixture input"
            if case == "private-trace"
            else "safe"
        }

    monkeypatch.setattr(
        e2e_pipeline_ingestion, "_tempo_trace_with_services", failure_trace
    )

    async def exercise() -> None:
        async with _gateway_client(monkeypatch, respond) as gateway:
            scenario = e2e_pipeline_ingestion.GatewayScenario(
                ComposeEnvironment(),
                gateway,
                e2e_clients.SpiceDBProbe(),
                "fixture-uploader-token",
                "fixture-outsider-token",
            )
            if case == "complete":
                await e2e_pipeline_ingestion.assert_failed_ingestion(scenario)
            elif case == "private-trace":
                with pytest.raises(
                    AssertionError,
                    match="Native failure trace exposed private input",
                ):
                    await e2e_pipeline_ingestion.assert_failed_ingestion(
                        scenario
                    )
            else:
                with pytest.raises(
                    AssertionError,
                    match="corresponding native Vision OTLP failure events",
                ):
                    await e2e_pipeline_ingestion.assert_failed_ingestion(
                        scenario
                    )

    asyncio.run(exercise())
    assert broker.closed


def test_vision_database_probe_sets_transport_and_statement_deadlines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevents an overloaded Vision stack from trapping readiness polling."""
    connection_options: dict[str, object] = {}
    executed_queries: list[str] = []

    class Cursor:
        async def fetchone(self) -> tuple[str, str, str, bool, bool]:
            return (
                "entity_states",
                "pipeline_executions",
                "authz_outbox",
                True,
                True,
            )

    class Connection:
        async def __aenter__(self) -> Connection:
            return self

        async def __aexit__(
            self,
            _exception_type: object,
            _exception: object,
            _traceback: object,
        ) -> None:
            return None

        async def execute(
            self, query: str, _parameters: tuple[str, ...]
        ) -> Cursor:
            executed_queries.append(query)
            return Cursor()

    async def connect(_dsn: str, **kwargs: object) -> Connection:
        connection_options.update(kwargs)
        return Connection()

    monkeypatch.setattr(e2e_clients.psycopg.AsyncConnection, "connect", connect)

    assert asyncio.run(e2e_clients.vision_database_ready()) is True
    assert connection_options == {
        "connect_timeout": 3,
        "options": "-c statement_timeout=3000",
    }
    query = "\n".join(executed_queries)
    for extension in ("age", "postgis", "timescaledb", "vector"):
        assert extension in query
    assert "ag_catalog.ag_graph" in query
    assert "graphid = namespace::oid" in query


@pytest.mark.parametrize("measured", [False, True])
@pytest.mark.parametrize("substitute", [False, True])
def test_warmup_requires_the_hash_of_the_transmitted_bytes(
    monkeypatch: pytest.MonkeyPatch, measured: bool, substitute: bool
) -> None:
    """Reject object substitution before accepting any derived state."""
    name = "e2e-record.json" if measured else "e2e-record.txt"
    original = b"Galadril E2E record crossing the complete pipeline.\n"
    transferred: list[bytes] = []

    async def upload(
        scenario: e2e_pipeline_ingestion.GatewayScenario,
        content: bytes,
        target: str,
        *,
        mime: str,
        check_upload_boundaries: bool,
    ) -> str:
        assert target == name and not check_upload_boundaries
        assert mime == ("application/json" if measured else "text/plain")
        if measured:
            envelope = _json_object(content, "warmup")
            assert envelope["content"] == original.decode()
            assert type(envelope["timestamp"]) is int
        else:
            assert content == original
        transferred.append(content)
        return name

    async def substituted(key: str) -> e2e_clients.S3ObjectEvidence:
        assert key == name and len(transferred) == 1
        return e2e_clients.S3ObjectEvidence(
            metadata={
                "authz-gol-admission": "fixture",
                "authz-delegation-id": "d" * 32,
                "tenant": e2e_clients.TENANT_ID,
                "owner": e2e_clients.UPLOADER_ID,
                "authz-origin": "gateway",
                "ingestion-sha256": hashlib.sha256(
                    transferred[0] + (b"x" if substitute else b"")
                ).hexdigest(),
                "authz-permission": "ingest",
                "authz-resource": f"raw:{key}",
                "authz-issuer": "https://aeluin.gravitalia.com",
            },
            tags={
                "owner": e2e_clients.UPLOADER_ID,
                "tenant": e2e_clients.TENANT_ID,
            },
        )

    monkeypatch.setattr(e2e_pipeline_ingestion, "upload_fixture_text", upload)
    monkeypatch.setattr(e2e_pipeline_ingestion, "read_s3_object", substituted)

    async def exercise() -> None:
        async with _gateway_client(
            monkeypatch, lambda _: httpx.Response(500)
        ) as gateway:
            scenario = e2e_pipeline_ingestion.GatewayScenario(
                ComposeEnvironment(),
                gateway,
                e2e_clients.SpiceDBProbe(),
                "uploader",
                "outsider",
            )
            accepted: list[bool] = []

            async def accepted_state() -> e2e_clients.DerivedPipelineState:
                accepted.append(True)
                raise e2e_clients.PipelineExecutionError(
                    "Downstream read reached"
                )

            monkeypatch.setattr(
                e2e_pipeline_ingestion, "read_pipeline_state", accepted_state
            )
            with (
                pytest.raises(AssertionError)
                if substitute
                else pytest.raises(
                    e2e_clients.PipelineExecutionError,
                    match="Downstream read reached",
                )
            ):
                await e2e_pipeline_ingestion.ingest_record(
                    scenario, measured=measured
                )
            assert len(transferred) == 1
            assert accepted == ([] if substitute else [True])

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "fault", ["none", "duplicate", "absent", "foreign", "signal"]
)
def test_source_time_verification_requires_a_bijection(
    monkeypatch: pytest.MonkeyPatch,
    fault: Literal["none", "duplicate", "absent", "foreign", "signal"],
) -> None:
    """A row count alone cannot cover a missing path or a changed GOL scalar."""
    expected = {
        str(i): e2e_clients.SourceObservation(
            str(i), 1000 * i, "alpha" if i < 30 else "decoy", 0.75, 0.25
        )
        for i in range(36)
    }
    rows: list[tuple[object, ...]] = [
        (
            path,
            sample.digest,
            Decimal(sample.utc_ms),
            sample.role,
            0.75,
            0.25,
            0.75,
            0.25,
        )
        for path, sample in reversed(expected.items())
    ]
    match fault:
        case "none":
            assert len(rows) == len(expected)
        case "duplicate":
            rows[-1] = rows[0]
        case "absent":
            rows.pop()
        case "foreign":
            rows[1] = ("foreign", *rows[1][1:])
        case "signal":
            rows[2] = (*rows[2][:-2], 0.5, 0.25)

    class Probe:
        async def __aenter__(self) -> Probe:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def execute(
            self, query: str, parameters: tuple[object, ...]
        ) -> Probe:
            assert parameters == (
                e2e_clients.TENANT_ID,
                e2e_clients.PIPELINE_ID,
                list(expected),
            )
            return self

        async def fetchall(self) -> list[tuple[object, ...]]:
            return rows

    async def connect(dsn: str) -> Probe:
        return Probe()

    monkeypatch.setattr(e2e_clients.psycopg.AsyncConnection, "connect", connect)
    if fault == "none":
        asyncio.run(e2e_clients.verify_source_times(expected))
    else:
        with pytest.raises(
            e2e_clients.PipelineExecutionError, match="measured source lineage"
        ):
            asyncio.run(e2e_clients.verify_source_times(expected))
    assert len(expected) == 36


def test_wrong_state_value_prevents_causal_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bind recordings to successful promotions before releasing any command."""
    tenant = e2e_clients.TENANT_ID
    transferred: dict[str, str] = {}
    committed: list[str] = []
    grants: list[str] = []

    async def no_wait(seconds: float) -> None:
        assert seconds >= 0.0

    async def fixture_samples(
        count: int, observe: Callable[[int], bytes]
    ) -> tuple[Measurement, ...]:
        times = iter(range(500, 38000, 1000))
        return await capture(
            count, observe, now_ms=lambda: next(times), wait=no_wait
        )

    async def stage(
        gateway: e2e_clients.GatewayClient,
        token: str,
        content: bytes,
        name: str,
        *,
        mime: str,
        trace_id: str | None,
    ) -> str:
        assert mime == "application/json" and name.endswith(".json")
        assert len(committed) == len(transferred)
        nonce = f"{len(transferred):032x}"
        key = f"{tenant}/raw/default/{nonce}/{name}"
        transferred[key] = hashlib.sha256(content).hexdigest()
        return f"staging/{nonce}"

    def promote(request: httpx.Request) -> httpx.Response:
        variables = require_mapping(
            _json_object(request.content, "promotion")["variables"], "key"
        )
        key = f"{tenant}/raw/default/{str(variables['key']).split('/')[-1]}/{variables['name']}"
        assert key in transferred
        return httpx.Response(200, json={"data": {"completeUpload": key}})

    async def commit(key: str) -> bool:
        committed.append(key)
        return True

    async def cohort(*, subjects: int, measured: bool) -> str:
        assert subjects == 30 and measured
        return "alpha"

    async def allowed(
        self: e2e_clients.SpiceDBProbe, *, user_id: str, **scope: str
    ) -> bool:
        grants.append(user_id)
        return user_id == e2e_clients.UPLOADER_ID

    async def reject(
        expected: Mapping[str, e2e_clients.SourceObservation],
    ) -> None:
        assert len(expected) == len(transferred) == 36
        assert list(transferred) == committed
        assert grants == [e2e_clients.UPLOADER_ID, e2e_clients.OUTSIDER_ID]
        for i, key in enumerate(committed):
            entry = expected[f"s3://lake/{key}"]
            assert entry.digest == transferred[key]
            assert entry.utc_ms == (i + 1) * 1000 + 500
            assert entry.role == ("alpha" if i < 30 else "decoy")
        raise e2e_clients.PipelineExecutionError("fixture state mismatch")

    async def no_dispatch(
        phase: str, body: Mapping[str, object]
    ) -> Mapping[str, object]:
        pytest.fail("A failed measurement check reached the authority")

    monkeypatch.setattr(e2e_pipeline_causal, "capture", fixture_samples)
    monkeypatch.setattr(e2e_pipeline_causal, "stage_upload", stage)
    monkeypatch.setattr(e2e_pipeline_causal, "causal_upload_committed", commit)
    monkeypatch.setattr(e2e_pipeline_causal, "read_causal_cohort", cohort)
    monkeypatch.setattr(e2e_pipeline_causal, "verify_source_times", reject)
    monkeypatch.setattr(e2e_clients.SpiceDBProbe, "allowed", allowed)
    monkeypatch.setattr(
        e2e_pipeline_causal, "asyncio", SimpleNamespace(sleep=no_wait)
    )

    async def exercise() -> None:
        async with _gateway_client(monkeypatch, promote) as gateway:
            with pytest.raises(
                e2e_clients.PipelineExecutionError,
                match="fixture state mismatch",
            ):
                await e2e_pipeline_causal.exercise_causal_branch(
                    gateway,
                    e2e_clients.SpiceDBProbe(),
                    "uploader",
                    no_dispatch,
                    outsider_token="outsider",
                    measured=True,
                )

    asyncio.run(asyncio.wait_for(exercise(), timeout=10.0))


@pytest.mark.parametrize("validated", [0, 1])
def test_feedback_cannot_be_promoted_to_a_validated_effect(
    monkeypatch: pytest.MonkeyPatch,
    validated: int,
) -> None:
    """The measured route must refuse a causal claim from delayed feedback."""

    async def cohort(
        *args: object, measured: bool
    ) -> tuple[str, dict[str, object]]:
        if not measured:
            pytest.fail("Lost source clock mode")
        return "alpha", dict(
            observation_count=30,
            entity_scope_size=1,
            event_scope_size=30,
            causal_links=2,
            validated_effects=validated,
            counterfactual_ready=False,
            root_estimates=[
                {"supports_counterfactual": False, "time_lag_seconds": lag}
                for lag in (1, 2)
            ],
        )

    projected: list[bool] = []

    async def project(*args: object) -> None:
        projected.append(True)

    monkeypatch.setattr(e2e_pipeline_causal, "run_causal_cohort", cohort)
    monkeypatch.setattr(e2e_pipeline_causal, "_verify_causal_snapshot", project)

    async def exercise() -> None:
        async with _gateway_client(
            monkeypatch, lambda _: httpx.Response(500)
        ) as gateway:
            with pytest.raises(AssertionError) if validated else nullcontext():
                await e2e_pipeline_causal.exercise_causal_branch(
                    gateway,
                    e2e_clients.SpiceDBProbe(),
                    "uploader",
                    ComposeEnvironment().worker_request,
                    outsider_token="outsider",
                    measured=True,
                )

    asyncio.run(exercise())
    assert projected == ([] if validated else [True])


def test_measured_evidence_cannot_be_substituted() -> None:
    """A valid timestamp alone cannot justify a mismatched persisted row."""
    expected = e2e_clients.SourceObservation("hash", 1500, "alpha", 0.75, 0.25)
    valid = ("hash", Decimal(1500), "alpha", 0.75, 0.25, 0.75, 0.25)
    assert expected.matches(valid)
    assert not expected.matches(valid[:-1])
    changes: tuple[object, ...] = (
        "other",
        Decimal(1501),
        "decoy",
        0.5,
        0.5,
        0.625,
        0.125,
    )
    for position, change in enumerate(changes):
        assert not expected.matches(
            (*valid[:position], change, *valid[position + 1 :])
        )


@dataclass(frozen=True, slots=True)
class _CausalCohortEvidence:
    rows: tuple[tuple[str, str, str | None, int], ...] = (
        ("alpha", "alpha-entity", "1", 30),
        ("decoy", "decoy-entity", "2", 6),
    )
    completed_sink_count: int = 36
    pending_outbox_count: int = 0
    alignment: tuple[int, float, bool] | None = (30, 0.0, True)


@pytest.mark.parametrize(
    ("evidence", "entity", "error"),
    [
        pytest.param(_CausalCohortEvidence(), "alpha-entity", None, id="ready"),
        pytest.param(
            _CausalCohortEvidence(alignment=(30, 0.0, False)),
            None,
            None,
            id="open-event-bucket",
        ),
        pytest.param(
            _CausalCohortEvidence(completed_sink_count=35),
            None,
            "incomplete sink results",
            id="unfinished-sink",
        ),
        pytest.param(
            _CausalCohortEvidence(pending_outbox_count=1),
            None,
            "authz outbox is pending",
            id="pending-outbox",
        ),
        pytest.param(
            _CausalCohortEvidence(alignment=None),
            None,
            "no embedding alignment",
            id="missing-alignment",
        ),
        pytest.param(
            _CausalCohortEvidence(alignment=(30, 0.002, True)),
            None,
            "not event-time aligned",
            id="misaligned-event-time",
        ),
        pytest.param(
            _CausalCohortEvidence(
                rows=(
                    ("alpha", "alpha-entity", "1", 29),
                    ("alpha", "split-entity", "3", 1),
                    ("decoy", "decoy-entity", "2", 6),
                )
            ),
            None,
            "split a deterministic cohort",
            id="split-cohort",
        ),
        pytest.param(
            _CausalCohortEvidence(
                rows=(
                    ("alpha", "alpha-entity", "1", 30),
                    ("decoy", "decoy-entity", "1", 6),
                )
            ),
            None,
            "merged distinct cohorts",
            id="shared-identity",
        ),
    ],
)
@pytest.mark.parametrize("measured", [False, True])
def test_causal_cohort_requires_complete_distinct_observations(
    monkeypatch: pytest.MonkeyPatch,
    measured: bool,
    evidence: _CausalCohortEvidence,
    entity: str | None,
    error: str | None,
) -> None:
    """Wait for a complete and separately resolved cohort in a closed bucket."""

    class Cursor:
        def __init__(self, query: str) -> None:
            self.query = query

        async def fetchall(self) -> list[tuple[str, str, str | None, int]]:
            return list(evidence.rows)

        async def fetchone(self) -> tuple[object, ...] | None:
            if "status = 'failed'" in self.query:
                return None
            if "pipeline_executions" in self.query:
                return (evidence.completed_sink_count,)
            if "authz_outbox" in self.query:
                return (evidence.pending_outbox_count,)
            return evidence.alignment

    class Connection:
        async def __aenter__(self) -> Connection:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def execute(
            self, query: str, parameters: tuple[str, ...]
        ) -> Cursor:
            if "storage_path" in query:
                suffix = "json" if measured else "txt"
                assert parameters == (
                    e2e_clients.TENANT_ID,
                    f"%/e2e-record-%.{suffix}",
                )
            if "JOIN entity_embeddings" in query:
                assert "MAX(state.event_time)" in query
                assert "date_trunc('second', clock_timestamp())" in query
            return Cursor(query)

    async def connect(dsn: str) -> Connection:
        return Connection()

    monkeypatch.setattr(e2e_clients.psycopg.AsyncConnection, "connect", connect)
    if error is not None:
        with pytest.raises(AssertionError, match=error):
            asyncio.run(e2e_clients.read_causal_cohort(measured=measured))
    else:
        assert (
            asyncio.run(e2e_clients.read_causal_cohort(measured=measured))
            == entity
        )


def test_runfile_resolution_ignores_environment_roots(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Prevents caller-controlled environment paths from selecting test input."""
    monkeypatch.setenv("RUNFILES_DIR", str(tmp_path))
    monkeypatch.setenv("TEST_SRCDIR", str(tmp_path))

    assert runfile("tests/e2e/environment/compose.yaml").samefile(E2E_COMPOSE)


def test_environment_uses_pinned_rustfs_with_private_storage() -> None:
    """Keeps the same immutable S3 provider in development and Linux E2E."""
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    assert (
        "image: rustfs/rustfs:1.0.1@sha256:1803faef57627e2d9c2e7d89d655d712ddded5389040054987163043fecb6a3c"
        in compose
    )
    assert "rustfs-data:/data" in compose
    assert 'RUSTFS_NOTIFY_ENABLE: "true"' in compose
    assert "RUSTFS_NOTIFY_WEBHOOK_ENDPOINT_PRIMARY:" in compose
    assert "arn:rustfs:sqs:us-east-1:primary:webhook" in compose
    assert "  s3-notifications:" in compose
    assert "service: minio" not in compose


def test_environment_uses_image_native_postgres_data_directory() -> None:
    """Keeps the non-root database image able to initialize its volume."""
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    assert "PGDATA: /home/postgres/pgdata/data" in compose
    assert "postgres-data:/home/postgres/pgdata/data" in compose
    database = runfile("infrastructure/docker/database.yaml").read_text()
    assert '"listen_addresses=*"' in database


def test_environment_uses_tempo_three_configuration() -> None:
    """Exercises the deployed configuration instead of a divergent fixture."""
    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as archive:
        tempo = archive.extractfile("observability/tempo.yaml")
        assert tempo is not None
        assert (
            tempo.read()
            == runfile("infrastructure/observability/tempo.yaml").read_bytes()
        )


def test_vision_has_dedicated_shared_memory_for_managed_ray() -> None:
    """Reserve shared memory for Ray workers while preserving Local defaults."""
    ray = vision_cpu_configuration(
        VisionCpuMode.RAY, "tenant", "pipeline", "a" * 32
    )
    local = vision_cpu_configuration(
        VisionCpuMode.LOCAL, "tenant", "pipeline", "a" * 32
    )
    assert ray.compose["services"]["vision-cpu-worker"]["shm_size"] == "6gb"
    assert "shm_size" not in ray.compose["services"]["vision-cpu-ingress"]
    assert "shm_size" not in local.compose["services"]["vision-cpu-worker"]


def test_vision_uses_a_stable_grpc_resolver_for_managed_ray() -> None:
    """Keep the Ray adapter's resolver and startup budget on the worker."""
    ray = vision_cpu_configuration(
        VisionCpuMode.RAY, "tenant", "pipeline", "a" * 32
    )
    runtime = require_mapping(ray.native.worker["runtime"], "worker runtime")
    environment = require_mapping(runtime["environment"], "runtime environment")
    assert environment["GRPC_DNS_RESOLVER"] == "native"
    assert environment["RAY_enable_agent_fate_share"] == "0"
    assert environment["RAY_memory_usage_threshold"] == "0.99"
    assert environment["RAY_raylet_start_wait_time_s"] == "60"


@pytest.mark.parametrize("causal_ready", [False, True])
def test_vision_readiness_requires_every_runtime_consumer_group(
    monkeypatch: pytest.MonkeyPatch, causal_ready: bool
) -> None:
    """Prevents database migrations from masquerading as broker readiness."""
    requested: set[str] = set()

    def members_for(group: str) -> list[object]:
        requested.add(group)
        return (
            []
            if group == "galadril-e2e-causal" and not causal_ready
            else [object()]
        )

    _stub_vision_groups(monkeypatch, members_for)
    if causal_ready:
        assert asyncio.run(e2e_clients.vision_runtime_ready())
    else:
        with pytest.raises(
            RuntimeError, match="Kafka consumer groups are not ready"
        ):
            asyncio.run(e2e_clients.vision_runtime_ready())
    assert requested == {
        "galadril-e2e-ingress",
        "galadril-e2e-cpu",
        "galadril-e2e-gpu",
        "galadril-e2e-causal",
    }


def test_environment_preserves_structured_failure_events_without_metric_dumps() -> (
    None
):
    """Keeps structured failures while bounding Collector console output."""
    collector = E2E_OTEL_COLLECTOR.read_text(encoding="utf-8")
    assert "verbosity: basic" in collector
    assert "filter/drop_debug:" in collector
    assert "severity_number < SEVERITY_NUMBER_INFO" in collector


def test_collector_log_export_has_project_owned_writable_storage() -> None:
    """Keeps the file exporter readable through Docker's archive API."""
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    _, storage_service, observability = compose.partition(
        "\n  otel-log-storage:\n"
    )
    assert storage_service
    initializer, collector_service, collector = observability.partition(
        "\n  otel-collector:\n"
    )
    assert collector_service
    collector = collector.split("\n  registry:\n", 1)[0]
    assert "chown 10001:10001 /logs" in initializer
    assert "chmod 0700 /logs" in initializer
    assert "- otel-logs:/logs" in initializer
    assert "- otel-logs:/tmp" in collector
    assert (
        "otel-log-storage:\n        condition: service_completed_successfully"
        in collector
    )
    assert "\n  otel-logs:\n" in compose
    assert "path: /tmp/galadril-e2e-logs.jsonl" in E2E_OTEL_COLLECTOR.read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize(
    "path",
    (
        E2E_OTEL_COLLECTOR,
        Path("infrastructure/observability/otel-collector.yaml"),
    ),
)
def test_collectors_accept_identity_and_application_traces(path: Path) -> None:
    """Ory exports OTLP over HTTP while the application services use gRPC."""
    collector = path.read_text(encoding="utf-8")
    for protocol, port in (("grpc", 4317), ("http", 4318)):
        assert f"{protocol}:\n        endpoint: 0.0.0.0:{port}" in collector


def test_gateway_signing_keys_are_owned_by_hydra() -> None:
    """Keeps nested JWT fields independent of flat environment mapping."""
    connectors = E2E_CONNECTORS.read_text(encoding="utf-8")
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    assert "jwt:" not in connectors
    assert "key_pem:" not in connectors
    assert "api-proxy:" in compose
    assert "JWT_ISSUER" not in compose
    assert "PUBLIC_KEY_PEM" not in compose


def test_gateway_security_limits_are_explicit_in_bootstrap_fixture() -> None:
    """Keeps denial thresholds deterministic across local and remote runners."""
    connectors = E2E_CONNECTORS.read_text(encoding="utf-8")
    assert "max_body_bytes: 65536" in connectors
    assert "max_graphql_depth: 8" in connectors


def test_environment_mounts_daemon_portable_configuration_volume() -> None:
    """Keeps Docker orchestration independent of daemon host paths."""
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    assert "${E2E_FIXTURES_DIR}" not in compose
    assert "${E2E_INFRA_DIR}" not in compose
    assert "${E2E_SCHEMAS_DIR}" not in compose
    assert "subpath:" not in compose
    for category in ("application", "observability", "database", "proxy"):
        assert f"source: e2e-{category}" in compose
    assert "external: true" in compose


def test_postgres_healthcheck_waits_for_final_tcp_postmaster() -> None:
    """Prevents dependents from observing the socket-only bootstrap server."""
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    postgres = compose.split("\n  postgres:\n", 1)[1].split(
        "\n  spicedb-migrate:\n", 1
    )[0]
    assert "pg_isready --quiet --host=127.0.0.1" in postgres
    assert "postmaster.pid" not in postgres


def test_postgres_uses_an_init_process_for_healthcheck_children() -> None:
    """Prevents healthcheck children from being reaped by the postmaster."""
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    postgres = compose.split("\n  postgres:\n", 1)[1].split(
        "\n  spicedb-migrate:\n", 1
    )[0]
    assert "init: true" in postgres


def test_ingestion_authorities_are_isolated_by_workload() -> None:
    """A worker must not be able to issue a fresh ingress handoff or permit."""
    subjects = {
        "ingestion-secrets/intake-key": {"gateway", "intake"},
        "ingestion-delivery/kafka-key": {"vision-cpu-ingress", "intake"},
        "gol-handoff-secrets/issuer-key": {"gateway", "vision-cpu-ingress"},
    }
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    services = compose.split("\nvolumes:", 1)[0].split("\nservices:", 1)[1]
    chunks = re.split(r"^  ([a-z0-9-]+):\s*$", services, flags=re.MULTILINE)
    mounts = dict(zip(chunks[1::2], chunks[2::2], strict=True))
    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as bundle:
        distinct: set[bytes] = set()
        for path, workloads in subjects.items():
            entry = bundle.extractfile(path)
            assert entry is not None
            value = entry.read()
            assert len(value) == 32
            distinct.add(value)
            target = "/run/" + path.split("/")[0]
            assert {
                name
                for name, service in mounts.items()
                if f"target: {target}" in service
            } == workloads
        assert len(distinct) == len(subjects)


def test_configuration_archive_contains_required_runfiles() -> None:
    """Ensures the daemon receives every file previously bind-mounted."""
    archive = configuration_archive()
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as bundle:
        names = set(bundle.getnames())

    assert {
        "proxy/envoy.yaml",
        "proxy/error-page.lua",
        "application/connectors.yaml",
        "application/embedding-profiles.json",
        "application/executable-capabilities.json",
        "application/gol-authorities.json",
        "application/gol-runtime.json",
        "gol-secrets/gol-effect-key",
        "registry-secrets/gateway-key",
        "worker-secrets/worker-key",
        "application/s3-notifications.yaml",
        "observability/otel-collector.yaml",
        "observability/tempo.yaml",
        "application/site-packages/e2e_inference_model.py",
        "application/site-packages/sitecustomize.py",
        "application/avro/text.avsc",
        "application/spicedb/schema.zed",
        "database/003-install-extensions.sh",
        "database/004-create-galadril-app.sh",
        "database/005-eskg-v2.sql",
        "database/010-init-spicedb.sh",
        "database/020-init-galadril-roles.sh",
    } <= names
    assert "application/avro/email.avsc" not in names
    assert not any(name.startswith("scribe-plugins/") for name in names)


def test_embedding_profiles_are_approved_only_for_the_fixture_tenant() -> None:
    """A second authenticated tenant never inherits an indexing authority."""
    from embedding_fixture import replay_profiles

    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as archive:
        catalog = archive.extractfile("application/embedding-profiles.json")
        assert catalog is not None
        assert _JSON.validate_json(catalog.read()) == {
            "version": 1,
            "tenants": [
                {
                    "tenant_id": e2e_clients.TENANT_ID,
                    "profiles": [
                        profile.model_dump(mode="json")
                        for profile in replay_profiles()
                    ],
                }
            ],
        }
    assert (
        "GALADRIL_EMBEDDING_PROFILES_FILE: /etc/galadril/embedding-profiles.json"
        in E2E_COMPOSE.read_text()
    )


def test_qualification_requires_official_scribe_and_a_scoped_secret() -> None:
    overlay = E2E_COMPOSE.with_name("qualification.yaml").read_text()
    assert "chat-model" not in overlay and "base_url" not in overlay
    drafting = E2E_COMPOSE.with_name("drafting.yaml").read_text()
    assert 'SCRIBE_RESEARCH_TOKEN_LIMIT: "250000"' in drafting
    ceiling = re.search(r'SCRIBE_RESEARCH_TOKEN_LIMIT: "(\d+)"', drafting)
    assert ceiling is not None and 2 * int(ceiling.group(1)) == 500000
    assert "SCRIBE_WORKFLOW_DELEGATION" in drafting
    assert "SCRIBE_RESEARCH_MODEL_REQUESTS" not in drafting
    assert 'SCRIBE_RESEARCH_TIMEOUT_SECONDS: "480"' in drafting
    assert "SCRIBE_CHAT_TOKEN_LIMIT" not in drafting
    assert (
        "E2E_OPENAI_KEY_FILE" not in overlay
        and "E2E_OPENAI_KEY_FILE" in drafting
    )
    assert (
        'SCRIBE_MODELS: "{}"' in overlay
        and 'SCRIBE_DEFAULT_MODEL: ""' in overlay
    )
    assert 'SCRIBE_DEFAULT_MODEL: "openai"' in drafting
    assert "SCRIBE_OPENAI_API_KEY: !reset null" in overlay


def test_research_secrets_are_private_and_bound_only_to_mcp(
    tmp_path: Path,
) -> None:
    research = E2E_COMPOSE.with_name("research.yaml").read_text()
    assert "  mcp:" in research and "scribe:" not in research
    assert "OPENAI" not in research
    assert research.count("read_only: true") == 2
    for name in ("LIBREJUSTICE_API_KEY_FILE", "LAW_PISTE_CREDENTIALS_FILE"):
        assert name in research
        for other in ("qualification.yaml", "drafting.yaml"):
            assert name not in E2E_COMPOSE.with_name(other).read_text()
    secret = tmp_path / "test-secret"
    secret.write_text("test-only")
    secret.chmod(0o600)
    assert e2e_environment.credential_path(secret) == str(secret.resolve())
    link = tmp_path / "link"
    link.symlink_to(secret)
    with pytest.raises(ValueError):
        e2e_environment.credential_path(link)
    secret.chmod(0o644)
    with pytest.raises(ValueError):
        e2e_environment.credential_path(secret)
    secret.chmod(0o600)
    secret.write_bytes(b"")
    with pytest.raises(ValueError):
        e2e_environment.credential_path(secret)


def test_lexical_qualification_disables_model_enrichment() -> None:
    overlay = E2E_COMPOSE.with_name("qualification.yaml").read_text()
    assert 'SCRIBE_DOCUMENT_EXTRACTION_MODEL: ""' in overlay
    assert 'SCRIBE_DOCUMENT_REMOTE_RELATIONS: "false"' in overlay
    assert 'SCRIBE__LEXICAL_ONLY: "true"' in overlay
    for setting in (
        'SCRIBE_RESEARCH_MODEL_REQUESTS: "12"',
        'SCRIBE_RESEARCH_TIMEOUT_SECONDS: "240"',
        'SCRIBE_RESEARCH_TOKEN_LIMIT: "90000"',
    ):
        assert setting in overlay
    assert "E2E_LOCAL_ENCODER" not in overlay
    assert "Qwen" not in overlay and "qwen" not in overlay


def test_external_legal_sink_is_distinct_and_never_approved_for_mail() -> None:
    """Only the disposable qualification profile can accept the synthetic Legal compartment."""
    revisions: list[object] = []
    for local, fixture in (
        (False, False),
        (True, False),
        (False, False),
        (False, True),
    ):
        with tarfile.open(
            fileobj=io.BytesIO(
                configuration_archive(
                    qualification=local, synthetic_legal=fixture
                )
            )
        ) as archive:
            embeddings = archive.extractfile(
                "application/embedding-profiles.json"
            )
            assert embeddings is not None
            profile_rows = _json_object(embeddings.read(), "profile catalog")[
                "tenants"
            ]
            assert [
                require_mapping(row, "tenant")["tenant_id"]
                for row in require_sequence(profile_rows, "tenants")
            ] == ([] if local else ["debug_tenant"])
            source = archive.extractfile("application/gol-authorities.json")
            assert source is not None
            profile = _json_object(source.read(), "host")
            sink = require_mapping(
                require_mapping(profile["sinks"], "sinks")["llm"], "sink"
            )
            assert sink["compartments"] == (
                ["Legal"] if local or fixture else []
            )
            assert sink["kind"] == "External"
            assert sink["clearance"] == (
                "Restricted" if local or fixture else "Internal"
            )
            revisions.append(profile["revision"])
    assert revisions[0] == revisions[2] != revisions[1] == revisions[3]


def test_configuration_catalog_is_scoped_to_one_scenario() -> None:
    """A distinct approval must not affect a subsequent test's default catalog."""
    custom = b'{"capabilities":[]}'
    default = runfile(
        "tests/e2e/fixtures/executable-capabilities.json"
    ).read_bytes()
    assert custom != default
    for override, expected in ((custom, custom), (None, default)):
        payload = configuration_archive(
            streaming=False, approved_catalog=override
        )
        with tarfile.open(fileobj=io.BytesIO(payload)) as bundle:
            name = "application/executable-capabilities.json"
            assert bundle.getnames().count(name) == 1
            catalog = bundle.extractfile(name)
            assert catalog is not None
            assert catalog.read() == expected


@pytest.mark.parametrize(
    "prefix", ["tests/e2e/fixtures/gol-", "infrastructure/gol/"]
)
def test_gol_package_profiles_match_their_deployed_authority(
    prefix: str,
) -> None:
    """Keep package ownership and IFC floors in sync within each deployment."""
    host = _json_object(
        runfile(prefix + "host-profile.json").read_bytes(), "GOL host profile"
    )
    authority = _json_object(
        runfile(prefix + "authorities.json").read_bytes(), "GOL authority"
    )
    for field in ("module_owners", "module_floors", "target_floors"):
        assert host[field] == authority[field], field
    floors = require_mapping(host["module_floors"], "floors")
    revision = require_mapping(authority["revision"], "GOL profile revision")
    profile_bytes = runfile(prefix + "host-profile.json").read_bytes()
    assert revision["sha256"] == list(hashlib.sha256(profile_bytes).digest())
    owners = require_mapping(host["module_owners"], "owners")
    for module in (
        "law.core",
        "law.filings",
        "law.arguments",
        "law.evidence",
        "law.litigation",
        "law.administratif",
        "law.judiciaire",
        "law.penal",
        "law.correspondence",
    ):
        assert owners[module] == module
        floor = require_mapping(floors[module], module)
        assert floor["classification"] == "Restricted"
        assert floor["compartments"] == (
            ["Legal", "Mailbox"]
            if module == "law.correspondence"
            else ["Legal"]
        )
        assert floor["destinations"] is None and floor["purposes"] is None
    # The migration changes only the logical names. A legacy module cannot
    # acquire a new owner or become a second path to a current authorization.
    legacy = {
        "law.socle",
        "law.ecritures",
        "law.moyens",
        "law.preuves",
        "law.contentieux",
    }
    assert legacy.isdisjoint(owners) and legacy.isdisjoint(floors)
    mailbox = require_mapping(floors["communication.mail"], "mail aggregate")
    assert mailbox["classification"] == "Confidential"
    assert mailbox["compartments"] == ["Mailbox"]


def test_model_runtime_admits_only_the_second_indexing_source() -> None:
    with tarfile.open(
        fileobj=io.BytesIO(configuration_archive(model_runtime=True))
    ) as bundle:
        entry = bundle.extractfile("application/gol-runtime.json")
        assert entry is not None
        floors = require_mapping(
            _json_object(entry.read(), "GOL")["ingress_floors"], "floors"
        )
        assert (
            floors["isolated_e2e_tenant/default"]
            == floors["debug_tenant/default"]
        )
        assert "other_tenant/default" not in floors


def test_gol_effect_receipts_use_an_isolated_ephemeral_key() -> None:
    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as first:
        first_key = first.extractfile("gol-secrets/gol-effect-key")
        assert first_key is not None
        key = first_key.read()
        assert len(key) == 32
        source_channel = first.extractfile("registry-secrets/gateway-key")
        assert source_channel is not None
        source_key = source_channel.read()
        assert len(source_key) == 32 and source_key != key
        worker_file = first.extractfile("worker-secrets/worker-key")
        assert worker_file is not None
        worker_key = worker_file.read()
        assert len(worker_key) == 32 and worker_key not in (key, source_key)

        profile_file = first.extractfile("application/gol-authorities.json")
        assert profile_file is not None
        profile = _json_object(profile_file.read(), "GOL authority fixture")
        context = require_mapping(profile["cedar_context"], "GOL Cedar context")
        assert "location" not in context
        policies = profile.get("cedar_policies")
        assert isinstance(policies, str) and "context.hour_utc" in policies
        runtime_file = first.extractfile("application/gol-runtime.json")
        assert runtime_file is not None
        runtime = _json_object(runtime_file.read(), "GOL runtime fixture")
        floors = require_mapping(
            runtime["ingress_floors"], "GOL ingress floors"
        )
        assert set(floors) == {
            f"debug_tenant/{group}"
            for group in ("default", "sales", "returns", "trial")
        }
        shared = require_mapping(
            runtime["shared_state_floor"], "GOL shared state floor"
        )
        assert shared.get("classification") == "Restricted"

    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as second:
        second_key = second.extractfile("gol-secrets/gol-effect-key")
        assert second_key is not None
        assert second_key.read() != key
    compose = E2E_COMPOSE.read_text(encoding="utf-8")
    assert compose.count("source: e2e-gol-secrets") == 1
    assert compose.count("source: e2e-registry-secrets") == 2
    assert compose.count("source: e2e-worker-secrets") == 3
    for channel in ("ingestion-secrets", "ingestion-delivery"):
        assert compose.count(f"source: e2e-{channel}") == 2


def test_spicedb_probe_allowed_supports_canonical_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prevents double-canonicalization when probing pre-escaped SpiceDB object IDs."""
    requests: list[e2e_clients.CheckPermissionRequest] = []

    decision = e2e_clients.CheckPermissionResponse(
        permissionship=e2e_clients.CheckPermissionResponse.PERMISSIONSHIP_HAS_PERMISSION
    )
    decision.checked_at.token = "opaque-fixture"

    class PermissionClient:
        def __init__(self, _address: str, _credentials: object) -> None:
            pass

        async def CheckPermission(
            self, request: e2e_clients.CheckPermissionRequest
        ) -> e2e_clients.CheckPermissionResponse:
            requests.append(request)
            return decision

    monkeypatch.setattr(e2e_clients, "AsyncClient", PermissionClient)

    async def exercise() -> None:
        probe = e2e_clients.SpiceDBProbe()
        assert await probe.allowed(
            resource_type="raw",
            resource_id="tenant/raw/report.txt",
            permission="view",
            user_id="user_1",
        )
        assert await probe.allowed(
            resource_type="raw",
            resource_id="tenant/raw/report=2Etxt",
            permission="view",
            user_id="user_1",
            canonical_resource=True,
        )

        async def read() -> bool:
            return await probe.allowed(
                resource_type="event",
                resource_id="tenant/event",
                permission="view",
                user_id="user_1",
            )

        decision.permissionship = (
            e2e_clients.CheckPermissionResponse.PERMISSIONSHIP_NO_PERMISSION
        )
        assert not await read()
        decision.ClearField("checked_at")
        with pytest.raises(AssertionError, match="missing revision"):
            await read()
        decision.checked_at.token = "opaque-fixture"
        decision.ClearField("permissionship")
        with pytest.raises(AssertionError, match="indeterminate"):
            await read()
        decision.permissionship = e2e_clients.CheckPermissionResponse.PERMISSIONSHIP_CONDITIONAL_PERMISSION
        with pytest.raises(AssertionError, match="indeterminate"):
            await read()
        decision.checked_at.token = " "
        decision.permissionship = (
            e2e_clients.CheckPermissionResponse.PERMISSIONSHIP_HAS_PERMISSION
        )
        with pytest.raises(AssertionError, match="missing revision"):
            await read()

    asyncio.run(exercise())
    assert len(requests) == 7
    assert all(request.consistency.fully_consistent for request in requests)
    assert requests[0].resource.object_id == "tenant/raw/report=2Etxt"
    assert requests[1].resource.object_id == "tenant/raw/report=2Etxt"


def test_environment_tears_down_after_startup_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Prevents leaked containers when Compose fails before yielding."""
    calls: list[str] = []
    monkeypatch.setenv("TEST_UNDECLARED_OUTPUTS_DIR", str(tmp_path))

    async def load_images(_environment: ComposeEnvironment) -> None:
        calls.append("load")

    async def start_core(_environment: ComposeEnvironment) -> None:
        calls.append("start")
        raise RuntimeError("startup failed")

    async def prepare_configuration(_environment: ComposeEnvironment) -> None:
        calls.append("prepare")

    async def raw_logs(_environment: ComposeEnvironment) -> str:
        calls.append("raw_logs")
        return "sensitive legacy diagnostics"

    async def failure_artifact(
        _environment: ComposeEnvironment,
    ) -> dict[str, object]:
        calls.append("snapshot")
        return {
            "postgres": {"blocked_sessions": 1},
            "failure_events": ["catalog event"],
        }

    async def close(_environment: ComposeEnvironment) -> None:
        report = _json_object(
            (tmp_path / "integration-performance.json").read_bytes(),
            "integration report",
        )
        assert report["outcome"] == "failed"
        assert report["diagnostics"] == {
            "postgres": {"blocked_sessions": 1},
            "failure_events": ["catalog event"],
        }
        phases = require_mapping(report["phases_seconds"], "integration phases")
        assert set(phases) == {
            "load_images",
            "prepare_configuration",
            "start_core",
        }
        assert "startup failed" not in json.dumps(report)
        calls.append("close")

    def initialize(
        _environment: ComposeEnvironment,
        *,
        scribe_plugins: tuple[str, ...],
        approved_catalog: bytes | None,
        qualification_key: Path | Literal["lexical"] | None,
        synthetic_legal: bool,
    ) -> None:
        assert not synthetic_legal
        assert qualification_key is None
        assert scribe_plugins == ()
        assert approved_catalog is None

    monkeypatch.setattr(ComposeEnvironment, "__init__", initialize)
    monkeypatch.setattr(ComposeEnvironment, "load_images", load_images)
    monkeypatch.setattr(ComposeEnvironment, "logs", raw_logs)
    monkeypatch.setattr(
        ComposeEnvironment,
        "prepare_configuration",
        prepare_configuration,
    )
    monkeypatch.setattr(ComposeEnvironment, "start_core", start_core)
    monkeypatch.setattr(
        ComposeEnvironment, "failure_artifact", failure_artifact, raising=False
    )
    monkeypatch.setattr(ComposeEnvironment, "close", close)

    async def exercise() -> None:
        with pytest.raises(RuntimeError, match="startup failed"):
            async with pipeline_environment():
                raise AssertionError(
                    "environment yielded after startup failure"
                )

    asyncio.run(exercise())
    assert calls == ["load", "prepare", "start", "snapshot", "close"]


def test_environment_preserves_failure_when_teardown_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keeps the actionable local failure when best-effort cleanup fails."""
    monkeypatch.delenv("TEST_UNDECLARED_OUTPUTS_DIR", raising=False)

    async def succeed(_environment: ComposeEnvironment) -> None:
        return None

    async def start_core(_environment: ComposeEnvironment) -> None:
        raise RuntimeError("service startup failed")

    async def close(_environment: ComposeEnvironment) -> None:
        raise CommandFailure("cleanup failed")

    def initialize(
        _environment: ComposeEnvironment,
        *,
        scribe_plugins: tuple[str, ...],
        approved_catalog: bytes | None,
        qualification_key: Path | Literal["lexical"] | None,
        synthetic_legal: bool,
    ) -> None:
        assert not synthetic_legal
        assert qualification_key is None
        assert scribe_plugins == ()
        assert approved_catalog is None

    monkeypatch.setattr(ComposeEnvironment, "__init__", initialize)
    monkeypatch.setattr(ComposeEnvironment, "load_images", succeed)
    monkeypatch.setattr(ComposeEnvironment, "prepare_configuration", succeed)
    monkeypatch.setattr(ComposeEnvironment, "start_core", start_core)
    monkeypatch.setattr(ComposeEnvironment, "close", close)

    async def exercise() -> RuntimeError:
        try:
            async with pipeline_environment():
                raise AssertionError(
                    "environment yielded after startup failure"
                )
        except RuntimeError as error:
            assert "service startup failed" in str(error)
            return error

    error = asyncio.run(exercise())
    assert len(error.__notes__) == 2
    assert error.__notes__[0].startswith(
        "Unable to collect Docker Compose diagnostics:"
    )
    assert error.__notes__[1] == (
        "Unable to clean up Docker Compose environment: cleanup failed"
    )


def _orchestration_tree_command(directory: Path) -> tuple[str, ...]:
    """Exercises the shell and loader tree without depending on Docker speed."""
    child = (
        "import os, signal, sys, time\n"
        "from pathlib import Path\n"
        "def stop(signum, frame):\n"
        f"    Path({str(directory / 'terminated')!r}).touch()\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        f"Path({str(directory / 'ready')!r}).write_text(str(os.getpid()))\n"
        "print('loading fixture layer', flush=True)\n"
        "print('loader diagnostic', file=sys.stderr, flush=True)\n"
        "time.sleep(60)\n"
    )
    parent = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        "time.sleep(60)\n"
    )
    return (sys.executable, "-c", parent)


def _cleanup_orchestration_child(directory: Path) -> None:
    """Keeps a failing cleanup regression from leaving a sleeping child."""
    ready = directory / "ready"
    if ready.exists() and not (directory / "terminated").exists():
        try:
            os.kill(int(ready.read_text()), signal.SIGKILL)
        except ProcessLookupError:
            # The child may exit between the readiness check and the signal.
            pass


def _orchestration_loader(
    monkeypatch: pytest.MonkeyPatch, directory: Path
) -> ComposeEnvironment:
    """Run the real image-loading lifecycle with a controlled subprocess tree."""
    loader = directory / "load_gateway.sh"
    loader.write_text(
        "exec " + shlex.join(_orchestration_tree_command(directory)) + "\n",
        encoding="utf-8",
    )

    def fixture_runfile(path: str) -> Path:
        if path == "tests/e2e/load_gateway.sh":
            return loader
        if path == "infrastructure/docker/docker-compose":
            return directory / "docker-compose"
        assert path == "tests/e2e/environment/compose.yaml"
        return E2E_COMPOSE

    monkeypatch.setenv("GALADRIL_E2E_IMAGES", "gateway")
    monkeypatch.setattr(e2e_environment, "runfile", fixture_runfile)
    return ComposeEnvironment()


def test_orchestration_timeout_preserves_output_and_terminates_children(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Keeps loader progress and prevents descendants from retaining pipes."""
    environment = _orchestration_loader(monkeypatch, tmp_path)
    wait_for = asyncio.wait_for

    async def shorten_loader_deadline[T](
        operation: Awaitable[T], timeout: float | None
    ) -> T:
        return await wait_for(
            operation, timeout=1.0 if timeout == 600.0 else timeout
        )

    monkeypatch.setattr(
        e2e_environment.asyncio, "wait_for", shorten_loader_deadline
    )

    async def exercise() -> None:
        with pytest.raises(
            CommandFailure, match="timed out after 600.00s"
        ) as error:
            await environment.load_images()
        assert str(error.value).endswith(
            "loading fixture layer\nloader diagnostic\n"
        )
        assert (tmp_path / "terminated").exists()

    try:
        asyncio.run(exercise())
    finally:
        _cleanup_orchestration_child(tmp_path)


def test_orchestration_cancellation_terminates_children(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Prevents a cancelled E2E owner from orphaning Docker or tar processes."""
    environment = _orchestration_loader(monkeypatch, tmp_path)

    async def ready() -> bool | None:
        return True if (tmp_path / "ready").exists() else None

    async def exercise() -> None:
        task = asyncio.create_task(environment.load_images())
        try:
            await eventually(
                ready, timeout_seconds=5.0, description="orchestration child"
            )
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert (tmp_path / "terminated").exists()

    try:
        asyncio.run(exercise())
    finally:
        _cleanup_orchestration_child(tmp_path)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))


def test_archived_storage_endpoint_resolves_a_declared_compose_service() -> (
    None
):
    """Checks the deployed archive rather than only Compose's provider name."""
    with tarfile.open(fileobj=io.BytesIO(configuration_archive())) as archive:
        content = archive.extractfile("application/connectors.yaml")
        assert content is not None
        configuration = content.read().decode()
    match = re.search(
        r'  s3:\n    endpoint: "http://([^:/]+):9000"', configuration
    )
    assert match is not None
    declared = set(
        re.findall(r"^  ([a-z0-9-]+):$", E2E_COMPOSE.read_text(), re.MULTILINE)
    )
    assert match.group(1) in declared, (
        "S3 DNS must resolve the actual storage service"
    )


def test_authentication_readiness_requires_the_public_studio_route(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def identity_request(
        _self: ComposeEnvironment,
        url: str,
        _body: Mapping[str, object] | None,
        method: str,
    ) -> Mapping[str, object]:
        assert method == "GET"
        calls.append(url)
        if url == "https://127.0.0.1:8080/healthz":
            raise CommandFailure("Public Studio route returned HTTP 503")
        return {"status": "ok"}

    monkeypatch.setattr(
        ComposeEnvironment, "identity_request", identity_request
    )
    with pytest.raises(CommandFailure, match="Public Studio"):
        asyncio.run(ComposeEnvironment().authentication_ready())
    assert calls[-1] == "https://127.0.0.1:8080/healthz"


def test_authentication_readiness_rejects_an_unexpected_public_health_response(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def identity_request(
        _self: ComposeEnvironment,
        url: str,
        _body: Mapping[str, object] | None,
        method: str,
    ) -> Mapping[str, object]:
        return (
            {"status": "starting"}
            if url.startswith("https:")
            else {"status": "ok"}
        )

    monkeypatch.setattr(
        ComposeEnvironment, "identity_request", identity_request
    )
    assert asyncio.run(ComposeEnvironment().authentication_ready()) is None


@pytest.mark.parametrize(
    ("public_keys", "expected"),
    [({}, None), ({"keys": []}, None), ({"keys": [{"kid": "visible"}]}, True)],
)
def test_authentication_readiness_accepts_the_complete_route(
    monkeypatch: pytest.MonkeyPatch,
    public_keys: Mapping[str, object],
    expected: bool | None,
) -> None:
    calls: list[str] = []

    async def identity_request(
        _self: ComposeEnvironment,
        url: str,
        _body: Mapping[str, object] | None,
        method: str,
    ) -> Mapping[str, object]:
        assert method == "GET" and _body is None
        calls.append(url)
        if url.endswith("/.well-known/jwks.json"):
            return public_keys
        return {"status": "ok"}

    monkeypatch.setattr(
        ComposeEnvironment, "identity_request", identity_request
    )
    assert asyncio.run(ComposeEnvironment().authentication_ready()) is expected
    assert calls == [
        "http://127.0.0.1:8081/healthz",
        "http://127.0.0.1:4434/health/ready",
        "http://127.0.0.1:4445/health/ready",
        "https://127.0.0.1:8080/healthz",
        "https://127.0.0.1:8080/.well-known/jwks.json",
    ]


@pytest.mark.parametrize(
    ("catalog", "expected"),
    [
        (None, None),
        ({"defaultModel": None, "models": []}, None),
        ({"defaultModel": "fixture", "models": []}, None),
        ({"defaultModel": "fixture", "models": [{"alias": "other"}]}, None),
        ({"defaultModel": "fixture", "models": [{"alias": "fixture"}]}, True),
        ({"defaultModel": "cloud", "models": [{"alias": "cloud"}]}, True),
    ],
)
def test_gateway_readiness_waits_for_the_scribe_model_catalog(
    monkeypatch: pytest.MonkeyPatch,
    catalog: dict[str, object] | None,
    expected: bool | None,
) -> None:
    async def exercise() -> None:
        def respond(request: httpx.Request) -> httpx.Response:
            assert request.headers["authorization"] == "Bearer fixture-token"
            query = _json_object(request.content, "GraphQL request").get(
                "query"
            )
            assert isinstance(query, str)
            if "scribeModels" not in query:
                return httpx.Response(
                    200, json={"data": {"__typename": "Query"}}
                )
            if catalog is None:
                return httpx.Response(
                    200,
                    json={
                        "errors": [
                            {
                                "message": "Scribe catalog transport failed",
                                "path": ["scribeModels"],
                            }
                        ]
                    },
                )
            return httpx.Response(
                200,
                json={"data": {"__typename": "Query", "scribeModels": catalog}},
            )

        async with _gateway_client(monkeypatch, respond) as gateway:
            if catalog is None:
                with pytest.raises(e2e_clients.GraphQLOperationError):
                    await gateway.ready("fixture-token")
            else:
                assert await gateway.ready("fixture-token") is expected

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("payload", "ready"),
    [
        ({"golOntologies": [], "golOntologyCanManage": True}, True),
        ({"golOntologies": [], "golOntologyCanManage": False}, None),
        ({"golOntologies": None, "golOntologyCanManage": True}, None),
    ],
)
def test_gol_readiness_checks_registry_and_creation_grants(
    monkeypatch: pytest.MonkeyPatch,
    payload: dict[str, object],
    ready: bool | None,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        query = _json_object(request.content, "GraphQL request").get("query")
        assert isinstance(query, str)
        assert "golOntologies" in query
        assert "golOntologyCanManage(action: CREATE)" in query
        return httpx.Response(200, json={"data": payload})

    async def exercise() -> bool | None:
        async with _gateway_client(monkeypatch, respond) as gateway:
            return await gateway.gol_authoring_ready("fixture-token")

    assert asyncio.run(exercise()) is ready


def test_budget_samples_export_counts_only() -> None:
    row = {
        "event": "scribe.context.totals",
        "input": 123,
        "output": 52,
        "cache_read": 11,
        "milliseconds": 1250,
        "secret": "omit",
    }
    logs = "\n".join(
        (
            "broken",
            json.dumps(row),
            json.dumps({**row, "output": "secret"}),
            json.dumps({**row, "input": True}),
            json.dumps({**row, "event": "other"}),
            json.dumps(
                {
                    "event": "scribe.context.facts",
                    "milliseconds": 19,
                    "outcome": 2,
                    "private": "omit",
                }
            ),
            json.dumps(
                {
                    "event": "scribe.context.facts",
                    "milliseconds": 19,
                    "outcome": "secret",
                }
            ),
            json.dumps(
                {
                    "event": "scribe.context.provider",
                    "consult": 1,
                    "throttled": 1,
                    "failed": 1,
                    "url": "omit",
                }
            ),
        )
    )
    assert list(e2e_environment.context_samples(logs)) == [
        "totals 123 52 11 1250",
        "facts 19 2",
        "provider 1 1 1",
    ]
