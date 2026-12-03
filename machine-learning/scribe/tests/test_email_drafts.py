"""Email drafting reuses Scribe aliases and Skills without mail-send authority."""

import asyncio
import json
import unittest
from collections.abc import Awaitable, Callable
from unittest.mock import AsyncMock, patch

import httpx
from galadril_scribe.activity import EmailDraftActivity, activity_adapter
from galadril_scribe.contracts import ModelConfig, Settings
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.email import DraftRequest, generate_draft
from galadril_scribe.media import StorageMedia
from galadril_scribe.runtime import Runtime
from pydantic import JsonValue, TypeAdapter
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage
from pydantic_ai_harness.ask_user import Answerer

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


def _mail_context(
    client: httpx.AsyncClient,
    *,
    tools_url: str = "http://gateway/tools",
    capability: str = "private",
    activity: Callable[[str], Awaitable[None]] | None = None,
    answerer: Answerer | None = None,
) -> RunContext[Dependencies]:
    return RunContext(
        deps=Dependencies(
            client=client,
            tools_url=tools_url,
            capability=capability,
            sandbox=None,
            media=StorageMedia(client),
            activity=activity,
            answerer=answerer,
            workspace_mcp_resource="https://mcp.example/workspace/mcp",
        ),
        model=TestModel(),
        usage=RunUsage(),
    )


def _draft_activity(payload: str) -> EmailDraftActivity:
    proposal = activity_adapter.validate_json(payload)
    assert isinstance(proposal, EmailDraftActivity)
    return proposal


