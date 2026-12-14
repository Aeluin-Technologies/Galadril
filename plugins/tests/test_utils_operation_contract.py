"""Characterize Utils operation routing, mailbox rights, and delegated consent."""

import tempfile
import unittest
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx
from galadril_plugins.utils.accounts.discovery import (
    Discovery,
    DiscoveryError,
    DiscoveryResult,
)
from galadril_plugins.utils.accounts.oauth import OAuthClient
from galadril_plugins.utils.connectors.login import VaultLogin
from galadril_plugins.utils.connectors.mime import parse_message
from galadril_plugins.utils.connectors.transport import (
    MailTransport,
)
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    Principal,
)
from galadril_plugins.utils.service import MailService, Operation, create_app
from galadril_plugins.utils.store import MailError, MailStore
from pydantic import JsonValue, SecretStr, TypeAdapter

from plugins.tests.json_assertions import json_at

_JSON = TypeAdapter(JsonValue)


@asynccontextmanager
async def _provider_http(
    handler: Callable[[httpx.Request], httpx.Response],
) -> AsyncGenerator[None]:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler)
    ) as client:

        @asynccontextmanager
        async def open_client(
            _service: MailService,
        ) -> AsyncGenerator[httpx.AsyncClient]:
            yield client

        with patch.object(MailService, "http", new=open_client):
            yield


class _ConnectionTransport(MailTransport):
    def __init__(self) -> None:
        super().__init__()
        self.fail_authentication = False
        self.connection_tests = 0
        self.validated_servers: list[str] = []
        self.deliveries: list[tuple[str, ...]] = []

    def test_receiving(
        self, config: ConnectionInput, credentials: Credentials | VaultLogin
    ) -> None:
        self.connection_tests += 1
        if self.fail_authentication:
            raise MailError("AUTHENTICATION_FAILED")

    def validate_receiving(self, imap_host: str) -> None:
        self.validated_servers.append(imap_host)

    def send(
        self,
        config: ConnectionInput,
        credentials: Credentials | VaultLogin,
        recipients: tuple[str, ...],
        raw: bytes,
    ) -> None:
        self.deliveries.append(recipients)


