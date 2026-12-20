"""Email pipeline extraction preserves source identity and real message time."""

import asyncio
import os
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol
from unittest.mock import patch
from uuid import uuid4

import httpx
from galadril_pipeline.config import PipelineStep, Source, StepParams, StepType
from galadril_pipeline.events import PipelineCommand
from galadril_pipeline.telemetry_contract import VisionResourceClass
from galadril_plugin_runtime import PluginRegistry
from galadril_plugin_sdk import PluginScope
from galadril_plugins.utils.pipelines.actions import (
    compose_email_reply,
    decide_email_reply,
    email_context,
    email_reply,
)
from galadril_plugins.utils.pipelines.participants import email_participants
from pydantic import JsonValue, TypeAdapter, ValidationError

from plugins.tests.json_assertions import json_at

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class _BoundSocket(Protocol):
    """Expose the socket address without assuming an address family."""

    def getsockname(self) -> object: ...


def bound_port(listeners: Sequence[_BoundSocket]) -> int:
    """Read the port of a single IPv4 fixture listener."""
    (listener,) = listeners
    match listener.getsockname():
        case (str(), int(port)):
            return port
        case _:
            raise AssertionError("Expected an IPv4 listener address")


class EmailReplyTransport(unittest.IsolatedAsyncioTestCase):
    async def test_ambient_proxy_cannot_receive_the_service_credential(
        self,
    ) -> None:
        destination_requests: list[bytes] = []
        proxy_requests: list[bytes] = []

        async def respond(
            reader: asyncio.StreamReader,
            writer: asyncio.StreamWriter,
            requests: list[bytes],
        ) -> None:
            try:
                requests.append(await reader.readuntil(b"\r\n\r\n"))
                body = b'{"status":"queued"}'
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
                    + body
                )
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        async def destination(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            await respond(reader, writer, destination_requests)

        async def proxy(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            await respond(reader, writer, proxy_requests)

        async with (
            await asyncio.start_server(destination, "127.0.0.1", 0) as target,
            await asyncio.start_server(proxy, "127.0.0.1", 0) as relay,
            asyncio.timeout(5),
        ):
            target_port = bound_port(target.sockets)
            proxy_port = bound_port(relay.sockets)
            with tempfile.TemporaryDirectory() as directory:
                key_file = Path(directory) / "service-key"
                key_file.write_text("k" * 48)
                with patch.dict(
                    os.environ,
                    {
                        "UTILS_SERVICE_URL": f"http://127.0.0.1:{target_port}",
                        "UTILS_SERVICE_KEY_FILE": str(key_file),
                        "HTTP_PROXY": f"http://127.0.0.1:{proxy_port}",
                        "HTTPS_PROXY": f"http://127.0.0.1:{proxy_port}",
                        "ALL_PROXY": f"http://127.0.0.1:{proxy_port}",
                        "NO_PROXY": "",
                        "no_proxy": "",
                        "http_proxy": f"http://127.0.0.1:{proxy_port}",
                    },
                ):
                    step = PipelineStep(
                        step="reply",
                        type=StepType.ALGORITHM,
                        capability_id="utils.algorithm.email",
                        capability_version="1.0.0",
                    )
                    scope = PluginScope("tenant_a", "mail", "a" * 32)
                    command = PipelineCommand(
                        correlation_id=uuid4(),
                        pipeline="mail",
                        tenant_id="tenant_a",
                        step="reply",
                        step_type=StepType.ALGORITHM,
                        resource_class=VisionResourceClass.CPU,
                        payload={
                            "record": {
                                "raw_payload": {
                                    "metadata": {
                                        "source_kind": "email",
                                        "account_id": "a" * 32,
                                        "email_id": "b" * 32,
                                        "message_id": "<one@example.org>",
                                        "sender": "alice@example.org",
                                        "recipients": ["bob@example.org"],
                                    }
                                }
                            }
                        },
                    )
                    result = await email_reply(scope, step).execute(
                        command, step
                    )
            self.assertEqual(result["email_reply"], {"status": "queued"})
            self.assertEqual(proxy_requests, [])
            self.assertEqual(len(destination_requests), 1)
            self.assertIn(
                b"POST /pipeline/reply HTTP/1.1", destination_requests[0]
            )
            self.assertIn(
                b"x-extension-key: " + b"k" * 48, destination_requests[0]
            )

    async def test_mail_requests_preserve_scope_and_only_forward_supported_operation_fields(
        self,
    ) -> None:
        scope = PluginScope("tenant_a", "mail", "a" * 32)
        command = PipelineCommand(
            correlation_id=uuid4(),
            pipeline="mail",
            tenant_id="tenant_a",
            step="read",
            step_type=StepType.ALGORITHM,
            resource_class=VisionResourceClass.CPU,
            payload={
                "record": {
                    "raw_payload": {
                        "metadata": {
                            "source_kind": "email",
                            "account_id": "a" * 32,
                            "email_id": "b" * 32,
                            "message_id": "<one@example.org>",
                            "sender": "alice@example.org",
                            "recipients": ["bob@example.org"],
                        }
                    }
                },
                "email_reply_decision": {
                    "decision_id": "c" * 64,
                    "tenant": "forged",
                },
                "email_reply": {"id": "d" * 32, "sender": "forged@example.org"},
            },
        )
        cases = (
            (
                "decide",
                decide_email_reply,
                StepParams.model_validate(
                    {"instructions": "Reply to questions only."}
                ),
            ),
            (
                "context",
                email_context,
                StepParams.model_validate({"include_attachments": False}),
            ),
            (
                "compose",
                compose_email_reply,
                StepParams.model_validate(
                    {
                        "generation": "template",
                        "template": "Hello {{ sender }}",
                        "source_attachment_indices": [1, 2],
                    }
                ),
            ),
            ("reply", email_reply, StepParams()),
        )
        step = PipelineStep(
            step="read",
            type=StepType.ALGORITHM,
            capability_id="utils.algorithm.email_context",
            capability_version="1.0.0",
        )
        requests: list[httpx.Request] = []
        client = httpx.AsyncClient

        def capture(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={})

        def local_client(**_options: object) -> httpx.AsyncClient:
            return client(transport=httpx.MockTransport(capture))

        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "service-key"
            key_file.write_text("k" * 48, encoding="utf-8")
            with (
                patch.dict(
                    os.environ,
                    {
                        "UTILS_SERVICE_URL": "http://utils.test",
                        "UTILS_SERVICE_KEY_FILE": str(key_file),
                    },
                ),
                patch(
                    "galadril_plugins.utils.pipelines.actions.httpx.AsyncClient",
                    new=local_client,
                ),
            ):
                for index, (operation, factory, params) in enumerate(cases, 1):
                    with self.subTest(operation=operation):
                        configured = step.model_copy(update={"params": params})
                        await factory(scope, configured).execute(
                            command, configured
                        )
                        self.assertEqual(len(requests), index)
                        request = requests[-1]
                        self.assertEqual(
                            request.url.path, "/pipeline/" + operation
                        )
                        payload = _JSON_OBJECT.validate_json(request.content)
                        self.assertEqual(payload["tenant"], "tenant_a")
                        self.assertEqual(payload["pipeline_id"], "mail")
                        self.assertEqual(payload["revision_id"], "a" * 32)
                        self.assertNotIn("sender", payload)
                        if operation == "compose":
                            self.assertEqual(
                                json_at(
                                    payload["composition"],
                                    "source_attachment_indices",
                                ),
                                [1, 2],
                            )
                        if operation == "reply":
                            self.assertEqual(payload["decision_id"], "c" * 64)
                            self.assertEqual(payload["draft_id"], "d" * 32)

                invalid_step = step.model_copy(
                    update={
                        "params": StepParams.model_validate(
                            {"tenant": "foreign"}
                        )
                    }
                )
                with self.assertRaises(ValidationError):
                    await decide_email_reply(scope, invalid_step).execute(
                        command, invalid_step
                    )
                with self.assertRaisesRegex(ValueError, "tenant mismatch"):
                    await email_context(scope, step).execute(
                        command.model_copy(update={"tenant_id": "foreign"}),
                        step,
                    )
                self.assertEqual(len(requests), len(cases))


class EmailPipeline(unittest.TestCase):
    def test_participants_are_stable_per_tenant_and_share_the_message_event(
        self,
    ) -> None:
        scope = PluginScope("tenant_a", "mail", "a" * 32)
        step = PipelineStep(
            step="participants",
            type=StepType.ALGORITHM,
            input_from=["mail"],
            capability_id="utils.algorithm.email",
            capability_version="1.0.0",
        )
        metadata: dict[str, JsonValue] = {
            "source_kind": "email",
            "account_id": "a" * 32,
            "email_id": "b" * 32,
            "message_id": "<one@example.org>",
            "thread_id": "thread",
            "sender": "alice@example.org",
            "recipients": ["bob@example.org", "alice@example.org"],
            "subject": "Meeting",
            "date": "Mon, 26 Oct 2026 10:30:00 +0100",
            "references": "",
        }
        command = PipelineCommand(
            correlation_id=uuid4(),
            pipeline="mail",
            tenant_id="tenant_a",
            step="participants",
            step_type=StepType.ALGORITHM,
            resource_class=VisionResourceClass.CPU,
            payload={
                "record": {
                    "record_id": "record",
                    "timestamp": "2026-10-27T00:00:00Z",
                    "raw_payload": {"content": "Hello", "metadata": metadata},
                }
            },
        )
        handler = email_participants(scope, step)
        first = asyncio.run(handler.execute(command, step))
        second = asyncio.run(handler.execute(command, step))
        self.assertEqual(first, second)
        self.assertEqual(
            json_at(first["record"], "timestamp"), "2026-10-26T09:30:00+00:00"
        )
        participants = first["data"]
        assert isinstance(participants, list)
        self.assertEqual(len(participants), 2)
        self.assertEqual(
            json_at(first["record"], "raw_payload", "metadata", "message_id"),
            "<one@example.org>",
        )
        self.assertEqual(
            json_at(first["data"], 0, "roles"), ["sender", "recipient"]
        )
        self.assertEqual(
            json_at(first["data"], 0, "gol_symbol_key"),
            "communication.people::Person",
        )
        self.assertEqual(
            json_at(first["data"], 0, "gol_value"),
            {"name": "alice@example.org"},
        )
        self.assertEqual(
            json_at(first["record"], "gol_symbol_key"),
            "communication.mail::Message",
        )
        self.assertEqual(
            json_at(first["record"], "gol_value"),
            {
                "subject": "Meeting",
                "id": "<one@example.org>",
                "date": "2026-10-26T09:30:00.000000000Z",
            },
        )
        other = asyncio.run(
            email_participants(
                PluginScope("tenant_b", "mail", "a" * 32), step
            ).execute(
                command.model_copy(update={"tenant_id": "tenant_b"}), step
            )
        )
        self.assertNotEqual(
            json_at(first["data"], 0, "resolved_entity_id"),
            json_at(other["data"], 0, "resolved_entity_id"),
        )

    def test_proposed_mail_observations_preserve_domain_facts_before_identity_assignment(
        self,
    ) -> None:
        from galadril_plugins.utils.pipelines.observations import (
            propose_mail_observation,
        )

        raw: dict[str, JsonValue] = {
            "metadata": {
                "source_kind": "email",
                "account_id": "a" * 32,
                "email_id": "b" * 32,
                "message_id": "<one@example.org>",
                "sender": "Alice@example.org",
                "recipients": ["bob@example.org", "alice@example.org"],
                "subject": "Meeting",
                "date": "Mon, 26 Oct 2026 10:30:00 +0100",
            }
        }
        step = PipelineStep.model_validate(
            {
                "step": "observe",
                "type": "algorithm",
                "capability_id": "utils.algorithm.email",
            }
        )
        command = PipelineCommand(
            correlation_id=uuid4(),
            pipeline="mail",
            tenant_id="tenant_a",
            step="observe",
            step_type=StepType.ALGORITHM,
            resource_class=VisionResourceClass.CPU,
            payload={
                "record": {
                    "storage_path": "s3://raw/tenant_a/source/mail",
                    "raw_payload": raw,
                }
            },
        )
        legacy = asyncio.run(
            email_participants(
                PluginScope("tenant_a", "mail", "revision"), step
            ).execute(command, step)
        )
        participants = legacy["data"]
        assert isinstance(participants, list)
        proposed = asyncio.run(propose_mail_observation(raw, {}))
        self.assertEqual(
            proposed["participants"],
            [
                {
                    key: value
                    for key, value in _JSON_OBJECT.validate_python(item).items()
                    if key != "resolved_entity_id"
                }
                for item in participants
            ],
        )
        self.assertEqual(
            proposed["message"],
            {
                key: value
                for key, value in _JSON_OBJECT.validate_python(
                    legacy["record"]
                ).items()
                if key
                in {"timestamp", "event_type", "gol_symbol_key", "gol_value"}
            },
        )
        raw_metadata = raw["metadata"]
        assert isinstance(raw_metadata, dict)
        raw_metadata["date"] = "not an IMAP date"
        no_date = asyncio.run(propose_mail_observation(raw, {}))
        self.assertNotIn(
            "timestamp", _JSON_OBJECT.validate_python(no_date["message"])
        )

    def test_deferred_extraction_still_rejects_an_injected_header(
        self,
    ) -> None:
        registry = PluginRegistry.discover()
        self.assertFalse(
            any(
                item.id == "utils.algorithm.email"
                for item in registry.catalog.capabilities
            )
        )
        from galadril_plugins.utils.pipelines.observations import EmailMetadata

        with self.assertRaises(ValidationError):
            EmailMetadata(
                source_kind="email",
                account_id="a" * 32,
                email_id="b" * 32,
                sender="alice@example.org\nBcc:other@example.org",
                recipients=("bob@example.org",),
                message_id="<one@example.org>",
            )


class ReplyTemplates(unittest.TestCase):
    def test_templates_reject_unknown_fields_and_do_not_evaluate_expressions(
        self,
    ) -> None:
        from galadril_plugins.utils.models import ReplyComposition
        from pydantic import ValidationError

        for value in [
            "Hello {{ credentials }}",
            "{{ sender.__class__ }}",
            "{{ sender",
        ]:
            with self.assertRaises(ValidationError):
                ReplyComposition(generation="template", template=value)


class AuthoredLayout(unittest.TestCase):
    def test_operator_source_matches_the_installed_capability(self) -> None:
        source = Source.model_validate_json(
            Path(__file__).with_name("utils-ingestion.json").read_bytes()
        )
        self.assertEqual(source.capability_id, "utils.input.email")
        PluginRegistry.discover().validate_input("utils.input.email", source)
        self.assertIsNotNone(source.ingestion)
        secondary = source.secondary_ingestion
        assert secondary is not None
        self.assertEqual(secondary.contract.effects, ("attach",))
        self.assertEqual(secondary.contract.model_requirements, ())

    def test_external_resource_binding_requires_an_exact_capability_version(
        self,
    ) -> None:
        registry = PluginRegistry.discover()
        source = {
            "id": "mail",
            "account_id": "a" * 32,
            "topic": "raw",
            "match_pattern": ".*",
            "schema_path": "schemas/avro/email.avsc",
            "parser": "json",
            "source_kind": "email",
            "capability_id": "utils.input.email",
        }
        with self.assertRaisesRegex(ValueError, "version"):
            registry.validate_pipeline(
                {"name": "Mail", "sources": [source], "pipeline": []}
            )
        source["capability_version"] = "1.0.0"
        with self.assertRaisesRegex(ValueError, "version"):
            registry.validate_pipeline(
                {"name": "Mail", "sources": [source], "pipeline": []}
            )
        source["capability_version"] = "1.1.0"
        registry.validate_pipeline(
            {"name": "Mail", "sources": [source], "pipeline": []}
        )
        source["account_id"] = "bad-id"
        with self.assertRaises(ValueError):
            registry.validate_pipeline(
                {"name": "Mail", "sources": [source], "pipeline": []}
            )

    def test_mailbox_selection_survives_runtime_source_validation(self) -> None:
        source = Source.model_validate(
            {
                "id": "mail",
                "match_pattern": ".*",
                "schema_path": "email.avsc",
                "account_id": "a" * 32,
            }
        )
        self.assertEqual(source.model_dump()["account_id"], "a" * 32)

    def test_layout_metadata_is_not_interpreted_as_service_configuration(
        self,
    ) -> None:
        registry = PluginRegistry.discover()
        registry.validate_pipeline(
            {
                "name": "Mail",
                "sources": [
                    {
                        "id": "mail",
                        "account_id": "a" * 32,
                        "topic": "raw",
                        "match_pattern": ".*",
                        "schema_path": "schemas/avro/email.avsc",
                        "parser": "json",
                        "source_kind": "email",
                        "capability_id": "utils.input.email",
                        "capability_version": "1.1.0",
                    }
                ],
                "pipeline": [],
                "editor": {"positions": {"mail": {"x": 40, "y": 80}}},
            }
        )


if __name__ == "__main__":
    unittest.main()
