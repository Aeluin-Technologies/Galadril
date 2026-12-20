"""Mailbox history remains private and cannot acquire sending authority."""

import asyncio
import json
import os
import tempfile
import threading
import unittest
from collections.abc import AsyncGenerator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from time import tzset
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from galadril_pipeline.config import PipelineStep, StepType
from galadril_pipeline.events import PipelineCommand
from galadril_pipeline.telemetry_contract import VisionResourceClass
from galadril_plugin_sdk import PluginScope
from galadril_plugins.utils.connectors.login import VaultLogin
from galadril_plugins.utils.connectors.mime import compose_reply, parse_message
from galadril_plugins.utils.connectors.transport import MailTransport
from galadril_plugins.utils.models import (
    Attachment,
    ConnectionInput,
    Credentials,
    DraftInput,
    MailMessage,
    Principal,
    ResponseProfile,
)
from galadril_plugins.utils.service import MailService, Operation, create_app
from galadril_plugins.utils.store import MailError, MailStore
from pydantic import JsonValue, SecretStr, TypeAdapter, ValidationError

from plugins.tests.json_assertions import json_at

_JSON = TypeAdapter(JsonValue)


def _messages(value: JsonValue) -> list[JsonValue]:
    messages = json_at(value, "messages")
    if not isinstance(messages, list):
        raise AssertionError("Expected a message list")
    return messages


class _RecordingTransport(MailTransport):
    def __init__(self) -> None:
        super().__init__()
        self.deliveries: list[tuple[str, ...]] = []

    def send(
        self,
        config: ConnectionInput,
        credentials: Credentials | VaultLogin,
        recipients: tuple[str, ...],
        raw: bytes,
    ) -> None:
        self.deliveries.append(recipients)


