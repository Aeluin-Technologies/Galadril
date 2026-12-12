"""Live authentication and authorization at the Gateway boundary."""

from __future__ import annotations

import asyncio
import base64
import json
import ssl
import sys
from collections.abc import Mapping
from urllib.parse import parse_qs

import authentication
import httpx
import pytest
from authentication import (
    authenticated_token,
    browser_cookie_snapshot,
    expired_token,
    initialize_authentication,
    login_user,
    password_form,
    token_claims,
)
from gateway_scenario import gateway_scenario, provision_fixture_administrator
from pipeline_authorization import (
    exercise_extension_ui_activation,
    exercise_gateway_authorization,
    exercise_plugin_archive_import,
    exercise_revoked_administrator,
    require_staging_denial,
)
from scenario import ADMIN

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Runs the lifecycle on the production asyncio backend only."""
    return "asyncio"


_ACCESS_CLAIMS: dict[str, object] = {
    "sub": "actor",
    "tenant_id": "debug_tenant",
    "token_use": "access",
    "acr": "urn:galadril:webauthn:uv",
    "mfa_generation": 1,
    "iss": "https://aeluin.gravitalia.com",
    "aud": ["galadril"],
    "exp": 2_000_000_000,
}
_STUDIO_ORIGIN = "https://studio.invalid"
_LOGIN_ACTION = "/identity/self-service/login?flow=expected"
_CSRF_NODE = {
    "attributes": {"type": "hidden", "name": "csrf_token", "value": "fixture"}
}


def _fixture_access_token(claims: Mapping[str, object]) -> str:
    payload = base64.urlsafe_b64encode(json.dumps(claims).encode())
    return f"fixture.{payload.decode().rstrip('=')}.signature"


def _form_body(action: str, nodes: list[object]) -> bytes:
    return json.dumps({"action": action, "nodes": nodes}).encode()


def test_expiration_contract_preserves_the_active_browser_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active = _fixture_access_token(_ACCESS_CLAIMS)
    expired = _fixture_access_token(_ACCESS_CLAIMS | {"exp": 1})
    issued = iter((active, expired))
    client_changes: list[Mapping[str, object] | None] = []

    async def private_api(
        url: str, body: Mapping[str, object] | None, method: str
    ) -> Mapping[str, object]:
        if method == "PUT":
            client_changes.append(body)
        return {"client_id": "galadril-studio"}

    async def provision(
        sessions: authentication.AuthenticationSessions, user: str, tenant: str
    ) -> tuple[str, str]:
        return "actor@fixture.invalid", "fixture-password"

    def respond(request: httpx.Request) -> httpx.Response:
        match (request.method, request.url.path):
            case ("POST", "/auth/start"):
                return httpx.Response(
                    303, headers={"Location": "/login?flow=expected"}
                )
            case ("GET", "/auth/local/flow"):
                assert request.url.params.get("flow") == "expected"
                return httpx.Response(
                    200, content=_form_body(_LOGIN_ACTION, [_CSRF_NODE])
                )
            case ("POST", "/identity/self-service/login"):
                fields = parse_qs(request.content.decode())
                assert fields.get("csrf_token") == ["fixture"]
                assert fields.get("identifier") == ["actor@fixture.invalid"]
                assert fields.get("method") == ["password"]
                return httpx.Response(303, headers={"Location": "/login?mfa=1"})
            case ("GET", "/auth/mfa/options"):
                return httpx.Response(
                    200,
                    json={
                        "operation": "registration",
                        "options": {"challenge": "Zml4dHVyZQ"},
                    },
                )
            case ("POST", "/auth/mfa/verify"):
                return httpx.Response(
                    303,
                    headers={
                        "Location": "/",
                        "Set-Cookie": f"__Host-galadril-token={next(issued)}; Secure; Path=/",
                    },
                )
            case ("GET", "/auth/session"):
                return httpx.Response(200)
            case _:
                raise AssertionError(
                    "Unexpected authentication fixture request"
                )

    real_client = httpx.AsyncClient

    def browser_client(**_options: object) -> httpx.AsyncClient:
        return real_client(transport=httpx.MockTransport(respond))

    monkeypatch.setattr(
        authentication.AuthenticationSessions, "provision", provision
    )
    monkeypatch.setattr(httpx, "AsyncClient", browser_client)
    monkeypatch.setattr(authentication, "_tokens", {})
    monkeypatch.setattr(authentication, "_browser_cookies", {})
    monkeypatch.setattr(authentication, "_sessions", None)

    async def exercise() -> None:
        initialize_authentication(
            private_api, _STUDIO_ORIGIN, "fixture", ssl.create_default_context()
        )
        assert await login_user("actor") == active
        snapshot = browser_cookie_snapshot("actor", "debug_tenant")
        assert await expired_token("actor") == expired
        assert browser_cookie_snapshot("actor", "debug_tenant") == snapshot
        assert authenticated_token("actor") == active

    asyncio.run(exercise())
    assert client_changes == [
        {
            "client_id": "galadril-studio",
            "authorization_code_grant_access_token_lifespan": "15s",
        },
        {"client_id": "galadril-studio"},
    ]


@pytest.mark.parametrize("audience", ("galadril", ["galadril"]))
def test_access_claims_contract_preserves_issued_session(
    audience: object,
) -> None:
    claims = token_claims(
        _fixture_access_token(_ACCESS_CLAIMS | {"aud": audience})
    )
    assert claims.exp == 2_000_000_000
    assert claims.tenant_id == "debug_tenant"
    assert claims.sub == "actor"


@pytest.mark.parametrize(
    ("field", "invalid"),
    (
        ("exp", True),
        ("exp", "2000000000"),
        ("exp", 0),
        ("mfa_generation", False),
        ("mfa_generation", -1),
    ),
)
def test_access_claims_contract_rejects_invalid_values(
    field: str, invalid: object
) -> None:
    token = _fixture_access_token(_ACCESS_CLAIMS | {field: invalid})
    with pytest.raises(AssertionError, match="Invalid access claims"):
        token_claims(token)


@pytest.mark.parametrize(
    "token", ("fixture", "fixture.e30", "fixture..signature", "fixture...")
)
def test_access_claims_contract_rejects_malformed_compact_token(
    token: str,
) -> None:
    with pytest.raises(AssertionError, match="Invalid access claims"):
        token_claims(token)


def test_password_form_contract_preserves_the_issued_flow() -> None:
    assert password_form(
        _STUDIO_ORIGIN, "expected", _form_body(_LOGIN_ACTION, [_CSRF_NODE])
    ) == (_STUDIO_ORIGIN + _LOGIN_ACTION, {"csrf_token": "fixture"})


@pytest.mark.parametrize(
    "action",
    (
        "https://other.invalid" + _LOGIN_ACTION,
        "http://studio.invalid" + _LOGIN_ACTION,
        _LOGIN_ACTION + "&flow=",
        "/auth/unrelated?flow=expected",
        "/identity/self-service/login?flow=other",
    ),
)
def test_password_form_contract_rejects_unbound_actions(action: str) -> None:
    with pytest.raises(AssertionError):
        password_form(
            _STUDIO_ORIGIN, "expected", _form_body(action, [_CSRF_NODE])
        )


@pytest.mark.parametrize(
    "nodes",
    (
        [_CSRF_NODE, _CSRF_NODE],
        [
            {
                "attributes": {
                    "type": "hidden",
                    "name": "csrf_token",
                    "value": True,
                }
            }
        ],
        [False],
    ),
)
def test_password_form_contract_rejects_invalid_hidden_fields(
    nodes: list[object],
) -> None:
    with pytest.raises(AssertionError):
        password_form(
            _STUDIO_ORIGIN, "expected", _form_body(_LOGIN_ACTION, nodes)
        )


@pytest.mark.parametrize(
    ("status", "path", "message", "data", "accepted"),
    (
        (200, ["requestStagingUpload"], "Authorization denied", None, True),
        (401, ["requestStagingUpload"], "Authorization denied", None, False),
        (503, ["requestStagingUpload"], "Authorization denied", None, False),
        (200, ["otherField"], "Authorization denied", None, False),
        (200, ["requestStagingUpload"], "Audit unavailable", None, False),
        (
            200,
            ["requestStagingUpload"],
            "Authorization denied",
            {"opaque": "fixture"},
            False,
        ),
    ),
)
def test_staging_denial_contract(
    status: int, path: list[str], message: str, data: object, accepted: bool
) -> None:
    response = json.dumps(
        {"data": data, "errors": [{"path": path, "message": message}]}
    ).encode()
    if accepted:
        require_staging_denial(status, response)
    else:
        with pytest.raises(AssertionError):
            require_staging_denial(status, response)


async def test_gateway_authorization() -> None:
    """Checks the GraphQL surface and independently revokes the fixture admin."""
    async with gateway_scenario(
        tenant_aliases=("isolated_e2e_tenant",)
    ) as scenario:
        await exercise_gateway_authorization(scenario)
        await exercise_extension_ui_activation(
            scenario, isolated_tenant="isolated_e2e_tenant"
        )
        await exercise_plugin_archive_import(scenario)
        await provision_fixture_administrator(scenario, ADMIN)
        await exercise_revoked_administrator(scenario, ADMIN)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
