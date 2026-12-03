"""The production service binds identity to authenticated Gateway headers."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import httpx
from galadril_plugins.ingestion import IngestionSettings
from galadril_plugins.utils.mime import parse_message
from galadril_plugins.utils.models import (
    Attachment,
    ConnectionInput,
    Credentials,
    Principal,
    ResponseProfile,
)
from galadril_plugins.utils.service import MailService, create_app
from galadril_plugins.utils.store import MailError, MailStore
from galadril_plugins.utils.transport import MailTransport
from pydantic import SecretStr

from plugins.tests.json_assertions import json_at


class ServiceSecurity(unittest.TestCase):
    def test_directory_lookup_requires_read_access_and_hides_sender_accounts(
        self,
    ) -> None:
        from galadril_plugins.utils.contacts import (
            Contact,
            ContactPage,
            ZimbraDirectory,
        )

        class Directory(ZimbraDirectory):
            def __init__(self) -> None:
                super().__init__()
                self.calls: list[str] = []

            def search(
                self, address: str, credentials: Credentials, query: str
            ) -> ContactPage:
                self.calls.append(address)
                return ContactPage(
                    items=(
                        Contact(name="Sender", email=address),
                        Contact(name="Jean-Daniel", email="jean@example.org"),
                    )
                )

        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = MailStore(
                    Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
                )
                owner = Principal(tenant="t", user="owner")
                account = store.create(
                    owner,
                    ConnectionInput(
                        name="Mail",
                        address="owner@etu.univ-lorraine.fr",
                        imap_host="imap.example.org",
                        smtp_host="smtp.example.org",
                    ),
                    Credentials(
                        username="login", password=SecretStr("private")
                    ),
                )
                store.grant(owner, account["id"], "viewer", ("view",))
                store.grant(owner, account["id"], "reader", ("view", "read"))
                provider = Directory()
                service = MailService(
                    store,
                    MailTransport(()),
                    "k" * 40,
                    "http://scribe",
                    {},
                    contacts=provider,
                )
                for actor in (
                    Principal(tenant="t", user="viewer"),
                    Principal(tenant="other", user="owner"),
                ):
                    self.assertEqual(
                        (
                            await service.search_contacts(actor, "Jean", None)
                        ).items,
                        (),
                    )
                self.assertEqual(provider.calls, [])
                with self.assertRaises(MailError):
                    await service.search_contacts(
                        Principal(tenant="t", user="viewer"),
                        "Jean",
                        account["id"],
                    )
                page = await service.search_contacts(
                    Principal(tenant="t", user="reader"), "Jean", None
                )
                self.assertEqual(
                    [item.email for item in page.items], ["jean@example.org"]
                )
                self.assertEqual(provider.calls, ["owner@etu.univ-lorraine.fr"])

        asyncio.run(run())

    def test_read_only_mail_access_can_open_threads_and_draft_pages(
        self,
    ) -> None:
        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = MailStore(
                    Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
                )
                owner = Principal(tenant="t", user="owner")
                account = store.create(
                    owner,
                    ConnectionInput(
                        name="Mail",
                        address="owner@example.org",
                        imap_host="imap.example.org",
                        smtp_host="smtp.example.org",
                    ),
                    Credentials(
                        username="login", password=SecretStr("private")
                    ),
                )
                message = parse_message(
                    b"From: sender@example.org\r\nTo: owner@example.org\r\nMessage-ID: <read@example.org>\r\n\r\nHello"
                )
                message_id = store.record_message(
                    owner, account["id"], "INBOX", 1, 1, message
                )
                store.grant(owner, account["id"], "reader", ("view", "read"))
                service = MailService(
                    store, MailTransport(()), "k" * 40, "http://scribe", {}
                )
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=create_app(service)),
                    base_url="http://email",
                ) as client:
                    for operation in (
                        {
                            "operation": "thread",
                            "account": account["id"],
                            "message": message_id,
                        },
                        {"operation": "drafts_page", "account": account["id"]},
                    ):
                        response = await client.post(
                            "/operation",
                            json=operation,
                            headers={
                                "x-utils-key": "k" * 40,
                                "x-utils-tenant": "t",
                                "x-utils-user": "reader",
                            },
                        )
                        self.assertEqual(response.status_code, 200)

        asyncio.run(run())

    def test_proposal_status_accepts_only_a_proposal_id(self) -> None:
        from galadril_plugins.utils.service import Operation
        from pydantic import ValidationError

        self.assertEqual(
            Operation(operation="proposal_status", draft="a" * 32).draft,
            "a" * 32,
        )
        with self.assertRaises(ValidationError):
            Operation(operation="proposal_status")
        with self.assertRaises(ValidationError):
            Operation(
                operation="proposal_status", draft="a" * 32, account="b" * 32
            )

    def test_correspondence_views_accept_only_their_bounded_query_fields(
        self,
    ) -> None:
        from galadril_plugins.utils.service import Operation
        from pydantic import ValidationError

        self.assertEqual(
            Operation(
                operation="drafts_page", account="a" * 32, before=25
            ).before,
            25,
        )
        self.assertEqual(
            Operation(
                operation="thread", account="a" * 32, message="b" * 32
            ).message,
            "b" * 32,
        )
        with self.assertRaises(ValidationError):
            Operation(operation="thread", account="a" * 32)
        with self.assertRaises(ValidationError):
            Operation(
                operation="thread",
                account="a" * 32,
                message="b" * 32,
                query="unexpected",
            )

    def test_signature_configuration_failure_does_not_claim_delivery(
        self,
    ) -> None:
        from unittest.mock import AsyncMock, patch

        from galadril_plugins.utils.models import DraftInput

        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = MailStore(
                    Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
                )
                owner = Principal(tenant="t", user="owner")
                account = store.create(
                    owner,
                    ConnectionInput(
                        name="Mail",
                        address="me@example.org",
                        imap_host="imap.example.org",
                        smtp_host="smtp.example.org",
                    ),
                    Credentials(
                        username="login", password=SecretStr("private")
                    ),
                )
                draft = store.save_draft(
                    owner,
                    account["id"],
                    None,
                    None,
                    DraftInput(
                        to=("to@example.org",), subject="Hello", body="Body"
                    ),
                )
                store.approve(
                    owner, account["id"], draft["id"], draft["revision"]
                )
                service = MailService(
                    store, MailTransport(), "s" * 48, "http://scribe", {}
                )
                with (
                    patch.object(
                        MailService, "authorize", new_callable=AsyncMock
                    ),
                    patch.object(
                        MailStore,
                        "profile",
                        side_effect=MailError("Invalid signature"),
                    ) as profile,
                ):
                    with self.assertRaises(MailError):
                        await service.send(
                            owner, account["id"], draft["id"], draft["revision"]
                        )
                    profile.assert_called_once()
                self.assertEqual(
                    store.draft(owner, account["id"], draft["id"])["status"],
                    "approved",
                )

        asyncio.run(run())

    def test_discovery_is_authenticated_credential_free_and_not_delegated(
        self,
    ) -> None:
        from unittest.mock import AsyncMock, patch

        from galadril_plugins.utils.discovery import DNSResolver

        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                service = MailService(
                    MailStore(
                        Path(directory) / "mail.db", {"one": b"x" * 32}, "one"
                    ),
                    MailTransport(),
                    "k" * 48,
                    "http://scribe",
                    {},
                )
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=create_app(service)),
                    base_url="http://utils",
                ) as client:
                    headers = {
                        "x-utils-key": "k" * 48,
                        "x-utils-tenant": "t",
                        "x-utils-user": "owner",
                    }
                    body = {"operation": "discover", "domain": "example.org"}
                    self.assertEqual(
                        (
                            await client.post("/operation", json=body)
                        ).status_code,
                        403,
                    )
                    with patch.object(
                        DNSResolver,
                        "services",
                        new_callable=AsyncMock,
                        return_value=(),
                    ) as query:
                        response = await client.post(
                            "/operation", headers=headers, json=body
                        )
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(
                            response.json()["imap_status"], "absent"
                        )
                        self.assertEqual(
                            response.headers["cache-control"], "no-store"
                        )
                        self.assertEqual(query.await_count, 3)
                    self.assertEqual(
                        (
                            await client.post(
                                "/operation",
                                headers={
                                    **headers,
                                    "x-utils-delegated": "true",
                                },
                                json=body,
                            )
                        ).status_code,
                        403,
                    )
                    for extra in (
                        {
                            "credentials": {
                                "username": "private",
                                "password": "private",
                            }
                        },
                        {"domain": "http://127.0.0.1"},
                        {"domain": ""},
                    ):
                        response = await client.post(
                            "/operation",
                            headers=headers,
                            json={**body, **extra},
                        )
                        self.assertEqual(response.status_code, 422)

        asyncio.run(run())

    def test_use_permission_can_generate_without_connection_edit_permission(
        self,
    ) -> None:
        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = MailStore(
                    Path(directory) / "mail.db", {"one": b"x" * 32}, "one"
                )
                owner = Principal(tenant="t", user="owner")
                editor = Principal(tenant="t", user="drafter")
                identifier = store.create(
                    owner,
                    ConnectionInput(
                        name="Mail",
                        address="me@example.org",
                        imap_host="imap.example.org",
                        smtp_host="smtp.example.org",
                    ),
                    Credentials(username="login", password=SecretStr("secret")),
                )["id"]
                store.save_profile(
                    owner, identifier, ResponseProfile(model="local")
                )
                store.grant(owner, identifier, editor.user, ("use", "read"))
                message = store.record_message(
                    owner,
                    identifier,
                    "INBOX",
                    1,
                    1,
                    parse_message(
                        b"From: alice@example.org\r\nTo: me@example.org\r\nMessage-ID: <one@example.org>\r\nSubject: Help\r\n\r\nQuestion"
                    ),
                )
                service = MailService(
                    store, MailTransport(), "x" * 48, "http://scribe", {}
                )
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(
                        lambda request: httpx.Response(
                            200,
                            json={
                                "body": "Reply",
                                "category": "support",
                                "summary": "Question",
                                "model": "local",
                            },
                        )
                    )
                ) as client:
                    service._http = client
                    draft = await service.generate(editor, identifier, message)
                self.assertEqual(
                    json_at(draft["content"], "body", expected=str), "Reply"
                )
                self.assertEqual(
                    store.messages(owner, identifier)[0]["label"], "support"
                )

        asyncio.run(run())

    def test_account_lock_identity_survives_large_account_sets(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            service = MailService(
                MailStore(
                    Path(directory) / "mail.db", {"one": b"x" * 32}, "one"
                ),
                MailTransport(),
                "x" * 48,
                "http://scribe",
                {},
            )
            actor = Principal(tenant="t", user="owner")
            first = service.lock(actor, "a" * 32)
            for index in range(2050):
                service.lock(actor, f"{index:032x}")
            self.assertIs(service.lock(actor, "a" * 32), first)

    def test_draft_on_demand_does_not_generate_for_collected_mail(self) -> None:
        from unittest.mock import MagicMock

        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = MailStore(
                    Path(directory) / "mail.db", {"one": b"x" * 32}, "one"
                )
                actor = Principal(tenant="t", user="owner")
                config = ConnectionInput(
                    name="Mail",
                    address="me@example.org",
                    imap_host="imap.example.org",
                    smtp_host="smtp.example.org",
                )
                identifier = store.create(
                    actor,
                    config,
                    Credentials(username="login", password=SecretStr("secret")),
                )["id"]
                store.save_profile(
                    actor,
                    identifier,
                    ResponseProfile(model="local", mode="draft"),
                )
                transport = MagicMock(spec=MailTransport)

                def collect(
                    config: object,
                    credentials: object,
                    cursor: object,
                    consume,
                    advance: object,
                    *,
                    history_boundary: object,
                ):
                    consume(
                        "INBOX",
                        1,
                        1,
                        parse_message(
                            b"From: alice@example.org\r\nMessage-ID: <one@example.org>\r\n\r\nQuestion"
                        ),
                    )
                    return 1

                transport.sync.side_effect = collect
                service = MailService(
                    store, transport, "x" * 48, "http://scribe", {}
                )
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(
                        lambda request: httpx.Response(503)
                    )
                ) as client:
                    service._http = client
                    self.assertEqual(await service.sync(actor, identifier), 1)
                self.assertEqual(store.drafts(actor, identifier), [])

        asyncio.run(run())

    def test_ingestion_commits_attachments_before_the_full_structured_email(
        self,
    ) -> None:
        async def run(index_documents: bool) -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = MailStore(
                    Path(directory) / "mail.db", {"one": b"x" * 32}, "one"
                )
                actor = Principal(tenant="t", user="owner")
                config = ConnectionInput(
                    name="Mail",
                    address="me@example.org",
                    imap_host="imap.example.org",
                    smtp_host="smtp.example.org",
                    ingest=index_documents,
                )
                identifier = store.create(
                    actor,
                    config,
                    Credentials(username="login", password=SecretStr("secret")),
                )["id"]
                message = parse_message(
                    b"From: alice@example.org\r\nTo: me@example.org\r\nSubject: Work\r\n\r\nText"
                ).model_copy(
                    update={
                        "body": "x" * 5000,
                        "attachments": (
                            Attachment(
                                name="note.txt",
                                content_type="text/plain",
                                content="aGVsbG8=",
                            ),
                        ),
                    }
                )
                key = store.record_message(
                    actor, identifier, "INBOX", 7, 1, message
                )
                token = Path(directory) / "token"
                token.write_text("ingestion-token")
                settings = IngestionSettings(
                    gateway_url="http://gateway/graphql",
                    storage_origins=("http://storage",),
                    tenant_id="t",
                    subject="service",
                    group_id="email",
                )
                service = MailService(
                    store,
                    MailTransport(),
                    "x" * 48,
                    "http://scribe",
                    {"t": (settings, token)},
                )
                committed = []
                contents = []

                def gateway(request: httpx.Request) -> httpx.Response:
                    if request.method == "PUT":
                        contents.append(request.content)
                        return httpx.Response(200)
                    body = json.loads(request.content)
                    if "requestStagingUpload" in body["query"]:
                        return httpx.Response(
                            200,
                            json={
                                "data": {
                                    "requestStagingUpload": {
                                        "stagingKey": "t/service/email/"
                                        + "a" * 32,
                                        "uploadUrl": "http://storage/staging",
                                    }
                                }
                            },
                        )
                    name = body["variables"]["name"]
                    committed.append(name)
                    return httpx.Response(
                        200,
                        json={
                            "data": {"completeUpload": "t/raw/email/" + name}
                        },
                    )

                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(gateway)
                ) as client:
                    service._http = client
                    await service.ingest(
                        actor, identifier, config, pipeline_active=True
                    )
                self.assertEqual(
                    committed,
                    [
                        f"email-{identifier}-{key}-attachment-0",
                        f"email-{identifier}-{key}.json",
                    ],
                )
                envelope = json.loads(contents[-1])
                self.assertEqual(len(envelope["content"]), 5000)
                self.assertEqual(envelope["metadata"]["subject"], "Work")
                self.assertEqual(
                    envelope["metadata"]["message_reference"],
                    "GDR-" + key.upper(),
                )
                self.assertEqual(
                    envelope["metadata"]["reference"],
                    store.message(actor, identifier, key).thread_reference,
                )
                self.assertEqual(envelope["metadata"]["thread_number"], 1)
                self.assertEqual(
                    store.messages(actor, identifier, pending=True), []
                )

        for index_documents in (False, True):
            with self.subTest(index_documents=index_documents):
                asyncio.run(run(index_documents))

    def test_disabled_background_owner_is_rejected_before_provider_access(
        self,
    ) -> None:
        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                service = MailService(
                    MailStore(
                        Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
                    ),
                    MailTransport(),
                    "k" * 48,
                    "http://scribe",
                    {},
                )
                service.gateway = "http://gateway"
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(
                        lambda request: httpx.Response(
                            403, json={"detail": "disabled"}
                        )
                    )
                ) as client:
                    service._http = client
                    with self.assertRaises(MailError):
                        await service.authorize(
                            Principal(tenant="t", user="disabled")
                        )

        asyncio.run(run())

    def test_request_cannot_impersonate_owner_or_reveal_through_list(
        self,
    ) -> None:
        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                service = MailService(
                    MailStore(
                        Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
                    ),
                    MailTransport(),
                    "k" * 48,
                    "http://scribe",
                    {},
                )
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=create_app(service)),
                    base_url="http://utils",
                ) as api:
                    body = {"operation": "accounts"}
                    self.assertEqual(
                        (await api.post("/operation", json=body)).status_code,
                        403,
                    )
                    headers = {
                        "x-utils-key": "k" * 48,
                        "x-utils-tenant": "t",
                        "x-utils-user": "owner",
                    }
                    created = await api.post(
                        "/operation",
                        headers=headers,
                        json={
                            "operation": "create",
                            "config": {
                                "name": "Work",
                                "address": "me@example.org",
                                "imap_host": "imap.example.org",
                                "smtp_host": "smtp.example.org",
                            },
                            "credentials": {
                                "username": "private-user",
                                "password": "private-value",
                            },
                        },
                    )
                    self.assertEqual(created.status_code, 200)
                    account = created.json()["id"]
                    listing = await api.post(
                        "/operation", headers=headers, json=body
                    )
                    self.assertNotIn("private-user", listing.text)
                    self.assertNotIn("private-value", listing.text)
                    headers["x-utils-user"] = "pipeline-viewer"
                    self.assertEqual(
                        (
                            await api.post(
                                "/operation",
                                headers=headers,
                                json={
                                    "operation": "reveal",
                                    "account": account,
                                },
                            )
                        ).status_code,
                        403,
                    )
                    self.assertEqual(
                        (
                            await api.post(
                                "/operation",
                                headers=headers,
                                json={"operation": "accounts", "user": "owner"},
                            )
                        ).status_code,
                        422,
                    )
                    headers["x-utils-user"] = "owner"
                    result = await api.post(
                        "/operation",
                        headers=headers,
                        json={"operation": "reveal", "account": account},
                    )
                    self.assertEqual(result.json()["username"], "private-user")
                    self.assertNotIn("password", result.json())
                    self.assertNotIn("refresh_token", result.json())
                    self.assertNotIn("private-value", result.text)
                    self.assertIn("no-store", result.headers["cache-control"])
                    delegated = await api.post(
                        "/operation",
                        headers={**headers, "x-utils-delegated": "true"},
                        json={"operation": "accounts"},
                    )
                    self.assertEqual(set(delegated.json()[0]), {"id", "rights"})
                    self.assertNotIn("private-user", delegated.text)
                    self.assertNotIn("example.org", delegated.text)

        asyncio.run(run())


class PipelineComposition(unittest.IsolatedAsyncioTestCase):
    async def test_deployed_flow_uses_selected_sender_without_indexing_or_profile(
        self,
    ) -> None:
        from unittest.mock import Mock

        from galadril_plugins.utils.service import PipelineCompose, PipelineMail

        with tempfile.TemporaryDirectory() as directory:
            store = MailStore(
                Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
            )
            owner = Principal(tenant="tenant", user="owner")

            def account(address: str, receiving: bool) -> str:
                return str(
                    store.create(
                        owner,
                        ConnectionInput(
                            name=address,
                            address=address,
                            imap_host="imap.example.org" if receiving else "",
                            smtp_host="smtp.example.org",
                            ingest=False,
                        ),
                        Credentials(
                            username="owner", password=SecretStr("private")
                        ),
                    )["id"]
                )

            incoming = account("inbox@example.org", True)
            outgoing = account("reply@example.org", False)
            message = parse_message(
                b"From: hinome@example.org\r\nTo: inbox@example.org\r\nSubject: Follow up\r\nMessage-ID: <test@example.org>\r\n\r\nHello"
            )
            identifier = store.record_message(
                owner, incoming, "INBOX", 1, 1, message
            )

            def respond(request: httpx.Request) -> httpx.Response:
                body = json.loads(request.content)
                data = {"active": True}
                if body.get("account_id"):
                    data["pipelines"] = [
                        {
                            "pipeline_id": "mail",
                            "revision_id": "a" * 32,
                            "policy": {
                                "sender_account_id": outgoing,
                                "mode": "automatic",
                            },
                        }
                    ]
                return httpx.Response(200, json=data)

            transport = Mock(spec=MailTransport)
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(respond)
            ) as client:
                service = MailService(
                    store, transport, "k" * 40, "http://scribe", {}
                )
                service.gateway, service._http = "http://gateway", client
                source = {
                    "tenant": "tenant",
                    "pipeline_id": "mail",
                    "revision_id": "a" * 32,
                    "account_id": incoming,
                    "email_id": identifier,
                }
                draft = await service.pipeline_compose(
                    PipelineCompose(
                        **source,
                        composition={
                            "generation": "template",
                            "template": "Thank you for your message.",
                        },
                    )
                )
                request = PipelineMail(**source, draft_id=draft["id"])
                self.assertEqual(
                    await service.pipeline_reply(request), {"status": "sent"}
                )
                self.assertEqual(
                    await service.pipeline_reply(request),
                    {"status": "already_processed"},
                )
                transport.send.assert_called_once()
                self.assertEqual(
                    transport.send.call_args.args[0].address,
                    "reply@example.org",
                )
                self.assertIn(
                    b"From: reply@example.org", transport.send.call_args.args[3]
                )
                self.assertIsNone(store.profile(owner, incoming))

    async def test_template_is_prepared_idempotently_then_consumed_by_reply(
        self,
    ) -> None:
        from galadril_plugins.utils.models import PipelineBinding
        from galadril_plugins.utils.service import PipelineCompose, PipelineMail

        with tempfile.TemporaryDirectory() as directory:
            store = MailStore(
                Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
            )
            owner = Principal(tenant="tenant", user="owner")
            account = store.create(
                owner,
                ConnectionInput(
                    name="Mail",
                    address="me@example.org",
                    imap_host="imap.example.org",
                    smtp_host="smtp.example.org",
                ),
                Credentials(username="owner", password=SecretStr("private")),
            )
            identifier = str(account["id"])
            store.save_profile(
                owner,
                identifier,
                ResponseProfile(
                    model="local",
                    pipeline=PipelineBinding(
                        pipeline_id="mail", revision_id="a" * 32
                    ),
                ),
            )
            message = parse_message(
                b"From: alice@example.org\r\nTo: me@example.org\r\nSubject: Invoice 42\r\nMessage-ID: <invoice@example.org>\r\n\r\nHello"
            )
            message_id = store.record_message(
                owner, identifier, "INBOX", 1, 1, message
            )
            store.mark_ingested(owner, identifier, message_id)
            requests: list[str] = []

            def respond(request: httpx.Request) -> httpx.Response:
                requests.append(request.url.path)
                if request.url.path == "/internal/utils/authorize":
                    return httpx.Response(200, json={"active": True})
                raise AssertionError(
                    "A template must not invoke Scribe or SMTP"
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(respond)
            ) as client:
                service = MailService(
                    store, MailTransport(()), "k" * 40, "http://scribe", {}
                )
                service.gateway = "http://gateway"
                service._http = client
                request = PipelineCompose(
                    tenant="tenant",
                    pipeline_id="mail",
                    revision_id="a" * 32,
                    account_id=identifier,
                    email_id=message_id,
                    composition={
                        "generation": "template",
                        "template": "Hello {{ sender }}, concerning {{ subject }}.",
                    },
                )
                first = await service.pipeline_compose(request)
                second = await service.pipeline_compose(request)
                self.assertEqual(first["id"], second["id"])
                self.assertIn(
                    "alice@example.org",
                    json_at(first["content"], "body", expected=str),
                )
                self.assertIn(
                    "Invoice 42",
                    json_at(first["content"], "body", expected=str),
                )
                result = await service.pipeline_reply(
                    PipelineMail(
                        tenant="tenant",
                        pipeline_id="mail",
                        revision_id="a" * 32,
                        account_id=identifier,
                        email_id=message_id,
                        draft_id=first["id"],
                    )
                )
                self.assertEqual(result["status"], "draft")
                self.assertTrue(requests)


if __name__ == "__main__":
    unittest.main()
