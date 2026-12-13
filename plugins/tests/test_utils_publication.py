"""Authenticated mailbox publication with interrupted commits and replay."""

import hashlib
import tempfile
import unittest
from importlib.resources import files
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from galadril_plugin_runtime.instances import InstanceRejected, InstanceSettings
from galadril_plugin_sdk import PluginManifest
from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceCommit,
    VaultReference,
)
from galadril_plugins.utils.accounts.deployment import MailboxDeployment
from galadril_plugins.utils.accounts.mailbox import Mailbox
from galadril_plugins.utils.accounts.projection import ConnectorStore
from galadril_plugins.utils.connectors.mime import parse_message
from galadril_plugins.utils.errors import MailError
from galadril_plugins.utils.models import ConnectionInput
from galadril_plugins.utils.sync.publication import publish_pending
from pydantic import JsonValue, TypeAdapter

from plugins.tests.json_assertions import json_at

_OBJECT = TypeAdapter(dict[str, JsonValue])


class Publication(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        token = Path(directory.name) / "token"
        token.write_text("test-only")
        self.store = ConnectorStore(
            Path(directory.name) / "db", {"one": b"x" * 32}, "one"
        )
        manifest = PluginManifest.model_validate_json(
            files("galadril_plugins.utils").joinpath("plugin.json").read_bytes()
        )
        context = manifest.frontend["utils.input.email"].business_context
        assert context is not None
        self.settings = InstanceSettings(
            gateway_url="https://gateway.test/graphql",
            tenant_id="one",
            actor_id="owner",
            installation_id=str(uuid4()),
            workspace_id=str(uuid4()),
            capability_id="utils.input.email",
            version="1.1.0",
            context=context,
        )
        self.account = Mailbox(
            uuid4(),
            ConnectionInput(
                name="A", address="a@example.net", imap_host="imap.test"
            ),
            VaultReference(reference=str(uuid4()), revision=1),
        )
        self.deployment = MailboxDeployment(
            settings=self.settings,
            account_id=str(self.account.identifier),
            token_file=token,
            workload_key_file=token,
            publish_messages=True,
        )
        self.store.project(self.deployment, self.account, 1)
        message = parse_message(
            b"From: sender@example.net\r\nTo: a@example.net,a@example.net\r\nCc: a@example.net\r\n"
            b"Message-ID: <one@example.net>\r\nSubject: Meeting\r\n"
            b"Content-Type: multipart/mixed; boundary=x\r\n\r\n--x\r\nContent-Type: text/plain\r\n\r\nSecret body\r\n--x\r\nContent-Type: text/plain\r\nContent-Disposition: attachment; filename=note.txt\r\n\r\nPrivate attachment\r\n--x--"
        )
        self.key = self.store.record_message(
            self.deployment.actor,
            self.deployment.identifier,
            "INBOX",
            6,
            9,
            message,
        )
        self.writes: list[InstanceCommit] = []
        self.authorized = True
        self.interrupt = True
        self.generation = "a" * 32
        self.shared: dict[str, Instance] = {}

    def _pin(self, symbol: str) -> DefinitionPin:
        return DefinitionPin(
            ontology_id="communication.mail",
            symbol=symbol,
            module_version="1.0.0",
            source_revision="release",
            generation=self.generation,
            sha256="b" * 64,
            kind="relation"
            if symbol in self.settings.context.relations
            else "entity",
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        payload = _OBJECT.validate_json(request.content)
        raw = json_at(payload, "variables", "request", expected=str)
        operation = _OBJECT.validate_json(raw)
        row = Instance(
            tenant_id=self.settings.tenant_id,
            actor_id=self.settings.actor_id,
            installation_id=self.settings.installation_id,
            workspace_id=self.settings.workspace_id,
            instance_id=self.deployment.account_id,
            revision=1,
            definition=self._pin("MailboxAccount"),
            body=self.account.body(),
            state="active",
        )
        if operation.get("operation") == "get":
            if (
                not self.authorized
                or operation.get("instance_id") != self.deployment.account_id
            ):
                return httpx.Response(403)
            return httpx.Response(
                200, json={"data": {"pluginContext": row.model_dump_json()}}
            )
        if operation.get("operation") == "search":
            identity = operation["instance_id"]
            matches = [
                record
                for record in self.shared.values()
                if record.definition.symbol == operation["symbol"]
                and record.instance_id == identity
            ]
            return httpx.Response(
                200,
                json={
                    "data": {
                        "pluginContext": TypeAdapter(list[Instance])
                        .dump_json(matches)
                        .decode()
                    }
                },
            )
        if operation.get("operation") == "describe":
            pin = self._pin(json_at(operation, "symbol", expected=str))
            result: dict[str, JsonValue] = {
                "definition": _OBJECT.validate_json(pin.model_dump_json()),
                "schema": {
                    "key": pin.symbol,
                    "name": pin.symbol,
                    "kind": pin.kind,
                    "references": [],
                    "properties": [],
                    "roles": [],
                },
            }
            return httpx.Response(
                200,
                json={
                    "data": {
                        "pluginContext": _OBJECT.dump_json(result).decode()
                    }
                },
            )
        command = InstanceCommit.model_validate_json(raw)
        self.writes.append(command)
        if self.interrupt and len(self.writes) == 2:
            self.authorized = False
            return httpx.Response(503)
        saved = row.model_copy(
            update={
                "definition": command.definition,
                "body": command.body,
                "instance_id": command.instance_id,
            }
        )
        if command.definition.symbol in ("Conversation", "Correspondent"):
            if command.instance_id in self.shared:
                return httpx.Response(409)
            self.shared[command.instance_id] = saved
        return httpx.Response(
            200,
            json={"data": {"commitPluginInstance": saved.model_dump_json()}},
        )

    async def test_reuse_shared_identities_only_after_verified_migration(
        self,
    ) -> None:
        self.interrupt = False
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle)
        ) as http:

            async def publish() -> None:
                await publish_pending(
                    self.store, self.deployment, http, self.account.config
                )

            await publish()
            self.assertEqual(len(self.shared), 3)
            message = self.store.message(
                self.deployment.actor, self.deployment.identifier, self.key
            )
            self.store.record_message(
                self.deployment.actor,
                self.deployment.identifier,
                "Archive",
                7,
                42,
                message,
            )
            self.generation = "c" * 32
            with self.assertRaises(MailError):
                await publish()
            for key, old in self.shared.items():
                self.shared[key] = old.model_copy(
                    update={
                        "revision": 2,
                        "definition": self._pin(old.definition.symbol),
                    }
                )
            contact = next(
                row
                for row in self.shared.values()
                if row.definition.symbol == "Correspondent"
            )
            for invalid in (
                contact.model_copy(update={"state": "retired"}),
                contact.model_copy(
                    update={
                        "body": InstanceBody(
                            fields={
                                **contact.body.fields,
                                "address": "different@example.org",
                            }
                        )
                    }
                ),
            ):
                self.shared[contact.instance_id] = invalid
                with self.assertRaises(MailError):
                    await publish()
            self.shared[contact.instance_id] = contact.model_copy(
                update={"tenant_id": "different"}
            )
            with self.assertRaises(InstanceRejected):
                await publish()
            self.shared[contact.instance_id] = contact.model_copy(
                update={
                    "body": InstanceBody(
                        fields={**contact.body.fields, "name": "Enriched"}
                    )
                }
            )
            self.writes.clear()
            await publish()
            self.assertFalse(
                any(
                    command.definition.symbol
                    in ("Conversation", "Correspondent")
                    for command in self.writes
                )
            )
            self.assertEqual(len(self.writes), 7)

    async def test_library_association_rechecks_hash_and_exact_source_before_writing(
        self,
    ) -> None:
        from galadril_plugins.utils.sync.library import associate_attachment

        self.interrupt = False
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle)
        ) as client:
            await publish_pending(
                self.store, self.deployment, client, self.account.config
            )
        (attachment,) = (
            w for w in self.writes if w.definition.symbol == "Attachment"
        )
        source = Instance(
            tenant_id=self.settings.tenant_id,
            actor_id=self.settings.actor_id,
            installation_id=self.settings.installation_id,
            workspace_id=self.settings.workspace_id,
            instance_id=attachment.instance_id,
            revision=1,
            definition=attachment.definition,
            body=attachment.body,
            state="active",
        )
        self.assertEqual(
            source.body.fields["sha256"],
            hashlib.sha256(b"Private attachment").hexdigest(),
        )
        request_id = str(uuid4())
        document = "b" * 32
        current = source
        content = b"different attachment"
        mutations: list[InstanceCommit] = []
        downloads: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal current
            if request.method == "GET":
                downloads.append(request.url.path)
                assert request.headers["authorization"] == "Bearer test-only"
                assert "cookie" not in request.headers
                return httpx.Response(200, content=content)
            raw = json_at(
                _OBJECT.validate_json(request.content),
                "variables",
                "request",
                expected=str,
            )
            if _OBJECT.validate_json(raw).get("operation") == "get":
                return httpx.Response(
                    200,
                    json={"data": {"pluginContext": current.model_dump_json()}},
                )
            change = InstanceCommit.model_validate_json(raw)
            mutations.append(change)
            current = source.model_copy(
                update={"revision": 2, "body": change.body}
            )
            return httpx.Response(
                200,
                json={
                    "data": {"commitPluginInstance": current.model_dump_json()}
                },
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), headers={"cookie": "bad"}
        ) as http:
            client_store = self.deployment.gateway(http)

            async def associate() -> Instance:
                return await associate_attachment(
                    client_store,
                    source=source,
                    document_id=document,
                    request_id=request_id,
                )

            with self.assertRaises(InstanceRejected):
                await associate()
            self.assertFalse(mutations)
            self.assertEqual(downloads, [f"/pengolo/files/{document}"])
            content = b"Private attachment"
            current = source.model_copy(
                update={
                    "revision": 2,
                    "body": InstanceBody(
                        fields={**source.body.fields, "name": "New name"}
                    ),
                }
            )
            with self.assertRaises(InstanceRejected):
                await associate()
            self.assertEqual(len(downloads), 1)
            self.assertFalse(mutations)
            current = source
            saved = await associate()
            self.assertEqual(saved.body.documents, (document,))
            self.assertEqual(saved.body.fields, source.body.fields)
            self.assertEqual(saved.body.assertions[0].field, "sha256")
            self.assertEqual(mutations[0].expected_revision, 1)
            self.assertEqual(await associate(), saved)
            self.assertEqual(mutations[0], mutations[1])

    async def test_authorized_account_in_another_workspace_cannot_claim_cached_mail(
        self,
    ) -> None:
        self.settings = self.settings.model_copy(
            update={"workspace_id": str(uuid4())}
        )
        rebound = self.deployment.model_copy(update={"settings": self.settings})
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle)
        ) as http:
            with self.assertRaises(MailError):
                await publish_pending(
                    self.store, rebound, http, self.account.config
                )
        self.assertFalse(self.writes)

    async def test_replay_rechecks_account_and_preserves_every_business_identity(
        self,
    ) -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(self._handle)
        ) as http:

            async def publish() -> None:
                await publish_pending(
                    self.store, self.deployment, http, self.account.config
                )

            with self.assertRaises(InstanceRejected):
                await publish()
            interrupted = self.writes.copy()
            self.assertEqual(len(interrupted), 2)
            with self.assertRaises(InstanceRejected):
                await publish()
            self.assertEqual(interrupted, self.writes)

            self.authorized = True
            self.interrupt = False
            self.writes.clear()
            await publish()
            self.assertEqual(self.writes[:2], interrupted)
            committed = self.writes.copy()
            await publish()
            self.assertEqual(self.writes, committed)

        self.assertEqual(
            len({w.instance_id for w in self.writes}), len(self.writes)
        )
        self.assertCountEqual(
            [w.definition.symbol for w in self.writes],
            [
                "Message",
                "MessageOccurrence",
                "Attachment",
                "Conversation",
                "ConversationMessage",
                "Correspondent",
                "Correspondent",
                "MessageParticipant",
                "MessageParticipant",
                "MessageParticipant",
            ],
        )
        self.assertCountEqual(
            [
                w.body.fields["participation"]
                for w in self.writes
                if w.definition.symbol == "MessageParticipant"
            ],
            ["recipient", "copy", "sender"],
        )
        for command in self.writes:
            self.assertEqual(command.expected_revision, 0)
            self.assertNotIn("Secret body", command.model_dump_json())
            self.assertNotIn("Private attachment", command.model_dump_json())
            if command.definition.symbol == "MessageOccurrence":
                self.assertEqual(
                    command.body.fields["account"], self.deployment.account_id
                )
                self.assertEqual(
                    command.body.fields["message"], str(UUID(hex=self.key))
                )
                self.assertEqual(command.body.fields["uid"], "9")
                self.assertEqual(command.body.fields["uid_validity"], "6")


if __name__ == "__main__":
    unittest.main()
