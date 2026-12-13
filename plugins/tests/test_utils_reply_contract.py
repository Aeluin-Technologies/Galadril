"""Verify automatic reply provenance, consent, and response bounds."""

import asyncio
import tempfile
import unittest
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from galadril_plugins.utils.connectors.login import VaultLogin
from galadril_plugins.utils.connectors.mime import parse_message
from galadril_plugins.utils.connectors.transport import MailTransport
from galadril_plugins.utils.models import (
    ConnectionInput,
    Credentials,
    PipelineBinding,
    Principal,
    ReplyComposition,
    ResponseProfile,
)
from galadril_plugins.utils.service import MailService, PipelineMail
from galadril_plugins.utils.store import MailError, MailStore
from pydantic import JsonValue, SecretStr, TypeAdapter

from plugins.tests.json_assertions import json_at

_JSON = TypeAdapter(JsonValue)


@asynccontextmanager
async def _reply_ports(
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


class _ScribeResponse(httpx.AsyncByteStream):
    def __init__(
        self, chunks: tuple[bytes, ...], coding: str = "identity"
    ) -> None:
        self.chunks = chunks
        self.coding = coding
        self.bytes_read = 0
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            self.bytes_read += len(chunk)
            yield chunk

    async def aclose(self) -> None:
        self.closed = True

    def respond(self, _request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, headers={"content-encoding": self.coding}, stream=self
        )


class _DeliveryPort(MailTransport):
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


class ReplyContract(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = MailStore(
            Path(directory.name) / "mail.db", {"one": b"x" * 32}, "one"
        )
        self.actor = Principal(tenant="tenant", user="owner")
        connection = self.store.create(
            self.actor,
            ConnectionInput(
                name="Mailbox",
                address="owner@example.org",
                imap_host="imap.example.org",
                smtp_host="smtp.example.org",
            ),
            Credentials(username="fixture", password=SecretStr("fixture")),
        )
        self.account = json_at(connection, "id", expected=str)
        self.binding = PipelineBinding(pipeline_id="mail", revision_id="a" * 32)
        self.transport = _DeliveryPort()
        self.service = MailService(
            self.store, self.transport, "k" * 48, "http://scribe", {}
        )
        self.service.gateway = "http://gateway"
        self.store.save_profile(
            self.actor,
            self.account,
            ResponseProfile(model="fixture", pipeline=self.binding),
        )

    def source(
        self,
        uid: int,
        *,
        sender: str = "sender@example.org",
        historical: bool = False,
        reply_allowed: bool = True,
    ) -> str:
        message = parse_message(
            (
                f"From: {sender}\r\nTo: owner@example.org\r\n"
                f"Message-ID: <{uid}@example.org>\r\nSubject: Case\r\n\r\nQuestion"
            ).encode()
        ).model_copy(
            update={"historical": historical, "reply_allowed": reply_allowed}
        )
        key = self.store.record_message(
            self.actor, self.account, "INBOX", 1, uid, message
        )
        self.store.mark_ingested(self.actor, self.account, key)
        return key

    def request(self, source: str) -> PipelineMail:
        return PipelineMail(
            tenant=self.actor.tenant,
            pipeline_id=self.binding.pipeline_id,
            revision_id=self.binding.revision_id,
            account_id=self.account,
            email_id=source,
        )

    async def test_scribe_stops_reading_when_a_complete_proposal_exceeds_budget(
        self,
    ) -> None:
        key = self.source(1)
        stream = _ScribeResponse((b" " * 1024,) * 128)
        async with _reply_ports(stream.respond):
            with self.assertRaisesRegex(
                MailError, "^Scribe email generation unavailable$"
            ):
                _ = await self.service.generate(self.actor, self.account, key)

        self.assertEqual(stream.bytes_read, 65536 + 1024)
        self.assertTrue(stream.closed)
        self.assertEqual(self.store.drafts(self.actor, self.account), [])

    async def test_scribe_checks_response_encoding_before_reading(self) -> None:
        key = self.source(1)
        stream = _ScribeResponse(
            (b'{"body":"Ordinary fixture"}',), coding="gzip"
        )
        async with _reply_ports(stream.respond):
            with self.assertRaisesRegex(
                MailError, "^Scribe email generation unavailable$"
            ):
                _ = await self.service.generate(self.actor, self.account, key)
        self.assertEqual(stream.bytes_read, 0)
        self.assertTrue(stream.closed)

    async def test_scribe_accepts_complete_proposal_at_budget(self) -> None:
        key = self.source(1)
        proposal = b'{"body":"Reply","category":"triage","summary":"Case","model":"fixture"}'.ljust(
            65536
        )
        stream = _ScribeResponse((proposal[:16384], proposal[16384:]))
        async with _reply_ports(stream.respond):
            draft = await self.service.generate(self.actor, self.account, key)

        self.assertEqual(json_at(draft, "content", "body"), "Reply")
        self.assertEqual(
            draft["analysis"], {"summary": "Case", "model": "fixture"}
        )
        self.assertEqual(
            self.store.messages(self.actor, self.account)[0]["label"], "triage"
        )
        self.assertEqual(stream.bytes_read, 65536)
        self.assertTrue(stream.closed)

    async def test_reply_honors_historical_sender_and_source_policy(
        self,
    ) -> None:
        self.store.save_profile(
            self.actor,
            self.account,
            ResponseProfile(
                model="fixture",
                pipeline=self.binding,
                allowed_senders=("sender@example.org",),
            ),
        )

        def gateway(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.host, "gateway")
            return httpx.Response(200, json={"active": True})

        cases = (
            (self.source(1, historical=True), "historical_message"),
            (self.source(2, sender="other@example.org"), "sender_not_selected"),
            (self.source(3, reply_allowed=False), "reply_not_allowed"),
        )
        async with _reply_ports(gateway):
            for key, status in cases:
                with self.subTest(status=status):
                    result = await self.service.pipeline_reply(
                        self.request(key)
                    )
                    self.assertEqual(result, {"status": status})
        self.assertEqual(self.transport.deliveries, [])
        self.assertEqual(self.store.drafts(self.actor, self.account), [])

    async def test_concurrent_pipeline_replies_deliver_one_approved_draft(
        self,
    ) -> None:
        self.store.save_profile(
            self.actor,
            self.account,
            ResponseProfile(
                model="fixture",
                pipeline=self.binding,
                mode="automatic",
                allowed_senders=("sender@example.org",),
            ),
        )
        key = self.source(1)
        calls = 0

        def replies(request: httpx.Request) -> httpx.Response:
            if request.url.host == "scribe":
                nonlocal calls
                calls += 1
                return httpx.Response(200, json={"body": "Reply"})
            self.assertEqual(request.url.host, "gateway")
            return httpx.Response(200, json={"active": True})

        request = self.request(key)
        async with _reply_ports(replies):
            outcomes = await asyncio.wait_for(
                asyncio.gather(
                    self.service.pipeline_reply(request),
                    self.service.pipeline_reply(request),
                ),
                timeout=10,
            )
            draft = self.store.drafts(self.actor, self.account)[0]
            replay = await self.service.pipeline_reply(
                request.model_copy(
                    update={"draft_id": json_at(draft, "id", expected=str)}
                )
            )
        self.assertCountEqual(
            outcomes, [{"status": "sent"}, {"status": "already_processed"}]
        )
        self.assertEqual(replay, {"status": "already_processed"})
        self.assertEqual(draft["status"], "sent")
        self.assertEqual(self.transport.deliveries, [("sender@example.org",)])
        self.assertEqual(calls, 1)

    async def test_publication_revocation_between_approval_and_send_denies_effect(
        self,
    ) -> None:
        key = self.source(1)
        policy_reads = 0
        calls: list[str] = []

        def authorize(request: httpx.Request) -> httpx.Response:
            if request.url.host == "scribe":
                calls.append("draft")
                return httpx.Response(200, json={"body": "Reply"})
            self.assertEqual(request.url.host, "gateway")
            self.assertEqual(
                request.url.path, "/internal/extensions/v1/authorize"
            )
            incoming = _JSON.validate_json(request.content)
            self.assertEqual(json_at(incoming, "tenant"), self.actor.tenant)
            self.assertEqual(json_at(incoming, "user"), self.actor.user)
            self.assertEqual(
                json_at(incoming, "revision_id"), self.binding.revision_id
            )
            if not isinstance(incoming, dict) or "resource_id" not in incoming:
                calls.append("identity")
                return httpx.Response(200, json={"active": True})

            nonlocal policy_reads
            policy_reads += 1
            calls.append("policy")
            if policy_reads == 2:
                self.assertEqual(
                    self.store.drafts(self.actor, self.account)[0]["status"],
                    "approved",
                )
                return httpx.Response(200, json={"active": False})
            return httpx.Response(
                200,
                json={
                    "active": True,
                    "pipelines": [
                        {
                            "pipeline_id": self.binding.pipeline_id,
                            "revision_id": self.binding.revision_id,
                            "policy": {
                                "sender_account_id": self.account,
                                "mode": "automatic",
                            },
                        }
                    ],
                },
            )

        async with _reply_ports(authorize):
            with self.assertRaisesRegex(
                MailError, "^Mail identity is no longer active$"
            ):
                _ = await self.service.pipeline_reply(self.request(key))
        self.assertEqual(calls, ["policy", "identity", "draft", "policy"])
        self.assertEqual(self.transport.deliveries, [])

    async def test_non_deciding_generation_keeps_attachment_limits_and_template_source(
        self,
    ) -> None:
        key = self.source(1)
        with self.assertRaisesRegex(
            MailError, "^Selected source attachment unavailable$"
        ):
            _ = await self.service.generate(
                self.actor,
                self.account,
                key,
                composition=ReplyComposition(source_attachment_indices=(1,)),
            )
        result = await self.service.generate(
            self.actor,
            self.account,
            key,
            composition=ReplyComposition(
                generation="template", template="Re: {{ subject }}"
            ),
        )
        self.assertEqual(json_at(result, "content", "body"), "Re: Case")


if __name__ == "__main__":
    unittest.main()
