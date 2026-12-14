"""Authenticated mailbox state cannot outlive an account or cross a namespace."""

import tempfile
import unittest
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from galadril_plugin_runtime.credentials import CredentialClient
from galadril_plugin_runtime.instances import InstanceSettings
from galadril_plugin_sdk.frontend import BusinessContext, VaultRequirement
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    VaultReference,
)
from galadril_plugins.utils.accounts.deployment import MailboxDeployment
from galadril_plugins.utils.accounts.mailbox import Mailbox
from galadril_plugins.utils.accounts.managed import ManagedMailbox
from galadril_plugins.utils.accounts.migration import AccountImport
from galadril_plugins.utils.accounts.projection import (
    ConnectorStore,
    managed_projection,
)
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    Principal,
)
from galadril_plugins.utils.store import MailStore
from pydantic import SecretStr


class Mailboxes(unittest.TestCase):
    def test_roundtrip_rejects_rebinding_and_confused_wire_types(self) -> None:
        key = uuid4()
        config = ConnectionInput(
            name="A",
            address="a@example.org",
            imap_host="imap.example.org",
            folders=("INBOX", "Sent"),
        )
        account = Mailbox(
            key, config, VaultReference(reference=str(uuid4()), revision=2)
        )
        body = account.body()
        self.assertEqual(Mailbox.parse(key, body), account)
        self.assertEqual(body.fields["imap_port"], "993")
        self.assertNotIn("password", body.fields)
        with self.assertRaises(ValueError):
            Mailbox.parse(uuid4(), body)
        for field, value in (
            ("enabled", "true"),
            ("imap_port", 993),
            ("credential_revision", "01"),
            ("password", "private"),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                invalid = account.body()
                invalid.fields[field] = value
                Mailbox.parse(key, invalid)


class AccountCutover(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name)
        self.owner = Principal(tenant="tenant", user="owner")
        self.legacy = MailStore(path / "legacy.db", {"old": b"x" * 32}, "old")
        self.target = ConnectorStore(
            path / "managed.db", {"new": b"y" * 32}, "new"
        )
        account = self.legacy.create(
            self.owner,
            ConnectionInput(
                name="A", address="a@example.org", imap_host="imap.example.org"
            ),
            Credentials(
                username="fixture", password=SecretStr("offline-test-only")
            ),
        )
        identifier = account["id"]
        assert isinstance(identifier, str)
        self.source_id = UUID(identifier)
        self.legacy.advance(self.owner, identifier, "INBOX", 14, 50)
        self.handle = VaultReference(reference=str(uuid4()), revision=2)
        token = path / "token"
        token.write_text("test-only")
        key = path / "key"
        key.write_text("k" * 32)
        self.deployment = MailboxDeployment(
            account_id=str(uuid4()),
            token_file=token,
            workload_key_file=key,
            settings=InstanceSettings(
                gateway_url="https://gateway.invalid/graphql",
                tenant_id=self.owner.tenant,
                actor_id=self.owner.user,
                capability_id="utils.input.email",
                version="1.1.0",
                installation_id=str(uuid4()),
                activation_revision=str(uuid4()),
                workspace_id=str(uuid4()),
                context=BusinessContext(
                    version=1,
                    ontology_id="communication.mail",
                    roots=("MailboxAccount",),
                    documents=True,
                    max_nodes=2,
                    vault=(
                        VaultRequirement(
                            slot="mailbox_credential",
                            kind="credential",
                            purposes=("service_use",),
                        ),
                    ),
                ),
            ),
        )
        self.pin = DefinitionPin(
            ontology_id="communication.mail",
            module_version="1.2.0",
            source_revision="approved",
            generation="a" * 32,
            sha256="b" * 64,
            symbol="MailboxAccount",
            kind="entity",
        )

    def test_refuse_stale_or_shared_accounts(self) -> None:
        deployment = self.deployment
        with self.assertRaises(MailError):
            AccountImport.inspect(
                self.legacy.path,
                deployment,
                2,
                self.handle,
                source_id=self.source_id,
            )
        self.legacy.grant(self.owner, self.source_id.hex, "other", ("read",))
        with self.assertRaises(MailError):
            AccountImport.inspect(
                self.legacy.path,
                deployment,
                1,
                self.handle,
                source_id=self.source_id,
            )

    async def test_checkpoint_roundtrip_and_live_revocation(self) -> None:
        deployment = self.deployment
        before = self.legacy.path.read_bytes()
        plan = AccountImport.inspect(
            self.legacy.path,
            deployment,
            1,
            self.handle,
            source_id=self.source_id,
        )
        record = Instance(
            tenant_id=self.owner.tenant,
            actor_id=self.owner.user,
            installation_id=deployment.settings.installation_id,
            workspace_id=deployment.settings.workspace_id,
            instance_id=deployment.account_id,
            definition=self.pin,
            revision=1,
            body=plan.account.body(),
            state="active",
        )
        revoked = False
        calls: list[str] = []

        def respond(request: httpx.Request) -> httpx.Response:
            if revoked:
                return httpx.Response(403)
            self.assertNotIn(b"offline-test-only", request.content)
            operation = (
                "commitPluginInstance"
                if b"commitPluginInstance" in request.content
                else "pluginContext"
            )
            calls.append(operation)
            return httpx.Response(
                200, json={"data": {operation: record.model_dump_json()}}
            )

        managed = ManagedMailbox(
            deployment,
            CredentialClient("https://bridge.invalid", SecretStr("k" * 32)),
            self.target,
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(respond)
        ) as http:
            await plan.publish(http, self.pin, uuid4(), self.target)
            self.assertEqual(calls, ["commitPluginInstance", "pluginContext"])
            self.assertEqual(self.legacy.path.read_bytes(), before)
            self.assertEqual(
                self.target.cursor(self.owner, deployment.identifier, "INBOX"),
                (14, 50),
            )
            self.assertTrue(managed_projection(self.target))
            self.assertFalse(managed_projection(self.legacy))
            with self.assertRaises(MailError):
                self.target.reveal(self.owner, deployment.identifier)
            with self.assertRaises(MailError):
                await managed.resolve(
                    http, Principal(tenant="foreign", user="owner")
                )
            login = await managed.resolve(http, self.owner)
            self.assertEqual(
                login.activation, UUID(deployment.settings.current_revision)
            )
            self.assertEqual(login.resource_revision, record.revision)
            with self.assertRaisesRegex(MailError, "TLS_FAILED"):
                login.authenticate(
                    "synchronize",
                    object(),
                    lambda _: self.fail("unexpected disclosure"),
                )
            revoked = True
            with self.assertRaises(MailError):
                await managed.resolve(http, self.owner)
        self.target.project(deployment, plan.account, 2)
        with self.assertRaises(MailError):
            self.target.project(deployment, plan.account, 1)
        other = deployment.model_copy(
            update={
                "settings": deployment.settings.model_copy(
                    update={"workspace_id": str(uuid4())}
                )
            }
        )
        with self.assertRaises(MailError):
            self.target.project(other, plan.account, 3)
        self.assertEqual(
            self.target.cursor(self.owner, deployment.identifier, "INBOX"),
            (14, 50),
        )


if __name__ == "__main__":
    unittest.main()