class EmailDrafting(unittest.TestCase):
    def test_native_mail_read_follows_the_original_body_cursor(self) -> None:
        from galadril_scribe.email import read_email
        from pydantic_ai import ModelRetry

        async def run() -> None:
            calls = 0

            def gateway(request: httpx.Request) -> httpx.Response:
                nonlocal calls
                calls += 1
                action = _JSON_OBJECT.validate_json(request.content)["request"]
                assert isinstance(action, dict)
                self.assertEqual(action["offset"], 16384)
                return httpx.Response(
                    200,
                    json={"body": "End of original message.", "next_offset": 0},
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(gateway)
            ) as client:
                ctx = _mail_context(client, capability="delegated")
                result = _JSON_OBJECT.validate_json(
                    await read_email(ctx, "a" * 32, "b" * 32, offset=16384)
                )
                message = result["message"]
                assert isinstance(message, dict)
                self.assertEqual(message["body"], "End of original message.")
                self.assertEqual(message["next_offset"], 0)
                with self.assertRaises(ModelRetry):
                    await read_email(ctx, "a" * 32, "b" * 32, offset=-1)
            self.assertEqual(calls, 1)

        asyncio.run(run())

    def test_native_mail_search_reads_original_and_keeps_reply_parent(
        self,
    ) -> None:
        from galadril_scribe.email import read_email, search_emails

        async def run() -> None:
            operations: list[str] = []
            account, message = "a" * 32, "b" * 32

            def gateway(request: httpx.Request) -> httpx.Response:
                self.assertEqual(
                    request.headers["authorization"], "Bearer delegated"
                )
                payload = _JSON_OBJECT.validate_json(request.content)
                self.assertEqual(payload["operation"], "email")
                action = payload["request"]
                assert isinstance(action, dict)
                operation = action["operation"]
                assert isinstance(operation, str)
                operations.append(operation)
                if operation == "accounts":
                    return httpx.Response(
                        200,
                        json=[
                            {
                                "id": account,
                                "rights": ["read"],
                                "config": {"address": "owner@example.org"},
                            }
                        ],
                    )
                if operation == "messages":
                    self.assertEqual(
                        action,
                        {
                            "operation": "messages",
                            "account": account,
                            "query": "Alex",
                            "before": 0,
                        },
                    )
                    return httpx.Response(
                        200,
                        json={
                            "items": [
                                {
                                    "id": message,
                                    "message": {
                                        "sender": "alex@example.org",
                                        "subject": "Meeting",
                                    },
                                }
                            ],
                            "next_before": 0,
                        },
                    )
                self.assertEqual(
                    action,
                    {
                        "operation": "message",
                        "account": account,
                        "message": message,
                        "offset": 0,
                    },
                )
                return httpx.Response(
                    200,
                    json={
                        "sender": "alex@example.org",
                        "text": "Complete original message",
                        "subject": "Meeting",
                    },
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(gateway)
            ) as client:
                ctx = _mail_context(
                    client=client,
                    capability="delegated",
                    tools_url="http://gateway/internal/chat/tools",
                )
                result = _JSON_OBJECT.validate_json(
                    await search_emails(ctx, "Alex")
                )
                self.assertEqual(result["account"], account)
                result = _JSON_OBJECT.validate_json(
                    await read_email(ctx, account, message)
                )
                original_message = result["message"]
                assert isinstance(original_message, dict)
                self.assertEqual(
                    original_message["text"], "Complete original message"
                )
                self.assertEqual(
                    result["reply_source"],
                    {"account": account, "message": message},
                )
            self.assertEqual(operations, ["accounts", "messages", "message"])

        asyncio.run(run())

    def test_native_mail_search_runs_only_after_explicit_account_selection(
        self,
    ) -> None:
        from galadril_scribe.email import search_emails

        async def run() -> None:
            eligible = ("a" * 32, "b" * 32)
            calls: list[JsonValue] = []

            def gateway(request: httpx.Request) -> httpx.Response:
                action = _JSON_OBJECT.validate_json(request.content)["request"]
                calls.append(action)
                self.assertEqual(
                    request.headers["authorization"], "Bearer delegated"
                )
                if action == {"operation": "accounts"}:
                    return httpx.Response(
                        200,
                        json=[
                            {"id": eligible[0], "rights": ["read"]},
                            {"id": "c" * 32, "rights": ["write"]},
                            {
                                "id": eligible[1],
                                "rights": ["read"],
                                "config": {"address": "owner@example.org"},
                            },
                        ],
                    )
                return httpx.Response(
                    200, json={"items": [], "next_before": 41}
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(gateway)
            ) as client:
                ctx = _mail_context(client, capability="delegated")
                result = _JSON_OBJECT.validate_json(
                    await search_emails(ctx, "Alex")
                )
                self.assertEqual(
                    result,
                    {
                        "status": "select_account",
                        "accounts": [
                            {"id": eligible[0], "address": ""},
                            {"id": eligible[1], "address": "owner@example.org"},
                        ],
                    },
                )
                self.assertEqual(calls, [{"operation": "accounts"}])
                page = _JSON_OBJECT.validate_json(
                    await search_emails(
                        ctx, "Alex", account=eligible[1], before=42
                    )
                )

            self.assertEqual(
                page,
                {
                    "status": "ok",
                    "account": eligible[1],
                    "page": {"items": [], "next_before": 41},
                },
            )
            self.assertEqual(
                calls[1:],
                [
                    {
                        "operation": "messages",
                        "account": eligible[1],
                        "query": "Alex",
                        "before": 42,
                    }
                ],
            )

        asyncio.run(run())

    def test_native_mail_search_stops_when_the_account_catalogue_is_unusable(
        self,
    ) -> None:
        from galadril_scribe.email import search_emails

        async def run() -> None:
            catalogues: tuple[tuple[JsonValue, str], ...] = (
                ({"items": []}, "unavailable"),
                ([{"id": None, "rights": ["read"]}], "unavailable"),
                ([None, {"rights": ["write"]}], "no_readable_accounts"),
            )
            for catalogue, expected_status in catalogues:
                with self.subTest(expected_status=expected_status):
                    calls = 0

                    def gateway(
                        request: httpx.Request, catalogue: JsonValue = catalogue
                    ) -> httpx.Response:
                        nonlocal calls
                        calls += 1
                        body = _JSON_OBJECT.validate_json(request.content)
                        self.assertEqual(
                            body["request"], {"operation": "accounts"}
                        )
                        return httpx.Response(200, json=catalogue)

                    async with httpx.AsyncClient(
                        transport=httpx.MockTransport(gateway)
                    ) as client:
                        result = _JSON_OBJECT.validate_json(
                            await search_emails(
                                _mail_context(client, capability="delegated"),
                                "Alex",
                            )
                        )

                    self.assertEqual(result["status"], expected_status)
                    self.assertEqual(calls, 1)

        asyncio.run(run())

    def test_native_mail_search_rejects_bad_inputs_before_contacting_gateway(
        self,
    ) -> None:
        from galadril_scribe.email import search_emails
        from pydantic_ai import ModelRetry

        async def run() -> None:
            invalid_inputs = (
                ("x" * 513, None, 0),
                ("subject\n", None, 0),
                ("subject", "unknown", 0),
                ("subject", None, -1),
            )
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: self.fail("Invalid search reached Gateway")
                )
            ) as client:
                ctx = _mail_context(client)
                for query, account, before in invalid_inputs:
                    with self.assertRaises(ModelRetry):
                        await search_emails(ctx, query, account, before)

        asyncio.run(run())

    def test_native_mail_tools_report_denial_without_claiming_a_quota(
        self,
    ) -> None:
        from galadril_scribe.email import read_email

        async def run() -> None:
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(403)
                )
            ) as client:
                ctx = _mail_context(
                    client=client,
                    capability="delegated",
                    tools_url="http://gateway/internal/chat/tools",
                )
                result = _JSON_OBJECT.validate_json(
                    await read_email(ctx, "a" * 32, "b" * 32)
                )
                self.assertEqual(result["status"], "denied")
                self.assertEqual(result["operation"], "message")
                self.assertNotIn("quota", json.dumps(result))

        asyncio.run(run())

    def test_model_decision_can_return_no_reply_without_a_body(self) -> None:
        async def run() -> None:
            async with httpx.AsyncClient() as client:
                runtime = Runtime(
                    Settings(
                        gateway_tools_url="http://gateway/internal/chat/tools",
                        models={
                            "local": ModelConfig(
                                model="local", base_url="http://local/v1"
                            )
                        },
                        default_model="local",
                    ),
                    client,
                    model=TestModel(
                        custom_output_args={
                            "should_reply": False,
                            "body": "",
                            "summary": "Information only",
                            "category": "information",
                        }
                    ),
                )
                result = await generate_draft(
                    runtime,
                    DraftRequest(
                        model="local",
                        prompt="Do not answer informational mail.",
                        message="For your information.",
                        allow_no_reply=True,
                    ),
                )
                self.assertFalse(result.should_reply)
                self.assertEqual(result.body, "")
                self.assertEqual(runtime.active, 0)

        asyncio.run(run())

    def test_attachment_parse_route_requires_private_key_and_never_embeds(
        self,
    ) -> None:
        import base64
        import hashlib
        import os
        import tempfile
        from pathlib import Path

        from fastapi import FastAPI
        from galadril_scribe.email import install_email_routes
        from galadril_scribe.retrieval_contracts import ParsedDocument, TextUnit

        async def run() -> None:
            parse = AsyncMock(
                return_value=ParsedDocument(
                    units=(
                        TextUnit(ordinal=0, text="Evidence", start=0, end=8),
                    )
                ),
            )
            embed = AsyncMock()
            app = FastAPI()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://scribe",
            ) as client:
                runtime = Runtime(
                    Settings(gateway_tools_url="http://gateway/tools"), client
                )
                with tempfile.TemporaryDirectory() as directory:
                    key = Path(directory) / "key"
                    key.write_text("k" * 48)
                    with patch.dict(
                        os.environ, {"UTILS_SERVICE_KEY_FILE": str(key)}
                    ):
                        install_email_routes(app, runtime)
                with (
                    patch.object(type(runtime.documents), "parse", new=parse),
                    patch.object(type(runtime.documents), "embed", new=embed),
                ):
                    payload = {
                        "mime": "application/pdf",
                        "content": base64.b64encode(b"%PDF-test").decode(),
                        "checksum": hashlib.sha256(b"%PDF-test").hexdigest(),
                    }
                    denied_headers: tuple[list[tuple[bytes, bytes]], ...] = (
                        [],
                        [(b"x-utils-key", b"q" * 48)],
                        [
                            (b"x-utils-key", b"k" * 48),
                            (b"x-utils-key", b"k" * 48),
                        ],
                        [(b"x-utils-key", "clé invalide".encode("latin-1"))],
                    )
                    for headers in denied_headers:
                        with self.subTest(header_count=len(headers)):
                            denied = await client.post(
                                "/utils/parse", json=payload, headers=headers
                            )
                            self.assertEqual(denied.status_code, 403)
                    parse.assert_not_awaited()
                    allowed = await client.post(
                        "/utils/parse",
                        json=payload,
                        headers={"x-utils-key": "k" * 48},
                    )
                    self.assertEqual(allowed.status_code, 200)
                    parsed = ParsedDocument.model_validate_json(allowed.content)
                    self.assertEqual(parsed.units[0].text, "Evidence")
                    parse.assert_awaited_once()
                    embed.assert_not_awaited()

        asyncio.run(run())

    def test_reply_proposal_retains_authorized_source_without_selecting_sender(
        self,
    ) -> None:
        from galadril_plugins.utils.models import ReplySource
        from galadril_scribe.email import propose_email

        async def run() -> None:
            emitted: list[str] = []
            source = {"account": "a" * 32, "message": "b" * 32}

            async def emit(value: str) -> None:
                emitted.append(value)

            def gateway(request: httpx.Request) -> httpx.Response:
                self.assertEqual(
                    _JSON_OBJECT.validate_json(request.content)["request"],
                    {"operation": "message", **source},
                )
                return httpx.Response(
                    200,
                    json={
                        "sender": "sender@example.org",
                        "subject": "Question",
                    },
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(gateway)
            ) as client:
                ctx = _mail_context(client, activity=emit)
                await propose_email(
                    ctx,
                    to=[],
                    subject="Re: Question",
                    body="Reply",
                    reply_source=ReplySource.model_validate(source),
                )
            self.assertEqual(len(emitted), 1)
            proposal = _draft_activity(emitted[0])
            assert proposal.reply_source is not None
            self.assertEqual(proposal.reply_source.model_dump(), source)
            self.assertEqual(proposal.to, ("sender@example.org",))

        asyncio.run(run())

    def test_refused_reply_source_cannot_emit_a_draft(self) -> None:
        from galadril_plugins.utils.models import ReplySource
        from galadril_scribe.email import propose_email

        async def run() -> None:
            activity = AsyncMock()
            source = ReplySource(account="a" * 32, message="b" * 32)
            calls = 0

            def gateway(request: httpx.Request) -> httpx.Response:
                nonlocal calls
                calls += 1
                self.assertEqual(
                    request.headers["authorization"], "Bearer delegated"
                )
                return httpx.Response(403)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(gateway)
            ) as client:
                ctx = _mail_context(
                    client, activity=activity, capability="delegated"
                )
                with self.assertRaisesRegex(
                    ValueError, "Authorized reply source unavailable"
                ):
                    await propose_email(
                        ctx,
                        to=["recipient@example.org"],
                        subject="Re: Question",
                        body="Reply",
                        reply_source=source,
                    )

            self.assertEqual(calls, 1)
            activity.assert_not_awaited()

        asyncio.run(run())

    def test_cancelled_reply_source_lookup_cannot_emit_a_draft(self) -> None:
        from galadril_plugins.utils.models import ReplySource
        from galadril_scribe.email import propose_email

        async def run() -> None:
            activity = AsyncMock()
            source = ReplySource(account="a" * 32, message="b" * 32)
            requested = asyncio.Event()
            released = asyncio.Event()

            async def gateway(request: httpx.Request) -> httpx.Response:
                requested.set()
                try:
                    await asyncio.Future[None]()
                finally:
                    released.set()
                return httpx.Response(
                    200, json={"sender": "sender@example.org"}
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(gateway)
            ) as client:
                ctx = _mail_context(client, activity=activity)
                async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
                    proposal = tasks.create_task(
                        propose_email(
                            ctx,
                            to=[],
                            subject="Re: Question",
                            body="Reply",
                            reply_source=source,
                        )
                    )
                    await requested.wait()
                    proposal.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await proposal

            self.assertTrue(released.is_set())
            activity.assert_not_awaited()

        asyncio.run(run())

    def test_a_more_precise_contact_answer_is_searched_before_drafting(
        self,
    ) -> None:
        from galadril_plugins.utils.contacts import Contact, ContactPage
        from galadril_scribe.contacts import resolve_recipient
        from pydantic_ai_harness.ask_user import AskUserAnswer, AskUserResponse

        async def run() -> None:
            answerer = AsyncMock(
                return_value=AskUserResponse(
                    answers=(
                        AskUserAnswer(
                            header="Email recipient",
                            custom_answer="Jean-Daniel Durand",
                        ),
                    )
                )
            )
            contact = Contact(
                name="Jean-Daniel Durand", email="jean@example.org"
            )
            lookup = AsyncMock(
                side_effect=[
                    ContactPage(items=(contact,), more=True),
                    ContactPage(items=(contact,)),
                ]
            )
            async with httpx.AsyncClient() as client:
                context = _mail_context(client, answerer=answerer)
                with patch("galadril_scribe.contacts.contact_page", new=lookup):
                    self.assertEqual(
                        await resolve_recipient(context, "Jean"),
                        "jean@example.org",
                    )
            self.assertEqual(
                [call.args[1] for call in lookup.await_args_list],
                ["Jean", "Jean-Daniel Durand"],
            )

        asyncio.run(run())

    def test_cancelled_or_incomplete_contact_selection_never_creates_a_draft(
        self,
    ) -> None:
        from galadril_plugins.utils.contacts import Contact, ContactPage
        from galadril_scribe.email import propose_email
        from pydantic_ai import ModelRetry
        from pydantic_ai_harness.ask_user import AskUserResponse

        async def run() -> None:
            activity = AsyncMock()
            answerer = AsyncMock(return_value=AskUserResponse(cancelled=True))
            page = ContactPage(
                items=(Contact(name="Jean", email="jean@example.org"),),
                incomplete=True,
            )
            async with httpx.AsyncClient() as client:
                context = _mail_context(
                    client, activity=activity, answerer=answerer
                )
                with patch(
                    "galadril_scribe.contacts.contact_page",
                    new=AsyncMock(return_value=page),
                ):
                    with self.assertRaises(ModelRetry):
                        await propose_email(
                            context, to=["Jean"], subject="Hello", body="Hello"
                        )
            answerer.assert_awaited_once()
            activity.assert_not_awaited()

        asyncio.run(run())

    def test_contact_name_is_resolved_before_emitting_a_reviewable_draft(
        self,
    ) -> None:
        from galadril_scribe.email import propose_email

        async def run() -> None:
            emitted: list[str] = []

            async def emit(value: str) -> None:
                emitted.append(value)

            def gateway(request: httpx.Request) -> httpx.Response:
                self.assertEqual(
                    _JSON_OBJECT.validate_json(request.content),
                    {
                        "operation": "email",
                        "request": {
                            "operation": "contacts",
                            "query": "Jean-Daniel",
                        },
                    },
                )
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "name": "Jean-Daniel Durand",
                                "email": "jean-daniel@example.org",
                                "source": "zimbra",
                            }
                        ],
                        "more": False,
                        "incomplete": False,
                    },
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(gateway)
            ) as client:
                ctx = _mail_context(client, activity=emit)
                await propose_email(
                    ctx,
                    to=["Jean-Daniel"],
                    subject="Bonjour",
                    body="Pour validation",
                )
            self.assertEqual(
                _draft_activity(emitted[0]).to,
                ("jean-daniel@example.org",),
            )

        asyncio.run(run())

    def test_ambiguous_contacts_require_a_generation_scoped_user_choice(
        self,
    ) -> None:
        from galadril_scribe.email import propose_email
        from pydantic_ai_harness.ask_user import (
            AskUserAnswer,
            AskUserRequest,
            AskUserResponse,
        )

        async def run() -> None:
            emitted: list[str] = []
            asked: list[AskUserRequest] = []

            async def emit(value: str) -> None:
                emitted.append(value)

            async def answer(request: AskUserRequest) -> AskUserResponse:
                self.assertEqual(emitted, [])
                asked.append(request)
                question = request.questions[0]
                return AskUserResponse(
                    answers=(
                        AskUserAnswer(
                            header=question.header,
                            selected=(question.options[1].label,),
                        ),
                    )
                )

            def gateway(request: httpx.Request) -> httpx.Response:
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "name": "Jean-Daniel Durand",
                                "email": "durand@example.org",
                                "source": "zimbra",
                            },
                            {
                                "name": "Jean-Daniel Martin",
                                "email": "martin@example.org",
                                "source": "zimbra",
                            },
                        ],
                        "more": False,
                        "incomplete": False,
                    },
                )

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(gateway)
            ) as client:
                ctx = _mail_context(client, activity=emit, answerer=answer)
                await propose_email(
                    ctx,
                    to=["Jean-Daniel"],
                    subject="Bonjour",
                    body="Pour validation",
                )
            self.assertEqual(len(asked), 1)
            self.assertEqual(
                _draft_activity(emitted[0]).to,
                ("martin@example.org",),
            )

        asyncio.run(run())

    def test_plugin_draft_tool_emits_a_card_without_accessing_an_account(
        self,
    ) -> None:
        from galadril_plugins.utils.tools import tools

        async def run() -> None:
            emitted: list[str] = []

            async def emit(value: str) -> None:
                emitted.append(value)

            async with httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: self.fail(
                        "Draft attempted a Gateway request"
                    )
                )
            ) as client:
                ctx = _mail_context(client, activity=emit)
                toolset = tools()
                tool = (await toolset.get_tools(ctx))["email"]
                await toolset.call_tool(
                    "email",
                    {
                        "action": "save_draft",
                        "account": "opaque-account",
                        "recipient": "recipient@example.org",
                        "subject": "Hello",
                        "body": "For review",
                    },
                    ctx,
                    tool,
                )
            self.assertEqual(len(emitted), 1)
            activity = _draft_activity(emitted[0])
            self.assertEqual(activity.type, "email_draft")
            self.assertNotIn("opaque-account", emitted[0])

        asyncio.run(run())

    def test_chat_proposal_has_no_sender_or_account_authority(self) -> None:
        from galadril_scribe.email import propose_email

        async def run() -> None:
            emitted: list[str] = []

            async def emit(value: str) -> None:
                emitted.append(value)

            async with httpx.AsyncClient() as client:
                ctx = _mail_context(client, activity=emit)
                result = await propose_email(
                    ctx,
                    to=["recipient@example.org"],
                    subject="Hello",
                    body="A draft",
                    cc=[],
                    bcc=["private@example.org"],
                )
                self.assertEqual(len(emitted), 1)
                activity = _draft_activity(emitted[0])
                self.assertEqual(activity.type, "email_draft")
                self.assertNotIn("account", emitted[0])
                self.assertNotIn("sender", emitted[0])
                self.assertNotIn("private@example.org", result)
                with self.assertRaises(ValueError):
                    await propose_email(
                        ctx,
                        to=["recipient@example.org"],
                        subject="Hello",
                        body="🦊" * 16384,
                    )
            self.assertEqual(len(emitted), 1)

        asyncio.run(run())

    def test_removed_primary_automatically_selects_an_available_equivalent(
        self,
    ) -> None:
        async def run() -> None:
            async with httpx.AsyncClient() as client:
                runtime = Runtime(
                    Settings(
                        gateway_tools_url="http://gateway/internal/chat/tools",
                        models={
                            "local": ModelConfig(
                                model="local", base_url="http://local/v1"
                            ),
                            "api": ModelConfig(
                                model="api", base_url="http://remote/v1"
                            ),
                        },
                        default_model="local",
                    ),
                    client,
                    model=TestModel(
                        custom_output_args={
                            "body": "A safe reply",
                            "summary": "Question about delivery",
                            "category": "support",
                        }
                    ),
                )
                runtime.models.pop("local")
                result = await generate_draft(
                    runtime,
                    DraftRequest(
                        model="local",
                        prompt="Reply politely",
                        skill_ids=(),
                        message="When will this ship?",
                    ),
                )
                self.assertEqual(result.model, "api")
                self.assertEqual(result.body, "A safe reply")
                self.assertEqual(runtime.active, 0)
                runtime.models["local"] = runtime.models["api"]
                runtime.settings.models.pop("local")
                runtime.settings.default_model = "api"
                result = await generate_draft(
                    runtime,
                    DraftRequest(
                        model="local",
                        prompt="Reply",
                        message="Hello",
                    ),
                )
                self.assertEqual(result.model, "api")
                runtime.models.clear()
                with self.assertRaises(ValueError):
                    await generate_draft(
                        runtime,
                        DraftRequest(
                            model="missing",
                            fallbacks=(),
                            prompt="Reply",
                            skill_ids=(),
                            message="Hello",
                        ),
                    )

        asyncio.run(run())

    def test_draft_retries_transient_model_failure_but_respects_access_denial(
        self,
    ) -> None:
        from pydantic_ai.exceptions import ModelHTTPError
        from pydantic_ai.messages import ModelMessage, ModelResponse
        from pydantic_ai.models.function import AgentInfo, FunctionModel

        async def run() -> None:
            request = DraftRequest(
                model="primary", prompt="Reply", message="Question"
            )
            model_settings = Settings(
                gateway_tools_url="http://gateway/tools",
                models={
                    "primary": ModelConfig(
                        model="primary", base_url="http://primary/v1"
                    ),
                    "backup": ModelConfig(
                        model="backup", base_url="http://backup/v1"
                    ),
                },
                default_model="primary",
            )
            async with httpx.AsyncClient() as client:
                runtime = Runtime(
                    model_settings,
                    client,
                    model=TestModel(
                        custom_output_args={
                            "body": "Reply from backup",
                            "summary": "Question",
                            "category": "mail",
                        }
                    ),
                )
                for status in (429, 403):
                    with self.subTest(provider_status=status):

                        async def rejected(
                            messages: list[ModelMessage],
                            info: AgentInfo,
                            status: int = status,
                        ) -> ModelResponse:
                            raise ModelHTTPError(
                                status_code=status, model_name="primary"
                            )

                        runtime.models["primary"] = FunctionModel(rejected)
                        if status == 429:
                            result = await generate_draft(runtime, request)
                            self.assertEqual(result.model, "backup")
                            self.assertEqual(result.body, "Reply from backup")
                        else:
                            with self.assertRaisesRegex(
                                ValueError, "Email model access rejected"
                            ):
                                await generate_draft(runtime, request)
                        self.assertEqual(runtime.active, 0)

        asyncio.run(run())

    def test_draft_never_loads_workflow_skills(self) -> None:
        async def run() -> None:
            async with httpx.AsyncClient() as client:
                runtime = Runtime(
                    Settings(
                        gateway_tools_url="http://gateway/internal/chat/tools",
                        models={
                            "local": ModelConfig(
                                model="local", base_url="http://local/v1"
                            )
                        },
                        default_model="local",
                    ),
                    client,
                    model=TestModel(
                        custom_output_args={
                            "body": "Confirmed.",
                            "summary": "Confirmation",
                            "category": "mail",
                        }
                    ),
                )
                with patch.object(
                    type(runtime.teams),
                    "skills",
                    side_effect=AssertionError(
                        "Email drafting loaded a workflow Skill"
                    ),
                ):
                    result = await generate_draft(
                        runtime,
                        DraftRequest(
                            model="local",
                            prompt="Reply",
                            skill_ids=("unknown.skill.x",),
                            message="Hello",
                        ),
                    )
                self.assertEqual(result.body, "Confirmed.")
                self.assertEqual(runtime.active, 0)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
