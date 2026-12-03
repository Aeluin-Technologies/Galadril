"""Characterize Utils operation routing, mailbox rights, and delegated consent."""

import tempfile
import unittest
from pathlib import Path

import httpx
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    Principal,
)
from galadril_plugins.utils.service import MailService, create_app
from galadril_plugins.utils.store import MailStore
from galadril_plugins.utils.transport import (
    MailTransport,
    SmtpAuthenticationError,
)
from pydantic import JsonValue, SecretStr, TypeAdapter

from plugins.tests.json_assertions import json_at

_JSON = TypeAdapter(JsonValue)


class _ConnectionTransport(MailTransport):
    def __init__(self) -> None:
        super().__init__()
        self.fail_authentication = False
        self.connection_tests = 0

    def test(self, config: ConnectionInput, credentials: Credentials) -> None:
        self.connection_tests += 1
        if self.fail_authentication:
            raise SmtpAuthenticationError("AUTHENTICATION_FAILED")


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
        service = MailService(
            self.store,
            self.transport,
            "k" * 48,
            "http://scribe",
            {},
            tracking_origin="https://mail.example.org",
            tracking_key="t" * 48,
        )
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(service)),
                base_url="http://utils",
            )
        )

    async def operation(
        self,
        actor: Principal,
        name: str,
        *,
        delegated: bool = False,
        **fields: JsonValue,
    ) -> httpx.Response:
        return await self.client.post(
            "/operation",
            json={"operation": name, **fields},
            headers={
                "x-utils-key": "k" * 48,
                "x-utils-tenant": actor.tenant,
                "x-utils-user": actor.user,
                "x-utils-delegated": "true" if delegated else "false",
            },
        )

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
        self.assertEqual(delegated.status_code, 200)
        grants = json_at(_JSON.validate_json(delegated.content), 0)
        if not isinstance(grants, dict):
            self.fail("Delegated account must be an object")
        self.assertEqual(grants.keys(), {"id", "rights"})
        self.assertEqual(grants["id"], self.account)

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

        got = await self.operation(
            self.owner, "save_draft", account=self.account, content=content
        )
        self.assertEqual(got.status_code, 200)
        draft = _JSON.validate_json(got.content)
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

        granted_read = await self.operation(
            self.reader, "drafts", account=self.account
        )
        self.assertEqual(granted_read.status_code, 200)
        self.assertEqual(_JSON.validate_json(granted_read.content), [])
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
        denied = await self.operation(
            self.reader, "drafts", account=self.account
        )
        self.assertEqual(denied.status_code, 403)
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

        self.transport.fail_authentication = True
        failed = await self.operation(self.owner, "test", account=self.account)
        self.assertEqual(failed.status_code, 400)
        self.assertEqual(
            _JSON.validate_json(failed.content),
            {"detail": "AUTHENTICATION_FAILED"},
        )
        accounts = self.store.accounts(self.owner)
        self.assertEqual(
            json_at(accounts, 0, "sending_status"), "authentication_failed"
        )

        self.transport.fail_authentication = False
        verified = await self.operation(
            self.owner, "test", account=self.account
        )
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(_JSON.validate_json(verified.content), {"ok": True})
        self.assertEqual(self.transport.connection_tests, 2)
        self.assertEqual(
            json_at(self.store.accounts(self.owner), 0, "sending_status"),
            "verified",
        )


if __name__ == "__main__":
    unittest.main()
