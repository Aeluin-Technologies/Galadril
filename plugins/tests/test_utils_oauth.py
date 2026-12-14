"""Verify the OAuth consent boundary without live providers or credentials."""

import base64
import hashlib
import tempfile
import unittest
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from galadril_plugins.utils.accounts.oauth import OAuthBroker, OAuthClient
from galadril_plugins.utils.models import Credentials, Principal
from galadril_plugins.utils.store import MailError, MailStore
from pydantic import SecretStr


@dataclass(slots=True)
class _Clock:
    now: int = 1_000

    def time(self) -> int:
        return self.now


class _TokenBody(httpx.AsyncByteStream):
    """Track disposal of a streamed response at the byte limit."""

    def __init__(self) -> None:
        self.chunks_read = 0
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in (b" " * 16384, b" " * 16384, b" ", b"unread"):
            self.chunks_read += 1
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


class ConsentSecurity(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = MailStore(
            Path(directory.name) / "db", {"one": b"x" * 32}, "one"
        )
        self.redirect_uri = "https://galadril.example/settings/email"
        self.owner = Principal(tenant="t", user="owner")
        self.broker = OAuthBroker(
            store,
            {
                provider: OAuthClient(
                    client_id=f"app-{provider}",
                    client_secret=SecretStr("fixture-secret"),
                    redirect_uri=self.redirect_uri,
                )
                for provider in ("google", "microsoft")
            },
        )

    def _query(
        self, actor: Principal, provider: str = "google"
    ) -> dict[str, list[str]]:
        return parse_qs(
            urlsplit(
                self.broker.start(actor, provider, "owner@example.org")
            ).query
        )

    async def test_callback_binds_identity_provider_and_pkce_verifier(
        self,
    ) -> None:
        calls: list[httpx.Request] = []

        def exchange(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(
                200,
                json={
                    "access_token": "fixture-access",
                    "refresh_token": "fixture-refresh",
                    "expires_in": 600,
                },
            )

        issuers = (
            ("google", "oauth2.googleapis.com", "/token"),
            (
                "microsoft",
                "login.microsoftonline.com",
                "/common/oauth2/v2.0/token",
            ),
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(exchange)
        ) as http:
            for provider, hostname, path in issuers:
                with self.subTest(provider=provider):
                    query = self._query(self.owner, provider)
                    self.assertEqual(query["code_challenge_method"], ["S256"])
                    (state,) = query["state"]
                    calls.clear()
                    for actor in (
                        Principal(tenant="t", user="other"),
                        Principal(tenant="foreign", user=self.owner.user),
                    ):
                        with self.assertRaisesRegex(
                            MailError, "another identity"
                        ):
                            await self.broker.finish(
                                http, actor, state, "fixture-code"
                            )
                    self.assertEqual(calls, [])

                    selected, credentials = await self.broker.finish(
                        http, self.owner, state, "fixture-code"
                    )
                    self.assertEqual(selected, provider)
                    self.assertEqual(credentials.auth, provider)
                    self.assertEqual(credentials.username, "owner@example.org")
                    self.assertEqual(
                        credentials.password, SecretStr("fixture-access")
                    )
                    self.assertEqual(
                        credentials.refresh_token, SecretStr("fixture-refresh")
                    )
                    (request,) = calls
                    self.assertEqual(
                        (
                            request.url.scheme,
                            request.url.host,
                            request.url.path,
                        ),
                        ("https", hostname, path),
                    )
                    grant = parse_qs(request.content.decode("ascii"))
                    self.assertEqual(
                        grant["grant_type"], ["authorization_code"]
                    )
                    self.assertEqual(grant["client_id"], [f"app-{provider}"])
                    self.assertEqual(grant["redirect_uri"], [self.redirect_uri])
                    self.assertEqual(grant["code"], ["fixture-code"])
                    (verifier,) = grant["code_verifier"]
                    self.assertGreater(len(verifier), 42)
                    challenge = (
                        base64.urlsafe_b64encode(
                            hashlib.sha256(verifier.encode("ascii")).digest()
                        )
                        .rstrip(b"=")
                        .decode("ascii")
                    )
                    self.assertEqual(query["code_challenge"], [challenge])

                    with self.assertRaisesRegex(MailError, "expired"):
                        await self.broker.finish(
                            http, self.owner, state, "fixture-code"
                        )
                    self.assertEqual(len(calls), 1)

    def test_expired_consent_releases_the_per_owner_pending_slots(self) -> None:
        clock = _Clock()
        with patch("galadril_plugins.utils.accounts.oauth.time", clock):
            first = self._query(self.owner)["state"][0]
            for _ in range(7):
                self._query(self.owner)
            with self.assertRaisesRegex(MailError, "Too many pending"):
                self._query(self.owner)
            self._query(Principal(tenant="foreign", user=self.owner.user))
            self._query(Principal(tenant=self.owner.tenant, user="other"))

            clock.now += 601
            with self.assertRaisesRegex(MailError, "expired"):
                self.broker.consume(self.owner, first)
            (latest,) = self._query(self.owner)["state"]
            self.assertEqual(
                self.broker.consume(self.owner, latest)["provider"], "google"
            )

    async def test_provider_redirect_is_rejected_without_second_request(
        self,
    ) -> None:
        called: list[str] = []

        def redirect(request: httpx.Request) -> httpx.Response:
            called.append(request.url.host)
            return httpx.Response(
                307, headers={"location": "https://example.invalid/token"}
            )

        (state,) = self._query(self.owner)["state"]
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(redirect), follow_redirects=True
        ) as http:
            with self.assertRaisesRegex(MailError, "needs renewal"):
                await self.broker.finish(
                    http, self.owner, state, "fixture-code"
                )
        self.assertEqual(called, ["oauth2.googleapis.com"])

    async def test_oversized_streamed_token_response_is_closed(self) -> None:
        stream = _TokenBody()

        def exchange(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=stream)

        (state,) = self._query(self.owner)["state"]
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(exchange)
        ) as http:
            with self.assertRaisesRegex(MailError, "exceeds limit"):
                await self.broker.finish(
                    http, self.owner, state, "fixture-code"
                )
        self.assertEqual(stream.chunks_read, 3)
        self.assertTrue(stream.closed)

    async def test_refresh_retains_the_current_offline_grant_without_rotation(
        self,
    ) -> None:
        clock = _Clock()
        requests: list[dict[str, list[str]]] = []

        def exchange(request: httpx.Request) -> httpx.Response:
            requests.append(parse_qs(request.content.decode("ascii")))
            return httpx.Response(
                200, json={"access_token": "fixture-access", "expires_in": 600}
            )

        granted = Credentials(
            username="owner@example.org",
            password=SecretStr("fixture-stale"),
            auth="google",
            refresh_token=SecretStr("fixture-refresh"),
            expires_at=clock.now,
        )
        with patch("galadril_plugins.utils.accounts.oauth.time", clock):
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(exchange)
            ) as http:
                fresh = await self.broker.refresh(http, granted)
                self.assertIs(await self.broker.refresh(http, fresh), fresh)
        (form,) = requests
        self.assertEqual(form["grant_type"], ["refresh_token"])
        self.assertEqual(fresh.password, SecretStr("fixture-access"))
        self.assertEqual(fresh.refresh_token, granted.refresh_token)
        self.assertEqual(fresh.expires_at, clock.now + 600)


if __name__ == "__main__":
    unittest.main()
