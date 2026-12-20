"""The production service binds identity to authenticated Gateway headers."""

import asyncio
import hashlib
import tempfile
import unittest
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from galadril_plugin_runtime.ingestion import IngestionSettings
from galadril_plugins.utils.connectors.login import VaultLogin
from galadril_plugins.utils.connectors.mime import parse_message
from galadril_plugins.utils.connectors.transport import MailTransport
from galadril_plugins.utils.models import (
    Attachment,
    ConnectionInput,
    Credentials,
    MailIngestionSource,
    MailMessage,
    Principal,
    ReplyComposition,
    ResponseProfile,
)
from galadril_plugins.utils.service import MailService, Operation, create_app
from galadril_plugins.utils.store import MailError, MailStore
from pydantic import JsonValue, SecretStr, TypeAdapter

from plugins.tests.json_assertions import json_at

_JSON = TypeAdapter(JsonValue)
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class FixtureMailService(MailService):
    """Provide an HTTP fixture through the service's client context."""

    fixture: httpx.AsyncClient | None = None

    @asynccontextmanager
    async def http(self) -> AsyncGenerator[httpx.AsyncClient, None]:
        if self.fixture is None:
            raise AssertionError("This test must provide an HTTP fixture")
        yield self.fixture


class ServiceSecurity(unittest.TestCase):
    def test_operation_requires_identity_and_enforces_its_stream_limit(
        self,
    ) -> None:
        """Reject unauthorized reads and over-budget bodies before dispatch."""
        requests: list[tuple[Principal, str, bool]] = []

        class OperationRecorder(MailService):
            async def operate(
                self,
                actor: Principal,
                value: Operation,
                *,
                delegated: bool = False,
            ) -> JsonValue:
                requests.append((actor, value.operation, delegated))
                return []

        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                service = OperationRecorder(
                    MailStore(
                        Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
                    ),
                    MailTransport(),
                    "k" * 48,
                    "http://scribe",
                    {},
                )
                max_bytes = 16 * 1024 * 1024
                prefix = b'{"operation":"accounts"}'
                padding = b" " * (64 * 1024)
                started = False

                async def body(size: int) -> AsyncGenerator[bytes, None]:
                    nonlocal started
                    started = True
                    yield prefix
                    remaining = size - len(prefix)
                    while remaining:
                        chunk_size = min(remaining, len(padding))
                        yield padding[:chunk_size]
                        remaining -= chunk_size

                headers = {
                    "x-extension-key": service.key,
                    "x-extension-tenant": "mail-tenant",
                    "x-extension-user": "reader",
                }
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=create_app(service)),
                    base_url="http://utils",
                ) as client:
                    for missing in (
                        "x-extension-key",
                        "x-extension-tenant",
                        "x-extension-user",
                    ):
                        with self.subTest(missing=missing):
                            response = await client.post(
                                "/operation",
                                headers={
                                    key: value
                                    for key, value in headers.items()
                                    if key != missing
                                },
                                content=body(len(prefix)),
                            )
                            self.assertEqual(response.status_code, 403)
                            self.assertFalse(started)
                            self.assertEqual(requests, [])

                    accepted = await client.post(
                        "/operation", headers=headers, content=body(max_bytes)
                    )
                    self.assertEqual(accepted.status_code, 200)
                    self.assertEqual(
                        requests,
                        [
                            (
                                Principal(tenant="mail-tenant", user="reader"),
                                "accounts",
                                False,
                            )
                        ],
                    )

                    requests.clear()
                    rejected = await client.post(
                        "/operation",
                        headers=headers,
                        content=body(max_bytes + 1),
                    )
                    self.assertEqual(rejected.status_code, 413)
                    self.assertEqual(requests, [])

        asyncio.run(run())

    def test_directory_lookup_requires_read_access_and_hides_sender_accounts(
        self,
    ) -> None:
        from galadril_plugins.utils.directory.contacts import (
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
                account_id = json_at(account, "id", expected=str)
                store.grant(owner, account_id, "viewer", ("view",))
                store.grant(owner, account_id, "reader", ("view", "read"))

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
                        account_id,
                    )
                page = await service.search_contacts(
                    Principal(tenant="t", user="reader"), "Jean", None
                )
                self.assertEqual(
                    [item.email for item in page.items], ["jean@example.org"]
                )
                self.assertEqual(provider.calls, ["owner@etu.univ-lorraine.fr"])

        asyncio.run(run())

    def test_ingestion_service_does_not_open_threads_or_draft_pages(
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
                account_id = json_at(account, "id", expected=str)
                message = parse_message(
                    b"From: sender@example.org\r\nTo: owner@example.org\r\nMessage-ID: <read@example.org>\r\n\r\nHello"
                )
                message_id = store.record_message(
                    owner,
                    account_id,
                    "INBOX",
                    1,
                    1,
                    message,
                )
                store.grant(owner, account_id, "reader", ("view", "read"))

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
                            "account": account_id,
                            "message": message_id,
                        },
                        {
                            "operation": "drafts_page",
                            "account": account_id,
                        },
                    ):
                        response = await client.post(
                            "/operation",
                            json=operation,
                            headers={
                                "x-extension-key": "k" * 40,
                                "x-extension-tenant": "t",
                                "x-extension-user": "reader",
                            },
                        )
                        self.assertEqual(response.status_code, 403)

        asyncio.run(run())

    def test_proposal_status_accepts_only_a_proposal_id(self) -> None:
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
                account_id = json_at(account, "id", expected=str)
                draft = store.save_draft(
                    owner,
                    account_id,
                    None,
                    None,
                    DraftInput(
                        to=("to@example.org",), subject="Hello", body="Body"
                    ),
                )
                draft_id = json_at(draft, "id", expected=str)
                draft_revision = json_at(draft, "revision", expected=int)
                store.approve(owner, account_id, draft_id, draft_revision)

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
                            owner,
                            account_id,
                            draft_id,
                            draft_revision,
                        )
                    profile.assert_called_once()
                self.assertEqual(
                    store.draft(owner, account_id, draft_id)["status"],
                    "approved",
                )

        asyncio.run(run())

    def test_discovery_is_authenticated_credential_free_and_not_delegated(
        self,
    ) -> None:
        from unittest.mock import AsyncMock, patch

        from galadril_plugins.utils.accounts.discovery import DNSResolver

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
                        "x-extension-key": "k" * 48,
                        "x-extension-tenant": "t",
                        "x-extension-user": "owner",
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
                            json_at(
                                _JSON.validate_json(response.content),
                                "imap_status",
                                expected=str,
                            ),
                            "absent",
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
                                    "x-extension-delegated": "true",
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
                identifier = json_at(
                    store.create(
                        owner,
                        ConnectionInput(
                            name="Mail",
                            address="me@example.org",
                            imap_host="imap.example.org",
                            smtp_host="smtp.example.org",
                        ),
                        Credentials(
                            username="login", password=SecretStr("secret")
                        ),
                    ),
                    "id",
                    expected=str,
                )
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
                service = FixtureMailService(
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
                    service.fixture = client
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

    def test_collection_does_not_reply_even_with_a_persisted_automatic_profile(
        self,
    ) -> None:
        class InboxTransport(MailTransport):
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
                consume(
                    "INBOX",
                    1,
                    1,
                    parse_message(
                        b"From: alice@example.org\r\nMessage-ID: <one@example.org>\r\n\r\nQuestion"
                    ),
                )
                return 1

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
                identifier = json_at(
                    store.create(
                        actor,
                        config,
                        Credentials(
                            username="login", password=SecretStr("secret")
                        ),
                    ),
                    "id",
                    expected=str,
                )
                store.save_profile(
                    actor,
                    identifier,
                    ResponseProfile(
                        model="local",
                        mode="automatic",
                        allowed_senders=("alice@example.org",),
                    ),
                )
                service = FixtureMailService(
                    store, InboxTransport(), "x" * 48, "http://scribe", {}
                )
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(
                        lambda request: httpx.Response(503)
                    )
                ) as client:
                    service.fixture = client
                    with patch.object(MailService, "generate") as generate:
                        self.assertEqual(
                            await service.sync(actor, identifier), 1
                        )
                        generate.assert_not_called()
                self.assertEqual(len(store.messages(actor, identifier)), 1)
                self.assertEqual(store.drafts(actor, identifier), [])

        asyncio.run(run())

    def test_ingestion_commits_attachments_before_the_full_structured_email(
        self,
    ) -> None:
        async def run(
            index_documents: bool, duplicate_message_id: bool
        ) -> None:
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
                identifier = json_at(
                    store.create(
                        actor,
                        config,
                        Credentials(
                            username="login", password=SecretStr("secret")
                        ),
                    ),
                    "id",
                    expected=str,
                )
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
                service = FixtureMailService(
                    store,
                    MailTransport(),
                    "x" * 48,
                    "http://scribe",
                    {"t": (settings, token)},
                )
                committed: list[str] = []
                contents: list[bytes] = []
                staging_nonces = iter(character * 32 for character in "abcd")
                finalized: dict[str, tuple[str, bytes]] = {}

                def gateway(request: httpx.Request) -> httpx.Response:
                    if request.method == "PUT":
                        contents.append(request.content)
                        return httpx.Response(200)
                    body = _JSON.validate_json(request.content)
                    if "requestStagingUpload" in json_at(
                        body, "query", expected=str
                    ):
                        nonce = next(staging_nonces)
                        return httpx.Response(
                            200,
                            json={
                                "data": {
                                    "requestStagingUpload": {
                                        "stageStatus": "reserved",
                                        "headers": [
                                            {
                                                "name": "if-none-match",
                                                "value": "*",
                                            },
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
                                        "stagingKey": "t/service/email/"
                                        + nonce,
                                        "uploadUrl": f"http://storage/staging/t/service/email/{nonce}",
                                    }
                                }
                            },
                        )
                    name = json_at(body, "variables", "name", expected=str)
                    staged = json_at(body, "variables", "staging", expected=str)
                    nonce = staged.rsplit("/", 1)[-1]
                    committed.append(name)
                    storage_key = f"t/raw/email/{nonce}/{name}"
                    finalized[name] = storage_key, contents[-1]
                    return httpx.Response(
                        200,
                        json={"data": {"completeUpload": storage_key}},
                    )

                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(gateway)
                ) as client:
                    service.fixture = client
                    wrong_tenant = FixtureMailService(
                        store,
                        MailTransport(),
                        "x" * 48,
                        "http://scribe",
                        {
                            "t": (
                                settings.model_copy(
                                    update={"tenant_id": "other"}
                                ),
                                token,
                            )
                        },
                    )
                    wrong_tenant.fixture = client
                    with self.assertRaisesRegex(
                        MailError, "configuration mismatch"
                    ):
                        await wrong_tenant.ingest(
                            actor, identifier, config, pipeline_active=True
                        )
                    self.assertEqual(contents, [])
                    self.assertEqual(committed, [])
                    await service.ingest(
                        actor, identifier, config, pipeline_active=True
                    )
                    copied = None
                    if duplicate_message_id:
                        copied = store.record_message(
                            actor,
                            identifier,
                            "Archive",
                            2,
                            1,
                            message.model_copy(
                                update={"body": "Archived copy"}
                            ),
                        )
                        await service.ingest(
                            actor, identifier, config, pipeline_active=True
                        )
                message_name = f"email-{identifier}-{key}.json"
                attachment_name = f"email-{identifier}-{key}-attachment-0"
                self.assertLess(
                    committed.index(attachment_name),
                    committed.index(message_name),
                )
                stored_key, stored_json = finalized[message_name]
                attachment_key, attachment_bytes = finalized[attachment_name]
                if copied is not None:
                    alternate_key, alternate_json = finalized[
                        f"email-{identifier}-{copied}.json"
                    ]
                    self.assertNotEqual(alternate_key, stored_key)
                    self.assertNotEqual(alternate_json, stored_json)
                else:
                    self.assertEqual(committed, [attachment_name, message_name])

                entries = json_at(
                    store.thread(actor, identifier, key), "messages"
                )
                assert isinstance(entries, list)
                self.assertEqual(len(entries), 1)
                self.assertEqual(json_at(entries[0], "received_id"), key)
                self.assertEqual(json_at(entries[0], "source_key"), stored_key)

                with store.database() as db:
                    cursor = db.execute(
                        "SELECT evidence FROM message_sources WHERE tenant=? AND account=? AND message=?",
                        (actor.tenant, identifier, key),
                    )
                    cursor.row_factory = None
                    (sealed,) = TypeAdapter(tuple[str]).validate_python(
                        cursor.fetchone(), strict=True
                    )
                retained = MailIngestionSource.model_validate_json(
                    store.decrypt(
                        actor.tenant,
                        identifier,
                        "message-source:" + key,
                        sealed,
                    )
                )
                self.assertEqual(
                    (
                        retained.tenant_id,
                        retained.account_id,
                        retained.occurrence_id,
                    ),
                    (actor.tenant, identifier, key),
                )
                self.assertEqual(retained.key, stored_key)
                self.assertEqual(
                    retained.sha256, hashlib.sha256(stored_json).hexdigest()
                )
                self.assertNotIn(
                    "sha256", _JSON_OBJECT.validate_python(entries[0])
                )

                envelope = _JSON.validate_json(stored_json)
                self.assertEqual(
                    json_at(envelope, "resource_links"),
                    {
                        "version": 1,
                        "primary_name": message_name,
                        "secondary": [
                            {
                                "key": attachment_key,
                                "name": attachment_name,
                                "sha256": hashlib.sha256(
                                    attachment_bytes
                                ).hexdigest(),
                                "media_type": "text/plain",
                            }
                        ],
                    },
                )
                self.assertEqual(
                    len(json_at(envelope, "content", expected=str)), 5000
                )
                self.assertEqual(
                    json_at(envelope, "metadata", "subject"), "Work"
                )
                self.assertEqual(
                    json_at(envelope, "metadata", "message_reference"),
                    "GDR-" + key.upper(),
                )
                self.assertEqual(
                    json_at(envelope, "metadata", "reference"),
                    store.message(actor, identifier, key).thread_reference,
                )
                self.assertEqual(
                    json_at(envelope, "metadata", "thread_number"), 1
                )
                self.assertEqual(
                    json_at(envelope, "metadata", "attachments"),
                    [
                        {
                            "name": "note.txt",
                            "content_type": "text/plain",
                            "source_name": attachment_name,
                            "source_key": attachment_key,
                            "source_sha256": hashlib.sha256(
                                attachment_bytes
                            ).hexdigest(),
                        }
                    ],
                )
                self.assertEqual(
                    store.messages(actor, identifier, pending=True), []
                )

        for index_documents, duplicate_message_id in (
            (False, False),
            (True, False),
            (True, True),
        ):
            with self.subTest(
                index_documents=index_documents,
                duplicate_message_id=duplicate_message_id,
            ):
                asyncio.run(run(index_documents, duplicate_message_id))

    def test_send_rechecks_the_owner_before_smtp_delivery(
        self,
    ) -> None:
        """A revoked account owner leaves an approved draft ready to reconcile."""
        from unittest.mock import patch

        from galadril_plugins.utils.models import DraftInput

        async def run() -> None:
            with tempfile.TemporaryDirectory() as directory:
                store = MailStore(
                    Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
                )
                owner = Principal(tenant="t", user="disabled")
                account = store.create(
                    owner,
                    ConnectionInput(
                        name="Mail",
                        address="owner@example.org",
                        imap_host="imap.example.org",
                        smtp_host="smtp.example.org",
                    ),
                    Credentials(
                        username="owner", password=SecretStr("private")
                    ),
                )
                account_id = json_at(account, "id", expected=str)
                draft = store.save_draft(
                    owner,
                    account_id,
                    None,
                    None,
                    DraftInput(
                        to=("reader@example.org",), subject="Reply", body="Text"
                    ),
                )
                draft_id = json_at(draft, "id", expected=str)
                revision = json_at(draft, "revision", expected=int)
                store.approve(owner, account_id, draft_id, revision)

                def verify_owner(request: httpx.Request) -> httpx.Response:
                    self.assertEqual(
                        request.url.path, "/internal/extensions/v1/authorize"
                    )
                    self.assertEqual(
                        Principal.model_validate_json(request.content), owner
                    )
                    return httpx.Response(403, json={"detail": "disabled"})

                service = FixtureMailService(
                    store, MailTransport(), "k" * 48, "http://scribe", {}
                )
                service.gateway = "http://gateway"
                async with httpx.AsyncClient(
                    transport=httpx.MockTransport(verify_owner)
                ) as client:
                    service.fixture = client
                    with patch.object(MailTransport, "send") as send:
                        with self.assertRaisesRegex(
                            MailError, "identity is no longer active"
                        ):
                            await service.send(
                                owner, account_id, draft_id, revision
                            )
                        send.assert_not_called()
                self.assertEqual(
                    store.draft(owner, account_id, draft_id)["status"],
                    "approved",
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
                        "x-extension-key": "k" * 48,
                        "x-extension-tenant": "t",
                        "x-extension-user": "owner",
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
                    account = json_at(
                        _JSON.validate_json(created.content), "id", expected=str
                    )
                    listing = await api.post(
                        "/operation", headers=headers, json=body
                    )
                    self.assertNotIn("private-user", listing.text)
                    self.assertNotIn("private-value", listing.text)
                    headers["x-extension-user"] = "pipeline-viewer"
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
                    headers["x-extension-user"] = "owner"
                    result = await api.post(
                        "/operation",
                        headers=headers,
                        json={"operation": "reveal", "account": account},
                    )
                    revealed = _JSON_OBJECT.validate_json(result.content)
                    self.assertEqual(revealed["username"], "private-user")
                    self.assertNotIn("password", revealed)
                    self.assertNotIn("refresh_token", revealed)
                    self.assertNotIn("private-value", result.text)
                    self.assertIn("no-store", result.headers["cache-control"])
                    delegated = await api.post(
                        "/operation",
                        headers={**headers, "x-extension-delegated": "true"},
                        json={"operation": "accounts"},
                    )
                    self.assertEqual(delegated.status_code, 403)
                    self.assertNotIn("private-user", delegated.text)
                    self.assertNotIn("example.org", delegated.text)

        asyncio.run(run())


class PipelineComposition(unittest.IsolatedAsyncioTestCase):
    async def test_deployed_flow_uses_selected_sender_without_indexing_or_profile(
        self,
    ) -> None:
        from galadril_plugins.utils.service import PipelineCompose, PipelineMail

        class DeliveryTransport(MailTransport):
            def __init__(self) -> None:
                super().__init__()
                self.deliveries: list[tuple[str, bytes]] = []

            def send(
                self,
                config: ConnectionInput,
                credentials: Credentials | VaultLogin,
                recipients: tuple[str, ...],
                raw: bytes,
            ) -> None:
                self.deliveries.append((config.address, raw))

        with tempfile.TemporaryDirectory() as directory:
            store = MailStore(
                Path(directory) / "mail.db", {"one": b"s" * 32}, "one"
            )
            owner = Principal(tenant="tenant", user="owner")

            def account(address: str, receiving: bool) -> str:
                return json_at(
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
                    ),
                    "id",
                    expected=str,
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
                body = _JSON_OBJECT.validate_json(request.content)
                data: dict[str, JsonValue] = {"active": True}
                if body.get("resource_id"):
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

            transport = DeliveryTransport()
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(respond)
            ) as client:
                service = FixtureMailService(
                    store, transport, "k" * 40, "http://scribe", {}
                )
                service.gateway = "http://gateway"
                service.fixture = client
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
                        composition=ReplyComposition(
                            generation="template",
                            template="Thank you for your message.",
                        ),
                    )
                )
                request = PipelineMail(
                    **source, draft_id=json_at(draft, "id", expected=str)
                )
                self.assertEqual(
                    await service.pipeline_reply(request), {"status": "sent"}
                )
                self.assertEqual(
                    await service.pipeline_reply(request),
                    {"status": "already_processed"},
                )
                ((sender, raw),) = transport.deliveries
                self.assertEqual(sender, "reply@example.org")
                self.assertIn(b"From: reply@example.org", raw)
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
            identifier = json_at(account, "id", expected=str)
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
                if request.url.path == "/internal/extensions/v1/authorize":
                    return httpx.Response(200, json={"active": True})
                raise AssertionError(
                    "A template must not invoke Scribe or SMTP"
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(respond)
            ) as client:
                service = FixtureMailService(
                    store, MailTransport(()), "k" * 40, "http://scribe", {}
                )
                service.gateway = "http://gateway"
                service.fixture = client
                request = PipelineCompose(
                    tenant="tenant",
                    pipeline_id="mail",
                    revision_id="a" * 32,
                    account_id=identifier,
                    email_id=message_id,
                    composition=ReplyComposition(
                        generation="template",
                        template="Hello {{ sender }}, concerning {{ subject }}.",
                    ),
                )
                first = await service.pipeline_compose(request)
                second = await service.pipeline_compose(request)
                self.assertEqual(
                    json_at(first, "id", expected=str), second["id"]
                )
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
                        draft_id=json_at(first, "id", expected=str),
                    )
                )
                self.assertEqual(result["status"], "draft")
                self.assertTrue(requests)


if __name__ == "__main__":
    unittest.main()
