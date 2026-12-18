"""Real browser login sessions shared by the end-to-end scenario actors."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import ssl
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Literal
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
import psycopg
from assertions import require_json_object
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from infrastructure.auth.tests.webauthn import VirtualAuthenticator

_COMPACT_SEGMENT = re.compile(r"[A-Za-z0-9_-]+", re.ASCII)


class AccessClaims(BaseModel):
    """The issued fixture claims observed after the real Ory login flow."""

    model_config = ConfigDict(
        frozen=True, hide_input_in_errors=True, strict=True
    )

    sub: Annotated[str, Field(min_length=1)]
    tenant_id: Annotated[str, Field(min_length=1)]
    token_use: Literal["access"]
    acr: Literal["urn:galadril:webauthn:uv"]
    mfa_generation: Annotated[int, Field(ge=0, le=2**53 - 1)]
    iss: Literal["https://aeluin.gravitalia.com"]
    aud: Literal["galadril"] | tuple[Literal["galadril"]]
    exp: Annotated[int, Field(gt=0, le=2**53 - 1)]


class _LoginNode(BaseModel):
    attributes: dict[str, object]


class _LoginForm(BaseModel):
    action: str
    nodes: list[_LoginNode]


def _trusted_target(origin: str, address: str) -> str:
    target = urljoin(origin, address)
    configured, resolved = urlsplit(origin), urlsplit(target)
    if (resolved.scheme, resolved.netloc) != (
        configured.scheme,
        configured.netloc,
    ):
        raise AssertionError("Login target is outside the trusted origin")
    return target


async def _follow_login_redirect(
    client: httpx.AsyncClient, target: str
) -> httpx.Response:
    """Let Envoy resolve a single-use redirect without repeating the exchange."""
    # The public Studio route in infrastructure/envoy/local.yaml allows 15s.
    # A token exchange alone can consume the client's default 10s read budget.
    timeout = httpx.Timeout(10.0, read=15.0)
    try:
        return await client.get(target, timeout=timeout)
    except httpx.ReadTimeout as error:
        path = urlsplit(target).path
        phase = (
            path
            if path
            in {
                "/auth/login",
                "/auth/local/callback",
                "/auth/consent",
                "/auth/callback",
                "/oauth2/auth",
                "/identity/self-service/login/browser",
            }
            else "other"
        )
        error.add_note(f"Authentication redirect timed out at {phase}")
        raise


def password_form(
    origin: str, flow: str, body: bytes
) -> tuple[str, dict[str, str]]:
    """Read hidden fields and bind a password submission to its issued flow."""
    try:
        form = _LoginForm.model_validate_json(body, strict=True)
    except ValidationError:
        raise AssertionError("Invalid browser login form") from None
    target = _trusted_target(origin, form.action)
    action = urlsplit(target)
    if (
        action.path != "/identity/self-service/login"
        or parse_qs(action.query, keep_blank_values=True).get("flow") != [flow]
        or action.fragment
    ):
        raise AssertionError("Login action does not match the browser flow")

    fields: dict[str, str] = {}
    for node in form.nodes:
        attributes = node.attributes
        if attributes.get("type") != "hidden":
            continue
        name, value = attributes.get("name"), attributes.get("value")
        if not isinstance(name, str) or not name or not isinstance(value, str):
            raise AssertionError("Invalid hidden browser login input")
        if name in fields:
            raise AssertionError("Duplicate hidden browser login input")
        fields[name] = value
    return target, fields


@dataclass(frozen=True, slots=True)
class _BrowserLogin:
    token: str
    cookies: list[dict[str, object]]


_browser_cookies: dict[tuple[str, str], list[dict[str, object]]] = {}


def browser_cookie_snapshot(user: str, tenant: str) -> list[dict[str, object]]:
    """Reuses only ephemeral fixture sessions in the real browser scenario."""
    return _browser_cookies[(tenant, user)]


PrivateRequest = Callable[
    [str, Mapping[str, object] | None, str], Awaitable[Mapping[str, object]]
]
_tokens: dict[tuple[str, str], str] = {}
_sessions: AuthenticationSessions | None = None


def authenticated_token(user: str, *, tenant_id: str = "debug_tenant") -> str:
    """Returns only a Hydra token obtained through a previous browser login."""
    token = _tokens.get((tenant_id, user))
    if token is None:
        raise RuntimeError(f"Principal {user} has not authenticated")
    return token


def initialize_authentication(
    private: PrivateRequest, origin: str, dsn: str, context: ssl.SSLContext
) -> None:
    """Scopes cached sessions to one isolated Compose environment."""
    global _sessions
    _tokens.clear()
    _browser_cookies.clear()
    _sessions = AuthenticationSessions(private, origin, dsn, context)


async def login_user(user: str, tenant: str = "debug_tenant") -> str:
    """Authenticates an existing canonical IAM user without granting rights."""
    if _sessions is None:
        raise RuntimeError("Authentication environment is not initialized")
    session = await _sessions.login(user, tenant)
    actor = (tenant, user)
    _tokens[actor] = session.token
    _browser_cookies[actor] = session.cookies
    return session.token


async def expired_token(user: str) -> str:
    """Allows the real callback to finish before testing signed expiration."""
    sessions = _sessions
    if sessions is None:
        raise RuntimeError("Authentication environment is not initialized")
    url = "http://127.0.0.1:4445/admin/clients/galadril-studio"
    original = await sessions.private(url, None, "GET")
    await sessions.private(
        url,
        dict(original)
        | {"authorization_code_grant_access_token_lifespan": "15s"},
        "PUT",
    )
    try:
        token = (await sessions.login(user, "debug_tenant")).token
    finally:
        await sessions.private(url, original, "PUT")
    claims = token_claims(token)
    remaining = max(0.0, claims.exp - time.time())
    if remaining > 17.0:
        raise AssertionError(
            "Hydra did not apply the short client token lifetime"
        )
    await asyncio.sleep(remaining + 0.2)
    return token


def token_claims(token: str) -> AccessClaims:
    """Inspect issued fixture claims, with signature verification left to Envoy."""
    segments = token.split(".")
    if len(segments) != 3 or not all(
        _COMPACT_SEGMENT.fullmatch(segment) for segment in segments
    ):
        raise AssertionError("Invalid access claims")
    payload = segments[1]
    try:
        decoded = base64.b64decode(
            payload + "=" * (-len(payload) % 4), altchars=b"-_", validate=True
        )
        return AccessClaims.model_validate_json(decoded)
    except ValueError:
        raise AssertionError("Invalid access claims") from None


class AuthenticationRateBudget:
    """Reserves complete flows without weakening the shared production limiter."""

    __slots__ = ("remaining_requests", "reset_at_ms")

    def __init__(self) -> None:
        self.remaining_requests: int | None = None
        self.reset_at_ms = 0

    async def observe(self, response: httpx.Response) -> None:
        """Keeps unexpected throttling visible on its first response."""
        if not response.request.url.path.startswith("/auth/"):
            return
        self._merge(response.headers)
        if response.status_code == 429:
            raise AssertionError(
                f"Login step {response.request.url.path} failed with HTTP 429"
            )

    def _merge(self, headers: Mapping[str, str]) -> None:
        """Malformed or delayed headers cannot replenish a known window."""
        try:
            reset = int(headers.get("x-ratelimit-reset", ""))
            remaining = int(headers.get("x-ratelimit-remaining", ""))
        except ValueError:
            # Missing or malformed metadata must not erase valid observations.
            return
        if reset <= 0 or remaining < 0:
            return
        if reset > self.reset_at_ms:
            self.reset_at_ms = reset
            self.remaining_requests = remaining
        elif reset == self.reset_at_ms:
            self.remaining_requests = (
                remaining
                if self.remaining_requests is None
                else min(self.remaining_requests, remaining)
            )

    async def reserve(
        self,
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """Leaves redirect and passkey headroom before another actor starts."""
        if self.remaining_requests is None or self.remaining_requests >= 30:
            return
        delay = max(0.0, self.reset_at_ms / 1000.0 - clock() + 0.1)
        if delay > 60.1:
            raise AssertionError(
                "Authentication rate limit reset exceeds one minute"
            )
        if delay:
            await sleep(delay)
        self.remaining_requests = None


class AuthenticationSessions:
    """Drives the shipped browser flow, including Kratos CSRF and Hydra PKCE."""

    __slots__ = (
        "private",
        "origin",
        "dsn",
        "context",
        "identities",
        "rate_budget",
        "authenticators",
    )

    def __init__(
        self,
        private: PrivateRequest,
        origin: str,
        dsn: str,
        context: ssl.SSLContext,
    ) -> None:
        self.private, self.origin, self.dsn, self.context = (
            private,
            origin,
            dsn,
            context,
        )
        self.identities: dict[tuple[str, str], tuple[str, str]] = {}
        self.rate_budget = AuthenticationRateBudget()
        self.authenticators: dict[tuple[str, str], VirtualAuthenticator] = {}

    async def provision(self, user: str, tenant: str) -> tuple[str, str]:
        key = (tenant, user)
        if key in self.identities:
            return self.identities[key]
        email = (
            hashlib.sha256(json.dumps(key).encode()).hexdigest()
            + "@e2e.invalid"
        )
        password = secrets.token_urlsafe(32)
        identity = await self.private(
            "http://127.0.0.1:4434/admin/identities",
            {
                "schema_id": "local",
                "traits": {"email": email},
                "metadata_admin": {
                    "galadril": {"tenant_id": tenant, "user_id": user}
                },
                "credentials": {"password": {"config": {"password": password}}},
            },
            "POST",
        )
        external_subject = identity.get("id")
        assert isinstance(external_subject, str) and external_subject, (
            "Kratos fixture identity must have an identifier"
        )
        async with await psycopg.AsyncConnection.connect(
            self.dsn
        ) as connection:
            await connection.execute(
                "INSERT INTO sso_tenant_settings(tenant_id,passkey_mfa) VALUES(%s,true) ON CONFLICT(tenant_id) DO UPDATE SET passkey_mfa=true",
                (tenant,),
            )
            await connection.execute(
                "INSERT INTO iam_external_identities(tenant_id,connection_id,external_subject,user_id) VALUES(%s,'kratos',%s,%s)",
                (tenant, external_subject, user),
            )
        self.identities[key] = (email, password)
        return email, password

    async def login(self, user: str, tenant: str) -> _BrowserLogin:
        """Complete a login without publishing the browser credentials."""
        email, password = await self.provision(user, tenant)
        await self.rate_budget.reserve()
        async with httpx.AsyncClient(
            verify=self.context,
            timeout=10,
            event_hooks={"response": [self.rate_budget.observe]},
        ) as client:
            response = await client.post(
                self.origin + "/auth/start",
                headers={"Origin": self.origin},
                data={"email": email},
            )
            for _step in range(25):
                if response.status_code not in (302, 303):
                    raise AssertionError(
                        f"Login step {response.request.url.path} failed with HTTP {response.status_code}"
                    )
                target = _trusted_target(
                    self.origin, response.headers["location"]
                )
                if target == self.origin + "/login?continue=1":
                    raise AssertionError(
                        "Email discovery requested a second login page"
                    )
                destination = urlsplit(target)
                flows = parse_qs(destination.query, keep_blank_values=True).get(
                    "flow"
                )
                if destination.path == "/login" and flows is not None:
                    if len(flows) != 1 or not flows[0]:
                        raise AssertionError(
                            "Login redirect has invalid flow binding"
                        )
                    flow = flows[0]
                    ui_response = await client.get(
                        self.origin + "/auth/local/flow", params={"flow": flow}
                    )
                    ui_response.raise_for_status()
                    action, fields = password_form(
                        self.origin, flow, ui_response.content
                    )
                    fields.update(
                        identifier=email, password=password, method="password"
                    )
                    response = await client.post(
                        action,
                        data=fields,
                        headers={"Origin": self.origin},
                    )
                elif target == self.origin + "/login?mfa=1":
                    if client.cookies.get("__Host-galadril-token"):
                        raise AssertionError("Access token issued before MFA")
                    options = await client.get(
                        self.origin + "/auth/mfa/options"
                    )
                    options.raise_for_status()
                    step = require_json_object(options.content, "passkey step")
                    authenticator = self.authenticators.setdefault(
                        (tenant, user), VirtualAuthenticator()
                    )
                    response = await client.post(
                        self.origin + "/auth/mfa/verify",
                        headers={"Origin": self.origin},
                        json=authenticator.respond(step, self.origin),
                    )
                elif target == self.origin + "/":
                    token = client.cookies.get("__Host-galadril-token")
                    if not token:
                        raise AssertionError(
                            "Login did not set the access cookie"
                        )
                    claims = token_claims(token)
                    assert claims.sub == user and claims.tenant_id == tenant, (
                        "Issued access claims belong to a different fixture actor"
                    )
                    session = await client.get(self.origin + "/auth/session")
                    session.raise_for_status()
                    cookies: list[dict[str, object]] = [
                        {
                            "name": cookie.name,
                            "value": cookie.value,
                            "url": self.origin,
                            "secure": True,
                            "httpOnly": True,
                            "sameSite": "Lax",
                        }
                        for cookie in client.cookies.jar
                    ]
                    return _BrowserLogin(token, cookies)
                else:
                    response = await _follow_login_redirect(client, target)
        raise AssertionError("Login exceeded its redirect budget")