@asynccontextmanager
async def _history_http(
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


class History(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.store = MailStore(
            Path(self.directory.name) / "mail.db", {"one": b"h" * 32}, "one"
        )
        self.owner = Principal(tenant="one", user="owner")
        self.config = ConnectionInput(
            name="Mail",
            address="me@example.org",
            imap_host="imap.example.org",
            smtp_host="smtp.example.org",
        )
        mailbox = self.store.create(
            self.owner,
            self.config,
            Credentials(username="me", password=SecretStr("private")),
        )
        self.account = json_at(mailbox, "id", expected=str)
        self.message = parse_message(
            b"From: sender@example.org\r\nTo: me@example.org\r\nMessage-ID: <source@example.org>\r\nSubject: Question\r\nContent-Type: multipart/mixed; boundary=x\r\n\r\n--x\r\nContent-Type: text/plain\r\n\r\nQuestion\r\n--x\r\nContent-Type: text/plain\r\nContent-Disposition: attachment; filename=note.txt\r\n\r\nPrivate attachment\r\n--x--"
        )
        self.message_id = self.store.record_message(
            self.owner, self.account, "INBOX", 1, 1, self.message
        )

    def test_cancelled_sync_discards_late_imap_results_before_releasing_account(
        self,
    ) -> None:
        entered, release, stopped = (
            threading.Event(),
            threading.Event(),
            threading.Event(),
        )
        message = self.message

        class SlowTransport(MailTransport):
            def sync(
                self,
                config: ConnectionInput,
                credentials: Credentials | VaultLogin,
                cursor: Callable[[str], tuple[int | None, int]],
                consume: Callable[[str, int, int, MailMessage], None],
                advance: Callable[[str, int, int], None],
                *,
                history_boundary: Callable[[str, int, int], int] | None = None,
            ) -> int:
                entered.set()
                try:
                    if not release.wait(5):
                        raise TimeoutError
                    consume("INBOX", 1, 2, message)
                    advance("INBOX", 1, 2)
                    return 1
                finally:
                    stopped.set()

        async def run() -> None:
            service = MailService(
                self.store, SlowTransport(), "k" * 48, "http://scribe", {}
            )
            task = asyncio.create_task(service.sync(self.owner, self.account))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                task.cancel()
                await asyncio.sleep(0)
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertTrue(stopped.is_set())

        asyncio.run(run())
        self.assertEqual(
            self.store.cursor(self.owner, self.account, "INBOX"), (1, 1)
        )
        self.assertEqual(len(self.store.messages(self.owner, self.account)), 1)

    def test_attachment_receipt_survives_interrupted_upload_and_restart(
        self,
    ) -> None:
        from galadril_plugin_runtime.ingestion import (
            IngestionError,
            IngestionSettings,
        )

        token = Path(self.directory.name) / "token"
        token.write_text("test-only")
        settings = IngestionSettings(
            gateway_url="https://gateway.test/graphql",
            storage_origins=("https://objects.test",),
            tenant_id=self.owner.tenant,
            subject=self.owner.user,
            group_id="email",
        )
        uploads: list[bytes] = []
        completed: list[str] = []
        stages = 0

        def respond(request: httpx.Request) -> httpx.Response:
            nonlocal stages
            if request.method == "PUT":
                uploads.append(request.content)
                return httpx.Response(200)
            body = _JSON.validate_json(request.content)
            if "requestStagingUpload" in json_at(body, "query", expected=str):
                stages += 1
                if stages == 2:
                    return httpx.Response(503)
                data = {
                    "stageStatus": "reserved",
                    "headers": [
                        {"name": "if-none-match", "value": "*"},
                        {
                            "name": "content-type",
                            "value": json_at(
                                body,
                                "variables",
                                "declaration",
                                "mime",
                                expected=str,
                            ),
                        },
                        {
                            "name": "x-amz-checksum-sha256",
                            "value": json_at(
                                body,
                                "variables",
                                "declaration",
                                "checksum",
                                expected=str,
                            ),
                        },
                    ],
                    "stagingKey": f"one/owner/email/{stages:032x}",
                    "uploadUrl": f"https://objects.test/staging/one/owner/email/{stages:032x}",
                }
                return httpx.Response(
                    200, json={"data": {"requestStagingUpload": data}}
                )
            name = json_at(body, "variables", "name", expected=str)
            completed.append(name)
            key = f"one/raw/email/{stages:032x}/{name}"
            return httpx.Response(200, json={"data": {"completeUpload": key}})

        async def run() -> None:
            async with _history_http(respond):
                for attempt in range(3):
                    reopened = MailStore(
                        self.store.path, {"one": b"h" * 32}, "one"
                    )
                    service = MailService(
                        reopened,
                        MailTransport(),
                        "k" * 48,
                        "http://scribe",
                        {"one": (settings, token)},
                    )
                    pending = service.ingest(
                        self.owner,
                        self.account,
                        self.config,
                        pipeline_active=True,
                    )
                    if attempt == 0:
                        with self.assertRaises(IngestionError):
                            await pending
                        self.assertFalse(
                            reopened.messages(self.owner, self.account)[0][
                                "ingested"
                            ]
                        )
                    else:
                        await pending

        asyncio.run(run())
        self.assertEqual(len(uploads), 2)
        self.assertEqual(len(completed), 2)
        self.assertEqual(uploads[0], b"Private attachment")
        envelope = _JSON.validate_json(uploads[1])
        self.assertEqual(
            json_at(envelope, "resource_links", "secondary", 0, "key"),
            f"one/raw/email/{1:032x}/{completed[0]}",
        )
        message = json_at(envelope, "metadata", "message_projection_v1")
        self.assertEqual(json_at(message, "occurrence_id"), self.message_id)
        self.assertNotIn("sender", json.dumps(message))
        attachments = json_at(envelope, "metadata", "attachment_projection_v1")
        self.assertNotIn("one/raw", json.dumps(attachments))
        self.assertEqual(
            json_at(attachments, "items", 0, "sha256"),
            json_at(envelope, "resource_links", "secondary", 0, "sha256"),
        )

    def test_replayed_old_generation_cannot_rewind_an_imap_cursor(self) -> None:
        self.store.record_message(
            self.owner, self.account, "INBOX", 2, 10, self.message
        )
        for old_uid in (1, 2, 99):
            with self.assertRaises(MailError):
                self.store.record_message(
                    self.owner, self.account, "INBOX", 1, old_uid, self.message
                )
            with self.assertRaises(MailError):
                self.store.advance(
                    self.owner, self.account, "INBOX", 1, old_uid
                )
            self.assertEqual(
                self.store.cursor(self.owner, self.account, "INBOX"), (2, 10)
            )
        self.assertEqual(len(self.store.messages(self.owner, self.account)), 2)

    def test_history_paths_require_the_expected_json_containers(self) -> None:
        self.assertEqual(
            json_at({"items": [{"id": "draft"}]}, "items", 0, "id"), "draft"
        )
        with self.assertRaises(AssertionError):
            json_at({"items": "draft"}, "items", 0)
        with self.assertRaises(AssertionError):
            json_at({"items": ["draft"]}, "items", "id")
        with self.assertRaises(AssertionError):
            json_at({"items": ["draft"]}, "items", expected=str)

    def test_full_collection_does_not_enable_document_indexing(self) -> None:
        self.assertEqual(self.config.initial_sync, "all")
        self.assertFalse(self.config.ingest)

    def test_pipeline_draft_preserves_selected_attachments_for_human_send(
        self,
    ) -> None:
        from galadril_plugins.utils.models import Attachment, PipelineMailPolicy
        from galadril_plugins.utils.service import PipelineCompose, PipelineMail

        async def run() -> None:
            files = (
                Attachment(
                    name="note.txt", content_type="text/plain", content="T25l"
                ),
                Attachment(
                    name="index.txt", content_type="text/plain", content="VHdv"
                ),
            )
            message = self.message.model_copy(update={"attachments": files})
            source = self.store.record_message(
                self.owner, self.account, "INBOX", 1, 2, message
            )
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            request = PipelineCompose.model_validate(
                {
                    "tenant": self.owner.tenant,
                    "account_id": self.account,
                    "email_id": source,
                    "pipeline_id": "mail",
                    "revision_id": "a" * 32,
                    "composition": {
                        "generation": "template",
                        "template": "Please see the documents.",
                        "source_attachment_indices": [1, 2],
                    },
                }
            )
            policy = PipelineMailPolicy(
                sender_account_id=self.account, mode="automatic"
            )
            with (
                patch.object(
                    MailService,
                    "pipeline_context",
                    return_value=(self.owner, policy),
                ),
                patch.object(MailService, "authorize"),
            ):
                draft = await service.pipeline_compose(request)
                replay = await service.pipeline_compose(request)
                identifier = json_at(draft, "id", expected=str)
                self.assertEqual(replay["id"], identifier)
                self.assertNotIn("T25l", json.dumps(draft))
                self.assertNotIn("VHdv", json.dumps(replay))
                reused = self.store.record_message(
                    self.owner, self.account, "Archive", 2, 4, message
                )
                with self.assertRaises(MailError):
                    await service.pipeline_compose(
                        request.model_copy(update={"email_id": reused})
                    )
                self.assertEqual(
                    await service.pipeline_reply(
                        PipelineMail.model_validate(
                            {
                                **request.model_dump(exclude={"composition"}),
                                "draft_id": identifier,
                            }
                        )
                    ),
                    {"status": "approval_required"},
                )
            self.store.approve(self.owner, self.account, identifier, 1)
            claimed = self.store.claim_send(
                self.owner, self.account, identifier, 1
            )
            encoded = compose_reply(
                self.config.address, claimed, "<reply@example.org>"
            )
            self.assertEqual(parse_message(encoded).attachments, files)

        asyncio.run(run())

    def test_chat_cannot_approve_or_send_even_with_an_approved_draft_and_full_user_rights(
        self,
    ) -> None:
        async def run() -> None:
            transport = _RecordingTransport()
            service = MailService(
                self.store, transport, "k" * 48, "http://scribe", {}
            )
            draft = self.store.save_draft(
                self.owner,
                self.account,
                None,
                None,
                DraftInput(
                    to=("sender@example.org",),
                    subject="Reply",
                    body="For human review",
                ),
            )
            for operation in ("approve", "send"):
                with self.assertRaisesRegex(MailError, "FORBIDDEN"):
                    await service.operate(
                        self.owner,
                        Operation(
                            operation=operation,
                            account=self.account,
                            draft=json_at(draft, "id", expected=str),
                            revision=json_at(draft, "revision", expected=int),
                        ),
                        delegated=True,
                    )
            self.assertEqual(
                self.store.draft(
                    self.owner, self.account, json_at(draft, "id", expected=str)
                )["status"],
                "draft",
            )
            self.store.approve(
                self.owner,
                self.account,
                json_at(draft, "id", expected=str),
                json_at(draft, "revision", expected=int),
            )
            with self.assertRaisesRegex(MailError, "FORBIDDEN"):
                await service.operate(
                    self.owner,
                    Operation(
                        operation="send",
                        account=self.account,
                        draft=json_at(draft, "id", expected=str),
                        revision=json_at(draft, "revision", expected=int),
                    ),
                    delegated=True,
                )
            self.assertEqual(
                self.store.draft(
                    self.owner, self.account, json_at(draft, "id", expected=str)
                )["status"],
                "approved",
            )
            self.assertEqual(transport.deliveries, [])

        asyncio.run(run())

    def test_scribe_can_decline_reply_and_output_cannot_bypass_the_decision(
        self,
    ) -> None:
        from galadril_plugins.utils.models import DeployedMailPipeline
        from galadril_plugins.utils.service import (
            PipelineDecision,
            PipelineMail,
        )

        async def run() -> None:
            self.store.mark_ingested(self.owner, self.account, self.message_id)
            transport = _RecordingTransport()
            service = MailService(
                self.store, transport, "k" * 48, "http://scribe", {}
            )
            policy = DeployedMailPipeline.model_validate(
                {
                    "pipeline_id": "mail",
                    "revision_id": "a" * 32,
                    "policy": {
                        "sender_account_id": self.account,
                        "mode": "automatic",
                        "decision_required": True,
                    },
                }
            )
            request = PipelineDecision(
                tenant=self.owner.tenant,
                pipeline_id="mail",
                revision_id="a" * 32,
                account_id=self.account,
                email_id=self.message_id,
                instructions="Do not answer newsletters.",
            )
            calls: list[str] = []

            def decide(incoming: httpx.Request) -> httpx.Response:
                calls.append(incoming.url.path)
                return httpx.Response(
                    200,
                    json={
                        "should_reply": False,
                        "body": "",
                        "summary": "No answer required",
                        "category": "information",
                        "model": "local",
                    },
                )

            with (
                patch.object(
                    MailService,
                    "pipeline_policies",
                    new=AsyncMock(return_value=(policy,)),
                ),
                patch.object(MailService, "authorize", new=AsyncMock()),
            ):
                async with _history_http(decide):
                    decision = await service.pipeline_decide(request)
                    self.assertEqual(decision["status"], "not_required")
                    self.assertEqual(
                        await service.pipeline_decide(request), decision
                    )
                    output = PipelineMail(
                        tenant=request.tenant,
                        pipeline_id=request.pipeline_id,
                        revision_id=request.revision_id,
                        account_id=request.account_id,
                        email_id=request.email_id,
                        draft_id=request.draft_id,
                        decision_id=json_at(
                            decision, "decision_id", expected=str
                        ),
                    )
                    self.assertEqual(
                        await service.pipeline_reply(output),
                        {"status": "not_required"},
                    )
                    with self.assertRaises(MailError):
                        await service.pipeline_reply(
                            output.model_copy(update={"decision_id": None})
                        )
            self.assertEqual(calls, ["/utils/draft"])
            self.assertEqual(self.store.drafts(self.owner, self.account), [])
            self.assertEqual(transport.deliveries, [])

        asyncio.run(run())

    def test_scribe_selected_reply_is_sent_once_and_foreign_decisions_are_rejected(
        self,
    ) -> None:
        from galadril_plugins.utils.models import DeployedMailPipeline
        from galadril_plugins.utils.service import (
            PipelineDecision,
            PipelineMail,
        )

        async def run() -> None:
            self.store.mark_ingested(self.owner, self.account, self.message_id)
            transport = _RecordingTransport()
            service = MailService(
                self.store, transport, "k" * 48, "http://scribe", {}
            )
            policy = DeployedMailPipeline.model_validate(
                {
                    "pipeline_id": "mail",
                    "revision_id": "a" * 32,
                    "policy": {
                        "sender_account_id": self.account,
                        "mode": "automatic",
                        "decision_required": True,
                    },
                }
            )
            request = PipelineDecision(
                tenant=self.owner.tenant,
                pipeline_id="mail",
                revision_id="a" * 32,
                account_id=self.account,
                email_id=self.message_id,
                instructions="Answer questions briefly.",
            )
            with (
                patch.object(
                    MailService,
                    "pipeline_policies",
                    new=AsyncMock(return_value=(policy,)),
                ),
                patch.object(MailService, "authorize", new=AsyncMock()),
            ):
                async with _history_http(
                    lambda request: httpx.Response(
                        200,
                        json={
                            "should_reply": True,
                            "body": "A useful answer",
                            "summary": "Question",
                            "category": "support",
                            "model": "local",
                        },
                    )
                ):
                    decision = await service.pipeline_decide(request)
                    output = PipelineMail(
                        tenant=self.owner.tenant,
                        pipeline_id="mail",
                        revision_id="a" * 32,
                        account_id=self.account,
                        email_id=self.message_id,
                        draft_id=json_at(decision, "id", expected=str),
                        decision_id=json_at(
                            decision, "decision_id", expected=str
                        ),
                    )
                    with self.assertRaisesRegex(MailError, "FORBIDDEN"):
                        await service.pipeline_reply(
                            output.model_copy(update={"decision_id": None})
                        )
                    with self.assertRaises(MailError):
                        await service.pipeline_reply(
                            output.model_copy(update={"decision_id": "f" * 64})
                        )
                    outcomes = await asyncio.gather(
                        service.pipeline_reply(output),
                        service.pipeline_reply(output),
                    )
                    self.assertCountEqual(
                        outcomes,
                        [{"status": "sent"}, {"status": "already_processed"}],
                    )
                    self.assertEqual(
                        await service.pipeline_reply(output),
                        {"status": "already_processed"},
                    )
            self.assertEqual(transport.deliveries, [("sender@example.org",)])

        asyncio.run(run())

    def test_model_message_read_omits_binary_attachment_content(self) -> None:
        async def run() -> None:
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            value = await service.operate(
                self.owner,
                Operation(
                    operation="message",
                    account=self.account,
                    message=self.message_id,
                ),
                delegated=True,
            )
            self.assertEqual(json_at(value, "attachments", 0, "content"), "")
            self.assertEqual(
                json_at(value, "attachments", 0, "name"), "note.txt"
            )

        asyncio.run(run())

    def test_reply_source_is_resolved_by_server_and_rechecked_before_send(
        self,
    ) -> None:
        value = DraftInput.model_validate(
            {
                "to": ["sender@example.org"],
                "subject": "Re: Question",
                "body": "Reply",
                "reply_source": {
                    "account": self.account,
                    "message": self.message_id,
                },
                "reply_to_message_id": "<forged@example.org>",
            }
        )
        self.store.grant(
            self.owner,
            self.account,
            "writer",
            ("read", "use", "approve", "send"),
        )
        writer = Principal(tenant="one", user="writer")
        draft = self.store.save_draft(writer, self.account, None, None, value)
        self.assertEqual(
            json_at(draft["content"], "reply_to_message_id"),
            self.message.message_id,
        )
        self.assertEqual(
            json_at(draft["content"], "reply_source"),
            {"account": self.account, "message": self.message_id},
        )
        self.store.approve(
            writer,
            self.account,
            json_at(draft, "id", expected=str),
            json_at(draft, "revision", expected=int),
        )
        self.store.grant(
            self.owner, self.account, "writer", ("use", "approve", "send")
        )
        with self.assertRaises(MailError):
            self.store.claim_send(
                writer,
                self.account,
                json_at(draft, "id", expected=str),
                json_at(draft, "revision", expected=int),
            )
        self.assertEqual(
            self.store.draft(
                self.owner, self.account, json_at(draft, "id", expected=str)
            )["status"],
            "approved",
        )
        with self.assertRaises(MailError):
            self.store.save_draft(
                Principal(tenant="other", user="owner"),
                self.account,
                None,
                None,
                value,
            )

    def test_rfc_parent_survives_without_references_header(self) -> None:
        message = parse_message(
            b"From: sender@example.org\r\nMessage-ID: <child@example.org>\r\nIn-Reply-To: <source@example.org>\r\n\r\nReply"
        )
        self.assertEqual(message.in_reply_to, "<source@example.org>")
        child = self.store.record_message(
            self.owner, self.account, "INBOX", 1, 2, message
        )
        thread = self.store.thread(self.owner, self.account, child)
        self.assertEqual(
            json_at(thread["messages"], 1, "parent"), self.message.message_id
        )

    def test_history_cutoff_is_durable_across_batches_and_validity_changes(
        self,
    ) -> None:
        cutoff = self.store.history_boundary(
            self.owner, self.account, "Archive", 7, 100
        )
        self.assertEqual(cutoff, 99)
        self.store.advance(self.owner, self.account, "Archive", 7, 25)
        self.assertEqual(
            self.store.history_boundary(
                self.owner, self.account, "Archive", 7, 120
            ),
            99,
        )
        self.assertEqual(
            self.store.history_boundary(
                self.owner, self.account, "Archive", 8, 50
            ),
            49,
        )

    def test_historical_mail_never_enters_automatic_reply_queue(self) -> None:
        historical = self.message.model_copy(
            update={"historical": True, "message_id": "<old@example.org>"}
        )
        self.store.record_message(
            self.owner, self.account, "Archive", 2, 1, historical
        )
        self.assertNotIn(
            "<old@example.org>",
            [
                message.message_id
                for _, message in self.store.pending(self.owner, self.account)
            ],
        )
        self.assertTrue(
            all(
                json_at(item["message"], "message_id") != "<old@example.org>"
                for item in self.store.messages(
                    self.owner,
                    self.account,
                    pending=True,
                    include_history=False,
                )
            )
        )

    def test_ingestion_service_does_not_offer_delegated_thread_or_attachment_reads(
        self,
    ) -> None:
        async def run() -> None:
            self.store.grant(self.owner, self.account, "reader", ("read",))
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create_app(service)),
                base_url="http://mail",
            ) as client:
                for user, tenant, status in (
                    ("reader", "one", 403),
                    ("outsider", "one", 403),
                    ("owner", "other", 403),
                ):
                    for operation in (
                        {
                            "operation": "thread",
                            "account": self.account,
                            "message": self.message_id,
                        },
                        {
                            "operation": "attachment",
                            "account": self.account,
                            "message": self.message_id,
                            "attachment": 0,
                        },
                    ):
                        response = await client.post(
                            "/operation",
                            json=operation,
                            headers={
                                "x-extension-key": "k" * 48,
                                "x-extension-tenant": tenant,
                                "x-extension-user": user,
                                "x-extension-delegated": "true",
                            },
                        )
                        self.assertEqual(
                            response.status_code, status, response.text
                        )
                        self.assertNotIn("Private attachment", response.text)
                with self.assertRaises(ValidationError):
                    Operation(
                        operation="attachment",
                        account=self.account,
                        message=self.message_id,
                        attachment=-1,
                    )

        asyncio.run(run())

    def test_pdf_attachment_uses_native_parser_without_embedding_or_publication(
        self,
    ) -> None:
        import base64

        from galadril_plugins.utils.models import Attachment

        async def run() -> None:
            message = self.message.model_copy(
                update={
                    "message_id": "<pdf@example.org>",
                    "attachments": (
                        Attachment(
                            name="report.pdf",
                            content_type="application/pdf",
                            content=base64.b64encode(b"%PDF-1.7 test").decode(),
                        ),
                    ),
                }
            )
            key = self.store.record_message(
                self.owner, self.account, "INBOX", 1, 2, message
            )
            calls: list[str] = []

            def parse(request: httpx.Request) -> httpx.Response:
                calls.append(request.url.path)
                self.assertEqual(request.headers["x-extension-key"], "k" * 48)
                self.assertEqual(
                    json_at(
                        _JSON.validate_json(request.content),
                        "mime",
                        expected=str,
                    ),
                    "application/pdf",
                )
                return httpx.Response(
                    200,
                    json={
                        "parser_revision": "native",
                        "units": [{"text": "Evidence", "page": 1}],
                        "warnings": [],
                    },
                )

            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            async with _history_http(parse):
                result = await service.attachment_text(
                    self.owner, self.account, key, 0
                )
            self.assertEqual(result["text"], "Evidence")
            self.assertEqual(calls, ["/internal/extensions/v1/parse"])
            self.assertFalse(
                self.store.messages(self.owner, self.account)[0]["ingested"]
            )

        asyncio.run(run())

    def test_context_attaches_evidence_from_the_same_authorized_message(
        self,
    ) -> None:
        original = MailStore.message
        reads: list[str] = []

        def read(
            store: MailStore, actor: Principal, account: str, message: str
        ) -> MailMessage:
            reads.append(message)
            return original(store, actor, account, message)

        async def run() -> None:
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            with patch.object(MailStore, "message", read):
                result = await service.context_snapshot(
                    self.owner,
                    self.account,
                    self.message_id,
                    include_thread=False,
                    include_attachments=True,
                )
            self.assertEqual(reads, [self.message_id])
            self.assertEqual(
                json_at(result, "messages", 0, "body", expected=str), "Question"
            )
            self.assertIn(
                "Private attachment",
                json_at(
                    result,
                    "messages",
                    0,
                    "attachments",
                    0,
                    "text",
                    expected=str,
                ),
            )

        asyncio.run(run())

    def test_revoked_mailbox_cannot_transfer_a_previously_read_attachment(
        self,
    ) -> None:
        reader = Principal(tenant="one", user="reader")
        self.store.grant(self.owner, self.account, reader.user, ("read",))
        source = self.store.record_message(
            self.owner,
            self.account,
            "INBOX",
            1,
            2,
            self.message.model_copy(
                update={
                    "message_id": "<revoked@example.org>",
                    "attachments": (
                        Attachment(
                            name="source.pdf",
                            content_type="application/pdf",
                            content="AA==",
                        ),
                    ),
                }
            ),
        )
        original = MailStore.message

        def read(
            store: MailStore, actor: Principal, account: str, message: str
        ) -> MailMessage:
            bound = original(store, actor, account, message)
            store.grant(self.owner, self.account, reader.user, ())
            return bound

        def reject_http(_: httpx.Request) -> httpx.Response:
            raise AssertionError(
                "A revoked mailbox transferred attachment data"
            )

        async def run() -> None:
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            with patch.object(MailStore, "message", read):
                async with _history_http(reject_http):
                    with self.assertRaises(MailError):
                        await service.context_snapshot(
                            reader,
                            self.account,
                            source,
                            include_thread=False,
                            include_attachments=True,
                        )

        asyncio.run(run())

    def test_cancelled_thread_snapshot_keeps_its_admission_until_sql_quiesces(
        self,
    ) -> None:
        original = MailStore.thread
        release_sql = threading.Event()

        async def run() -> None:
            loop = asyncio.get_running_loop()
            in_sql = asyncio.Event()
            competitor_admitted = asyncio.Event()
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )

            def hold_sql(
                store: MailStore, actor: Principal, account: str, message: str
            ) -> dict[str, JsonValue]:
                loop.call_soon_threadsafe(in_sql.set)
                if not release_sql.wait(timeout=3):
                    raise AssertionError(
                        "The test did not release its SQL work"
                    )
                return original(store, actor, account, message)

            async def snapshot() -> None:
                async with service.pipeline_budget(2):
                    await service.context_snapshot(
                        self.owner, self.account, self.message_id
                    )

            async def compete() -> None:
                async with service.pipeline_budget(2):
                    competitor_admitted.set()

            async with AsyncExitStack() as occupied:
                for _ in range(7):
                    await occupied.enter_async_context(
                        service.pipeline_budget(2)
                    )
                with patch.object(MailStore, "thread", hold_sql):
                    owned = asyncio.create_task(snapshot())
                    waiter: asyncio.Task[None] | None = None
                    try:
                        await asyncio.wait_for(in_sql.wait(), 1)
                        owned.cancel()
                        await asyncio.sleep(0)
                        owned.cancel()
                        waiter = asyncio.create_task(compete())
                        await asyncio.sleep(0)
                        self.assertFalse(owned.done())
                        self.assertFalse(competitor_admitted.is_set())
                    finally:
                        release_sql.set()
                        with self.assertRaises(asyncio.CancelledError):
                            await owned
                        if waiter is not None:
                            await waiter
                    self.assertTrue(competitor_admitted.is_set())

        asyncio.run(run())

    def test_analysis_context_contains_thread_and_attachment_without_sending(
        self,
    ) -> None:
        async def run() -> None:
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            result = await service.context_snapshot(
                self.owner,
                self.account,
                self.message_id,
                include_attachments=True,
            )
            self.assertEqual(
                json_at(result["messages"], 0, "body", expected=str), "Question"
            )
            self.assertIn(
                "Private attachment",
                json_at(
                    result,
                    "messages",
                    0,
                    "attachments",
                    0,
                    "text",
                    expected=str,
                ),
            )
            self.assertEqual(
                len(json_at(result, "snapshot_id", expected=str)), 64
            )
            self.assertEqual(self.store.drafts(self.owner, self.account), [])

        asyncio.run(run())

    def test_automatic_reply_excludes_other_correspondents_and_rejects_addresses(
        self,
    ) -> None:
        async def run() -> None:
            for uid, sender, body in (
                (2, "sender@example.org", "Previous question"),
                (3, "other@example.org", "Private third-party message"),
            ):
                self.store.record_message(
                    self.owner,
                    self.account,
                    "INBOX",
                    1,
                    uid,
                    self.message.model_copy(
                        update={
                            "message_id": f"<{uid}@example.org>",
                            "references": self.message.message_id,
                            "sender": sender,
                            "body": body,
                            "attachments": (),
                        }
                    ),
                )
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            reply = "Please contact private@example.org."

            def draft(request: httpx.Request) -> httpx.Response:
                request_body = _JSON.validate_json(request.content)
                context = _JSON.validate_json(
                    json_at(request_body, "message", expected=str)
                )
                self.assertEqual(
                    [
                        json_at(message, "body", expected=str)
                        for message in _messages(context)
                    ],
                    ["Question", "Previous question"],
                )
                return httpx.Response(200, json={"body": reply})

            async with _history_http(draft):
                with self.assertRaisesRegex(MailError, "contact address"):
                    await service.generate(
                        self.owner,
                        self.account,
                        self.message_id,
                        automatic=True,
                        sender_account=self.account,
                    )
                self.assertEqual(
                    self.store.drafts(self.owner, self.account), []
                )
                reply = "The meeting starts at 6 p.m."
                result = await service.generate(
                    self.owner,
                    self.account,
                    self.message_id,
                    automatic=True,
                    sender_account=self.account,
                )
                self.assertEqual(result["automatic"], True)

        asyncio.run(run())

    def test_stored_reply_with_contact_address_requires_human_approval(
        self,
    ) -> None:
        draft = self.store.save_draft(
            self.owner,
            self.account,
            None,
            None,
            DraftInput(
                to=(self.message.sender,),
                subject="Re: Question",
                body="Contact directory@example.org.",
                reply_to_message_id=self.message.message_id,
            ),
            automatic=True,
        )
        with self.assertRaisesRegex(MailError, "human approval"):
            self.store.approve_automatic(
                self.owner,
                self.account,
                json_at(draft, "id", expected=str),
                self.message,
                policy=ResponseProfile(
                    model="local",
                    mode="automatic",
                    allowed_senders=(self.message.sender,),
                ),
            )
        self.assertEqual(
            self.store.draft(
                self.owner, self.account, json_at(draft, "id", expected=str)
            )["status"],
            "draft",
        )

    def test_thread_chronology_uses_message_dates_instead_of_import_order(
        self,
    ) -> None:
        late = self.message.model_copy(
            update={
                "message_id": "<late@example.org>",
                "references": "<source@example.org>",
                "date": "Tue, 20 Oct 2026 12:00:00 +0000",
            }
        )
        early = self.message.model_copy(
            update={
                "message_id": "<early@example.org>",
                "references": "<source@example.org>",
                "date": "Mon, 19 Oct 2026 12:00:00 +0000",
            }
        )
        self.store.record_message(
            self.owner, self.account, "Archive", 1, 2, late
        )
        self.store.record_message(
            self.owner, self.account, "INBOX", 1, 3, early
        )
        thread = self.store.thread(self.owner, self.account, self.message_id)
        self.assertEqual(
            [
                json_at(row, "message_id", expected=str)
                for row in _messages(thread)
            ],
            [self.message.message_id, early.message_id, late.message_id],
        )

    def test_source_only_pipeline_does_not_expose_a_mail_context_or_reply_route(
        self,
    ) -> None:
        from galadril_plugins.utils.models import DeployedMailPipeline

        async def run() -> None:
            self.store.mark_ingested(self.owner, self.account, self.message_id)
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            policy = DeployedMailPipeline(
                pipeline_id="analysis", revision_id="a" * 32, policy=None
            )
            with (
                patch.object(
                    MailService,
                    "pipeline_policies",
                    new=AsyncMock(return_value=(policy,)),
                ),
                patch.object(MailService, "authorize", new=AsyncMock()),
            ):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=create_app(service)),
                    base_url="http://mail",
                ) as client:
                    payload = {
                        "tenant": self.owner.tenant,
                        "account_id": self.account,
                        "email_id": self.message_id,
                        "pipeline_id": "analysis",
                        "revision_id": "a" * 32,
                    }
                    response = await client.post(
                        "/pipeline/context",
                        json=payload,
                        headers={"x-extension-key": "k" * 48},
                    )
                    self.assertEqual(response.status_code, 404, response.text)
                    self.assertNotIn("Private attachment", response.text)
                    denied = await client.post(
                        "/pipeline/reply",
                        json=payload,
                        headers={"x-extension-key": "k" * 48},
                    )
                    self.assertEqual(denied.status_code, 404)
            self.assertEqual(self.store.drafts(self.owner, self.account), [])

        asyncio.run(run())

    def test_reused_rfc_message_id_cannot_select_another_sources_prepared_reply(
        self,
    ) -> None:
        import hashlib

        from galadril_plugins.utils.models import ReplyComposition, ReplySource

        async def run() -> None:
            original = DraftInput(
                to=("sender@example.org",),
                subject="Re: Question",
                body="Original answer",
                reply_source=ReplySource(
                    account=self.account, message=self.message_id
                ),
            )
            self.store.save_draft(
                self.owner,
                self.account,
                None,
                None,
                original,
                automatic=True,
                source_id=hashlib.sha256(
                    self.message.message_id.encode()
                ).hexdigest(),
            )
            other = self.store.record_message(
                self.owner,
                self.account,
                "Archive",
                2,
                9,
                self.message.model_copy(
                    update={
                        "body": "A different question with a reused Message-ID"
                    }
                ),
            )
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            async with _history_http(
                lambda request: httpx.Response(
                    200,
                    json={
                        "should_reply": True,
                        "body": "A different answer",
                        "summary": "Question",
                        "category": "support",
                        "model": "local",
                    },
                )
            ):
                with self.assertRaises(MailError):
                    await service.generate(
                        self.owner,
                        self.account,
                        other,
                        automatic=True,
                        sender_account=self.account,
                        composition=ReplyComposition(decide_reply=True),
                    )

        asyncio.run(run())

    def test_context_budget_preserves_source_and_reports_omitted_evidence(
        self,
    ) -> None:
        import base64

        from galadril_plugins.utils.models import Attachment

        async def run() -> None:
            source = self.message.model_copy(
                update={
                    "message_id": "<budget@example.org>",
                    "body": "Source " * 1000,
                    "attachments": tuple(
                        Attachment(
                            name=f"note-{index}.txt",
                            content_type="text/plain",
                            content=base64.b64encode(
                                b"Attachment evidence " * 1000
                            ).decode(),
                        )
                        for index in range(3)
                    ),
                }
            )
            key = self.store.record_message(
                self.owner, self.account, "INBOX", 1, 20, source
            )
            for index in range(9):
                self.store.record_message(
                    self.owner,
                    self.account,
                    "Archive",
                    1,
                    index + 1,
                    self.message.model_copy(
                        update={
                            "message_id": f"<context-{index}@example.org>",
                            "references": "<budget@example.org>",
                            "thread_id": "<budget@example.org>",
                            "body": "Previous context " * 1000,
                        }
                    ),
                )
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            result = await service.context_snapshot(
                self.owner, self.account, key, include_attachments=True
            )
            self.assertEqual(json_at(result["messages"], 0, "email_id"), key)
            self.assertTrue(json_at(result["messages"], 0, "body_truncated"))
            self.assertTrue(
                json_at(result["messages"], 0, "attachments_truncated")
            )
            self.assertTrue(
                json_at(result["messages"], 0, "attachments", 0, "truncated")
            )
            self.assertEqual(len(_messages(result)), 8)
            warnings = result["warnings"]
            if not isinstance(warnings, list):
                self.fail("Context warnings must be a list")
            self.assertIn("partial_thread", warnings)
            self.assertIn("context_truncated", warnings)
            selected = await service.context_snapshot(
                self.owner, self.account, key, include_thread=False
            )
            self.assertEqual(len(_messages(selected)), 1)
            self.assertEqual(
                json_at(selected["messages"], 0, "attachments"), []
            )

        asyncio.run(run())

    def test_attachment_pages_unsupported_files_and_revocation_are_explicit(
        self,
    ) -> None:
        import base64

        from galadril_plugins.utils.models import Attachment

        async def run() -> None:
            source = self.message.model_copy(
                update={
                    "message_id": "<pages@example.org>",
                    "attachments": (
                        Attachment(
                            name="large.csv",
                            content_type="text/csv",
                            content=base64.b64encode(b"x" * 17000).decode(),
                        ),
                        Attachment(
                            name="archive.zip",
                            content_type="application/zip",
                            content="AA==",
                        ),
                    ),
                }
            )
            key = self.store.record_message(
                self.owner, self.account, "INBOX", 1, 2, source
            )
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            first = await service.attachment_text(
                self.owner, self.account, key, 0
            )
            second = await service.attachment_text(
                self.owner,
                self.account,
                key,
                0,
                json_at(first, "next_offset", expected=int),
            )
            self.assertEqual(
                len(json_at(first, "text", expected=str))
                + len(json_at(second, "text", expected=str)),
                17000,
            )
            self.assertEqual(second["next_offset"], 0)
            self.assertEqual(
                (
                    await service.attachment_text(
                        self.owner, self.account, key, 1
                    )
                )["warnings"],
                ["unsupported_format"],
            )
            with self.assertRaises(MailError):
                await service.attachment_text(self.owner, self.account, key, 2)
            reader = Principal(tenant="one", user="reader")
            self.store.grant(self.owner, self.account, "reader", ("read",))
            self.store.grant(self.owner, self.account, "reader", ())
            with self.assertRaises(MailError):
                await service.attachment_text(reader, self.account, key, 0)

        asyncio.run(run())

    def test_naive_message_dates_have_the_same_chronology_as_utc(self) -> None:
        dates = (
            ("offset", "Mon, 19 Oct 2026 13:00:00 +0100"),
            ("after", "Mon, 19 Oct 2026 12:00:01 +0000"),
            ("naive", "Mon, 19 Oct 2026 12:00:00"),
            ("before", "Mon, 19 Oct 2026 11:59:59 +0000"),
            ("invalid", "not a date"),
        )
        for uid, (name, date) in enumerate(dates, start=2):
            message = self.message.model_copy(
                update={
                    "message_id": f"<{name}@example.org>",
                    "references": self.message.message_id,
                    "date": date,
                }
            )
            self.store.record_message(
                self.owner, self.account, "INBOX", 1, uid, message
            )

        try:
            with patch.dict(os.environ, {"TZ": "UTC+05"}):
                tzset()
                thread = self.store.thread(
                    self.owner, self.account, self.message_id
                )
        finally:
            tzset()
        self.assertEqual(
            [
                json_at(row, "message_id", expected=str)
                for row in _messages(thread)
            ],
            [
                self.message.message_id,
                "<invalid@example.org>",
                "<before@example.org>",
                "<offset@example.org>",
                "<naive@example.org>",
                "<after@example.org>",
            ],
        )

    def test_pipeline_service_origin_and_options_cannot_override_trusted_scope(
        self,
    ) -> None:
        from galadril_plugins.utils.models import (
            EmailContextOptions,
            ReplyDecisionOptions,
        )
        from galadril_plugins.utils.pipelines.actions import email_reply

        key_file = Path(self.directory.name) / "service-key"
        key_file.write_text("k" * 48)
        step = PipelineStep(
            step="reply",
            type=StepType.ALGORITHM,
            capability_id="utils.algorithm.email",
            capability_version="1.0.0",
        )
        scope = PluginScope(self.owner.tenant, "mail", "a" * 32)
        command = PipelineCommand(
            correlation_id=uuid4(),
            pipeline=scope.pipeline_id,
            tenant_id=scope.tenant_id,
            step="reply",
            step_type=StepType.ALGORITHM,
            resource_class=VisionResourceClass.CPU,
            payload={
                "record": {
                    "raw_payload": {
                        "metadata": {
                            "source_kind": "email",
                            "account_id": self.account,
                            "email_id": self.message_id,
                            "message_id": self.message.message_id,
                            "sender": self.message.sender,
                            "recipients": list(self.message.recipients),
                        }
                    }
                }
            },
        )
        reply = email_reply(scope, step)

        for endpoint in (
            "",
            "file:///mail",
            "http://user:private@example.org",
            "http://example.org/path",
            "http://example.org?token=private",
            "http://example.org#fragment",
        ):
            with (
                self.subTest(endpoint=endpoint),
                patch.dict(
                    os.environ,
                    {
                        "UTILS_SERVICE_URL": endpoint,
                        "UTILS_SERVICE_KEY_FILE": str(key_file),
                    },
                ),
                patch.object(
                    httpx,
                    "AsyncClient",
                    side_effect=AssertionError("Rejected origin opened HTTP"),
                ),
                self.assertRaisesRegex(
                    ValueError, "^Email service deployment unavailable$"
                ),
            ):
                _ = asyncio.run(reply.execute(command, step))
        for contract in (EmailContextOptions, ReplyDecisionOptions):
            with self.assertRaises(ValidationError):
                contract.model_validate({"tenant": "foreign"})

    def test_chat_reads_long_messages_in_bounded_pages_without_binary_data(
        self,
    ) -> None:
        async def run() -> None:
            body = "Evidence " * 4000
            source = self.store.record_message(
                self.owner,
                self.account,
                "INBOX",
                1,
                99,
                self.message.model_copy(
                    update={"message_id": "<long@example.org>", "body": body}
                ),
            )
            service = MailService(
                self.store, MailTransport(), "k" * 48, "http://scribe", {}
            )
            first = await service.operate(
                self.owner,
                Operation(
                    operation="message", account=self.account, message=source
                ),
                delegated=True,
            )
            self.assertEqual(len(json_at(first, "body", expected=str)), 16384)
            second = await service.operate(
                self.owner,
                Operation(
                    operation="message",
                    account=self.account,
                    message=source,
                    offset=json_at(first, "next_offset", expected=int),
                ),
                delegated=True,
            )
            self.assertEqual(
                json_at(first, "body", expected=str)
                + json_at(second, "body", expected=str),
                body[:32768],
            )
            self.assertEqual(json_at(second, "attachments", 0, "content"), "")

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