class OperationContract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = MailStore(
            Path(directory.name) / "mail.db", {"one": b"x" * 32}, "one"
        )
        self.owner = Principal(tenant="tenant", user="owner")
        self.reader = Principal(tenant="tenant", user="reader")
        self.foreign_owner = Principal(tenant="foreign", user=self.owner.user)
        self.config = ConnectionInput(
            name="Support",
            address="support@example.org",
            imap_host="imap.example.org",
            smtp_host="smtp.example.org",
        )
        self.credentials = Credentials(
            username="fixture-user", password=SecretStr("fixture-password")
        )
        mailbox = self.store.create(self.owner, self.config, self.credentials)
        self.account = json_at(mailbox, "id", expected=str)
        self.transport = _ConnectionTransport()
        self.service = MailService(
            self.store,
            self.transport,
            "k" * 48,
            "http://scribe",
            {},
            oauth_clients={
                "google": OAuthClient(
                    client_id="fixture-client",
                    client_secret=SecretStr("fixture-client-secret"),
                    redirect_uri="https://mail.example.org/settings/email",
                )
            },
            tracking_origin="https://mail.example.org",
            tracking_key="t" * 48,
        )
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(self.service)),
                base_url="http://utils",
            )
        )

    async def test_resource_choices_are_bounded_by_live_mailbox_rights(
        self,
    ) -> None:
        response = await self.operation(self.owner, "resource_options")
        self.assertEqual(
            _JSON.validate_json(response.content),
            [{"value": self.account, "label": "Support · support@example.org"}],
        )
        for actor in (self.reader, self.foreign_owner):
            response = await self.operation(actor, "resource_options")
            self.assertEqual(_JSON.validate_json(response.content), [])
        denied = await self.operation(
            self.owner, "resource_options", delegated=True
        )
        self.assertEqual(denied.status_code, 403)

    async def test_declarative_settings_project_and_mutate_only_current_mailboxes(
        self,
    ) -> None:
        accounts = await self.operation(self.owner, "settings_accounts")
        self.assertEqual(accounts.status_code, 200)
        row = json_at(_JSON.validate_json(accounts.content), 0)
        self.assertEqual(json_at(row, "account"), self.account)
        self.assertEqual(json_at(row, "account_revision"), 1)
        self.assertEqual(json_at(row, "imap_host"), "imap.example.org")
        self.assertEqual(json_at(row, "can_grant"), True)
        self.assertNotIn("fixture-user", accounts.text)
        self.assertNotIn("fixture-password", accounts.text)

        payload: dict[str, JsonValue] = {
            "account": self.account,
            "account_revision": 1,
            "folders": "INBOX, Reports",
            "enabled": True,
            "ingest": True,
            "ingest_historical": False,
            "poll_seconds": 120,
        }
        for actor in (self.reader, self.foreign_owner):
            rejected = await self.operation(
                actor, "settings_update_collection", payload
            )
            self.assertEqual(rejected.status_code, 403)
        changed = await self.operation(
            self.owner, "settings_update_collection", payload
        )
        self.assertEqual(changed.status_code, 200)
        updated = _JSON.validate_json(changed.content)
        self.assertEqual(json_at(updated, "folders"), "INBOX, Reports")
        self.assertIs(json_at(updated, "ingest_historical"), False)
        self.assertEqual(json_at(updated, "account_revision"), 2)
        stale = await self.operation(
            self.owner, "settings_update_collection", payload
        )
        self.assertEqual(stale.status_code, 409)

    async def test_declarative_passwords_are_verified_and_never_echoed(
        self,
    ) -> None:
        payload: dict[str, JsonValue] = {
            "name": "New mailbox",
            "address": "new@example.org",
            "imap_host": "imap.example.org",
            "username": "private-login",
            "password": "private-password",
        }
        for extra in (
            {"auth": "google"},
            {"tenant": "foreign"},
            {"imap_host": "https://imap.example.org"},
            {"ingest": "true"},
        ):
            result = await self.operation(
                self.owner, "settings_create", payload | extra
            )
            self.assertEqual(result.status_code, 422)
            self.assertNotIn("private-password", result.text)
        self.assertEqual(self.transport.connection_tests, 0)

        self.transport.fail_authentication = True
        refused = await self.operation(self.owner, "settings_create", payload)
        self.assertEqual(refused.status_code, 400)
        self.assertNotIn("private-password", refused.text)
        self.assertEqual(len(self.store.accounts(self.owner)), 1)
        self.transport.fail_authentication = False
        saved = await self.operation(self.owner, "settings_create", payload)
        self.assertEqual(saved.status_code, 200)
        self.assertNotIn("private-password", saved.text)
        self.assertNotIn("private-login", saved.text)
        self.assertEqual(self.transport.connection_tests, 2)

        rotated_to_other_host = await self.operation(
            self.owner,
            "settings_rotate",
            account=self.account,
            account_revision=1,
            imap_host="other.example.org",
            password="replacement",
        )
        self.assertEqual(rotated_to_other_host.status_code, 409)
        self.assertEqual(self.transport.connection_tests, 2)

        self.transport.fail_authentication = True
        denied_rotation = await self.operation(
            self.owner,
            "settings_rotate",
            account=self.account,
            account_revision=1,
            imap_host="imap.example.org",
            password="replacement",
        )
        self.assertEqual(denied_rotation.status_code, 400)
        _, current = self.store.connection(self.owner, self.account, "use")
        self.assertEqual(current.password, self.credentials.password)
        self.assertNotIn("replacement", denied_rotation.text)

    async def test_declarative_discovery_allows_manual_setup_on_dns_failure(
        self,
    ) -> None:
        async def unavailable(
            _discovery: Discovery, _address: str
        ) -> DiscoveryResult:
            raise DiscoveryError("Mail discovery timed out")

        with patch.object(Discovery, "discover", new=unavailable):
            fallback = await self.operation(
                self.owner, "settings_discover", address="new@example.org"
            )
        self.assertEqual(fallback.status_code, 200)
        self.assertEqual(
            _JSON.validate_json(fallback.content),
            {"imap_status": "unavailable", "smtp_status": "unavailable"},
        )

    async def test_declarative_grants_exclude_delivery_and_revoke_live_access(
        self,
    ) -> None:
        denied = await self.operation(
            self.owner,
            "settings_grant",
            account=self.account,
            target_user=self.reader.user,
            rights=["send"],
        )
        self.assertEqual(denied.status_code, 422)
        grants: tuple[tuple[list[JsonValue], int], ...] = (
            (["use"], 200),
            ([], 403),
        )
        for rights, status in grants:
            changed = await self.operation(
                self.owner,
                "settings_grant",
                account=self.account,
                target_user=self.reader.user,
                rights=rights,
            )
            self.assertEqual(changed.status_code, 200)
            tested = await self.operation(
                self.reader, "settings_test", account=self.account
            )
            self.assertEqual(tested.status_code, status)
        self.assertEqual(self.transport.connection_tests, 1)

    async def operation(
        self,
        actor: Principal,
        action: str,
        payload: dict[str, JsonValue] | None = None,
        /,
        *,
        delegated: bool = False,
        **fields: JsonValue,
    ) -> httpx.Response:
        return await self.client.post(
            "/operation",
            json={"operation": action, **(payload or {}), **fields},
            headers=self._bridge_headers(actor, delegated=delegated),
        )

    async def historical_operation(
        self,
        actor: Principal,
        name: str,
        *,
        delegated: bool = False,
        **fields: JsonValue,
    ) -> JsonValue:
        return await self.service.operate(
            actor,
            Operation.model_validate({"operation": name, **fields}),
            delegated=delegated,
        )

    def _bridge_headers(
        self, actor: Principal, *, delegated: bool = False
    ) -> dict[str, str]:
        return {
            "x-extension-key": "k" * 48,
            "x-extension-tenant": actor.tenant,
            "x-extension-user": actor.user,
            "x-extension-delegated": "true" if delegated else "false",
        }

    async def test_read_only_worker_does_not_dispatch_deferred_mail_requests(
        self,
    ) -> None:
        for path in ("decide", "context", "compose", "reply"):
            with self.subTest(path=path):
                result = await self.client.post(
                    f"/pipeline/{path}",
                    headers=self._bridge_headers(self.owner),
                    json={},
                )
                self.assertEqual(result.status_code, 404)
        tracked = await self.client.post(
            "/tracking/open",
            headers={"x-email-tracking-key": "t" * 48},
            json={},
        )
        self.assertEqual(tracked.status_code, 404)
        for name, fields in (
            (
                "send",
                {"account": self.account, "draft": "a" * 32, "revision": 1},
            ),
            ("thread", {"account": self.account, "message": "a" * 32}),
            ("generate", {"account": self.account, "message": "a" * 32}),
        ):
            with (
                self.subTest(name=name),
                patch.object(MailService, "operate") as operation,
            ):
                denied = await self.client.post(
                    "/operation",
                    json={"operation": name, **fields},
                    headers=self._bridge_headers(self.owner),
                )
                self.assertEqual(denied.status_code, 403)
                operation.assert_not_called()
        allowed = await self.operation(self.owner, "accounts")
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(
            (
                await self.operation(self.owner, "accounts", delegated=True)
            ).status_code,
            403,
        )

    async def test_enrollment_separates_discovery_from_provider_consent(
        self,
    ) -> None:
        async def discover(
            _discovery: Discovery, domain: str
        ) -> DiscoveryResult:
            return DiscoveryResult(
                domain=domain,
                imap=(),
                smtp=(),
                imap_status="absent",
                smtp_status="absent",
            )

        with patch.object(Discovery, "discover", new=discover):
            discovered = await self.operation(
                self.owner, "discover", domain="EXAMPLE.ORG"
            )
        self.assertEqual(discovered.status_code, 200)
        self.assertEqual(
            json_at(_JSON.validate_json(discovered.content), "domain"),
            "example.org",
        )
        providers = await self.operation(self.owner, "consent_providers")
        self.assertEqual(_JSON.validate_json(providers.content), ["google"])

        servers: dict[str, JsonValue] = {
            "imap_host": "imap.example.org",
            "smtp_host": "smtp.example.org",
            "smtp_port": 587,
        }
        validated = await self.operation(
            self.owner, "validate_servers", servers=servers
        )
        self.assertEqual(validated.status_code, 200)
        self.assertEqual(
            self.transport.validated_servers,
            ["imap.example.org"],
        )
        self.assertEqual(self.transport.connection_tests, 0)

        config = _JSON.validate_json(self.config.model_dump_json())
        imported = await self.operation(
            self.owner,
            "create",
            config=config,
            credentials={
                "username": "fixture-user",
                "password": "fixture-auth",
                "auth": "google",
            },
        )
        self.assertEqual(imported.status_code, 400)
        self.assertEqual(len(self.store.accounts(self.owner)), 1)

        started = await self.operation(
            self.owner,
            "consent_begin",
            provider="google",
            address="new@example.org",
        )
        self.assertEqual(started.status_code, 200)
        url = urlsplit(
            json_at(_JSON.validate_json(started.content), "url", expected=str)
        )
        query = parse_qs(url.query)
        self.assertEqual(url.hostname, "accounts.google.com")
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["prompt"], ["consent"])
        state = query["state"][0]

        exchanges: list[str] = []

        def token(request: httpx.Request) -> httpx.Response:
            exchanges.append(request.url.host)
            return httpx.Response(
                200,
                json={
                    "access_token": "fixture-access",
                    "refresh_token": "fixture-refresh",
                },
            )

        async with _provider_http(token):
            denied = await self.operation(
                self.foreign_owner,
                "consent_complete",
                state=state,
                code="fixture-code",
            )
            self.assertEqual(denied.status_code, 400)
            self.assertEqual(exchanges, [])

            connected = await self.operation(
                self.owner, "consent_complete", state=state, code="fixture-code"
            )
            self.assertEqual(connected.status_code, 200)
            result = _JSON.validate_json(connected.content)
            self.assertEqual(
                json_at(result, "config", "address"), "new@example.org"
            )
            self.assertEqual(
                json_at(result, "config", "imap_host"), "imap.gmail.com"
            )
            self.assertNotIn("fixture-access", connected.text)
            self.assertNotIn("fixture-refresh", connected.text)

            replay = await self.operation(
                self.owner, "consent_complete", state=state, code="fixture-code"
            )
            self.assertEqual(replay.status_code, 400)

        self.assertEqual(exchanges, ["oauth2.googleapis.com"])
        self.assertEqual(self.transport.connection_tests, 1)

    async def test_mailbox_enrollment_and_verification_need_no_delivery_server(
        self,
    ) -> None:
        created = await self.operation(
            self.owner,
            "create",
            config={
                "name": "Incoming only",
                "address": "inbox@example.org",
                "imap_host": "imap.example.org",
                "ingest": True,
            },
            credentials={
                "username": "incoming",
                "password": "fixture-password",
            },
        )
        self.assertEqual(created.status_code, 200)
        mailbox = _JSON.validate_json(created.content)
        account = json_at(mailbox, "id", expected=str)
        self.assertEqual(json_at(mailbox, "config", "smtp_host"), "")
        self.assertEqual(
            (
                await self.operation(self.owner, "test", account=account)
            ).status_code,
            200,
        )
        validated = await self.operation(
            self.owner,
            "validate_servers",
            servers={"imap_host": "imap.example.org"},
        )
        self.assertEqual(validated.status_code, 200)
        self.assertEqual(self.transport.validated_servers, ["imap.example.org"])
        self.assertEqual(self.transport.connection_tests, 1)

    async def test_generation_label_approval_and_delivery_use_the_mailbox_workflow(
        self,
    ) -> None:
        self.service.gateway = "http://gateway"
        message = parse_message(
            b"From: sender@example.org\r\nTo: support@example.org\r\n"
            b"Message-ID: <workflow@example.org>\r\nSubject: Support\r\n\r\nQuestion"
        )
        key = self.store.record_message(
            self.owner, self.account, "INBOX", 1, 1, message
        )

        def replies(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/utils/draft":
                self.assertEqual(request.url.host, "scribe")
                return httpx.Response(200, json={"body": "Proposed answer"})
            self.assertEqual(request.url.host, "gateway")
            self.assertEqual(
                request.url.path, "/internal/extensions/v1/authorize"
            )
            return httpx.Response(200, json={"active": True})

        original_profile = await self.historical_operation(
            self.owner, "profile", account=self.account
        )
        self.assertIsNone(original_profile)
        await self.historical_operation(
            self.owner,
            "save_profile",
            account=self.account,
            profile={"model": "fixture"},
        )

        profile = await self.historical_operation(
            self.owner, "profile", account=self.account
        )
        self.assertEqual(json_at(profile, "model"), "fixture")

        async with _provider_http(replies):
            generated = await self.historical_operation(
                self.owner, "generate", account=self.account, message=key
            )

            draft = generated
            self.assertEqual(
                json_at(draft, "content", "body"), "Proposed answer"
            )
            identifier = json_at(draft, "id", expected=str)
            revision = json_at(draft, "revision", expected=int)

            stored = await self.historical_operation(
                self.owner, "draft", account=self.account, draft=identifier
            )
            self.assertEqual(json_at(stored, "status"), "draft")
            listing = await self.historical_operation(
                self.owner, "drafts_page", account=self.account
            )
            self.assertEqual(
                json_at(listing, "items", 0, "id"),
                identifier,
            )
            self.assertEqual(self.transport.deliveries, [])
            labeled = await self.historical_operation(
                self.owner,
                "label",
                account=self.account,
                message=key,
                label="triaged",
            )
            self.assertEqual(labeled, {"ok": True})
            inbox = await self.historical_operation(
                self.owner, "messages", account=self.account
            )
            self.assertEqual(
                json_at(inbox, "items", 0, "label"),
                "triaged",
            )

            approved = await self.historical_operation(
                self.owner,
                "approve",
                account=self.account,
                draft=identifier,
                revision=revision,
            )
            self.assertEqual(approved, {"ok": True})
            delivered = await self.historical_operation(
                self.owner,
                "send",
                account=self.account,
                draft=identifier,
                revision=revision,
            )
            self.assertEqual(delivered, {"ok": True})
            with self.assertRaises(MailError):
                await self.historical_operation(
                    self.owner,
                    "send",
                    account=self.account,
                    draft=identifier,
                    revision=revision,
                )

        self.assertEqual(self.transport.deliveries, [("sender@example.org",)])

    async def test_delegation_minimizes_disclosure_and_does_not_grant_consent(
        self,
    ) -> None:
        interactive = await self.operation(self.owner, "accounts")
        self.assertEqual(interactive.status_code, 200)
        self.assertEqual(
            json_at(
                _JSON.validate_json(interactive.content), 0, "config", "name"
            ),
            self.config.name,
        )
        delegated = await self.operation(self.owner, "accounts", delegated=True)
        self.assertEqual(delegated.status_code, 403)
        self.assertNotIn(self.account, delegated.text)

        content: dict[str, JsonValue] = {
            "to": ["recipient@example.org"],
            "subject": "Draft",
            "body": "Fixture",
            "track_opens": True,
        }
        got = await self.operation(
            self.owner,
            "save_draft",
            account=self.account,
            content=content,
            delegated=True,
        )
        self.assertEqual(got.status_code, 403)
        self.assertEqual(self.store.drafts(self.owner, self.account), [])

        draft = await self.historical_operation(
            self.owner, "save_draft", account=self.account, content=content
        )
        self.assertIs(json_at(draft, "content", "track_opens"), True)
        for action in ("approve", "send"):
            refused = await self.operation(
                self.owner,
                action,
                account=self.account,
                draft=json_at(draft, "id", expected=str),
                revision=json_at(draft, "revision", expected=int),
                delegated=True,
            )
            self.assertEqual(refused.status_code, 403)
        stored = self.store.draft(
            self.owner, self.account, json_at(draft, "id", expected=str)
        )
        self.assertEqual(stored["status"], "draft")

    async def test_rejecting_incomplete_operations_preserves_authorization_order(
        self,
    ) -> None:
        for action in (
            "draft",
            "message",
            "save_draft",
            "approve",
            "send",
            "generate",
            "label",
        ):
            with self.subTest(action=action):
                allowed_but_incomplete = await self.operation(
                    self.owner, action, account=self.account
                )
                self.assertEqual(allowed_but_incomplete.status_code, 403)
                refused = await self.operation(
                    self.foreign_owner, action, account=self.account
                )
                self.assertEqual(refused.status_code, 403)
        self.assertEqual(self.store.drafts(self.owner, self.account), [])
        self.assertEqual(self.transport.deliveries, [])

    async def test_wire_validation_rejects_unscoped_or_invalid_operations(
        self,
    ) -> None:
        cases: tuple[tuple[str, dict[str, JsonValue]], ...] = (
            ("messages", {}),
            ("discover", {}),
            ("validate_servers", {}),
            ("contacts", {"query": " "}),
            ("thread", {"account": self.account}),
            ("attachment", {"account": self.account, "message": "a" * 32}),
            ("opens", {"account": self.account}),
            ("proposal_status", {}),
            ("accounts", {"account": self.account}),
        )
        for action, fields in cases:
            with self.subTest(action=action):
                invalid = await self.client.post(
                    "/operation",
                    json={"operation": action, **fields},
                    headers=self._bridge_headers(self.owner),
                )
                self.assertEqual(invalid.status_code, 422)

    async def test_message_view_bounds_body_without_leaking_delegated_binary(
        self,
    ) -> None:
        content = b"Public page " * 2200
        message = parse_message(
            b"From: sender@example.org\r\nTo: support@example.org\r\n"
            b"Message-ID: <paged@example.org>\r\nSubject: Support\r\n"
            b"Content-Type: multipart/mixed; boundary=fixture\r\n\r\n"
            b"--fixture\r\nContent-Type: text/plain\r\n\r\n"
            + content
            + b"\r\n--fixture\r\nContent-Type: application/octet-stream\r\n"
            b"Content-Disposition: attachment; filename=sample.bin\r\n"
            b"Content-Transfer-Encoding: base64\r\n\r\nZml4dHVyZQ==\r\n--fixture--"
        )
        key = self.store.record_message(
            self.owner, self.account, "INBOX", 1, 1, message
        )
        full = await self.historical_operation(
            self.owner, "message", account=self.account, message=key
        )
        payload = full
        if not isinstance(payload, dict):
            self.fail("Expected a complete message object")
        self.assertNotIn("next_offset", payload)
        self.assertEqual(json_at(payload, "body"), message.body)
        self.assertEqual(
            json_at(payload, "attachments", 0, "content"), "Zml4dHVyZQ=="
        )

        page = await self.historical_operation(
            self.owner, "message", account=self.account, message=key, offset=0
        )
        window = page
        self.assertEqual(json_at(window, "body"), message.body[:16384])
        self.assertEqual(json_at(window, "next_offset"), 16384)
        self.assertEqual(
            json_at(window, "attachments", 0, "content"), "Zml4dHVyZQ=="
        )

        delegated = await self.historical_operation(
            self.owner,
            "message",
            account=self.account,
            message=key,
            delegated=True,
        )
        redacted = delegated
        self.assertEqual(json_at(redacted, "body"), message.body[:16384])
        self.assertEqual(json_at(redacted, "next_offset"), 16384)
        self.assertEqual(json_at(redacted, "attachments", 0, "content"), "")

    async def test_administration_preserves_scope_revision_and_live_grants(
        self,
    ) -> None:
        granted = await self.operation(
            self.owner,
            "grant",
            account=self.account,
            user=self.reader.user,
            rights=["read"],
        )
        self.assertEqual(granted.status_code, 200)
        self.assertEqual(_JSON.validate_json(granted.content), {"ok": True})
        grants = await self.operation(
            self.owner, "grants", account=self.account
        )
        self.assertEqual(
            _JSON.validate_json(grants.content),
            [{"user": self.reader.user, "rights": ["read"]}],
        )

        self.assertEqual(self.store.drafts(self.reader, self.account), [])
        for actor in (self.reader, self.foreign_owner):
            redacted = await self.operation(
                actor, "reveal", account=self.account
            )
            self.assertEqual(redacted.status_code, 403)
            self.assertNotIn("fixture", redacted.text)
        visible = await self.operation(
            self.owner, "reveal", account=self.account
        )
        self.assertEqual(
            _JSON.validate_json(visible.content),
            {"username": "fixture-user", "auth": "password"},
        )
        self.assertNotIn("fixture-password", visible.text)
        audit = await self.operation(self.owner, "audit", account=self.account)
        events = _JSON.validate_json(audit.content)
        self.assertEqual(json_at(events, 0, "action"), "credentials_revealed")
        self.assertNotIn("fixture-password", audit.text)

        config = _JSON.validate_json(
            self.config.model_copy(update={"name": "Renamed"}).model_dump_json()
        )
        stale = await self.operation(
            self.owner,
            "update",
            account=self.account,
            revision=2,
            config=config,
        )
        self.assertEqual(stale.status_code, 409)
        changed = await self.operation(
            self.owner,
            "update",
            account=self.account,
            revision=1,
            config=config,
        )
        self.assertEqual(changed.status_code, 200)
        changed_config = _JSON.validate_json(changed.content)
        self.assertEqual(json_at(changed_config, "config", "name"), "Renamed")

        revoked = await self.operation(
            self.owner,
            "grant",
            account=self.account,
            user=self.reader.user,
            rights=[],
        )
        self.assertEqual(revoked.status_code, 200)
        with self.assertRaisesRegex(MailError, "FORBIDDEN"):
            self.store.drafts(self.reader, self.account)
        wrong_scope = await self.operation(
            self.foreign_owner, "delete", account=self.account, revision=2
        )
        self.assertEqual(wrong_scope.status_code, 403)
        removed = await self.operation(
            self.owner, "delete", account=self.account, revision=2
        )
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(self.store.accounts(self.owner), [])

    async def test_connection_verification_preserves_status_and_rights(
        self,
    ) -> None:
        refused = await self.operation(
            self.foreign_owner, "test", account=self.account
        )
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(self.transport.connection_tests, 0)

        sending_before = self.store.accounts(self.owner)[0]["sending_status"]
        self.transport.fail_authentication = True
        failed = await self.operation(self.owner, "test", account=self.account)
        self.assertEqual(failed.status_code, 400)
        self.assertEqual(
            _JSON.validate_json(failed.content),
            {"detail": "AUTHENTICATION_FAILED"},
        )
        accounts = self.store.accounts(self.owner)
        self.assertEqual(json_at(accounts[0], "sending_status"), sending_before)

        self.transport.fail_authentication = False
        verified = await self.operation(
            self.owner, "test", account=self.account
        )
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(_JSON.validate_json(verified.content), {"ok": True})
        self.assertEqual(self.transport.connection_tests, 2)
        self.assertEqual(
            json_at(self.store.accounts(self.owner)[0], "sending_status"),
            sending_before,
        )


if __name__ == "__main__":
    unittest.main()
