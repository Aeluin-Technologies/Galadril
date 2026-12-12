"""Document tools expose typed content without deployment or identity selectors."""

import json
import unittest
from unittest.mock import patch

import httpx
from galadril_plugin_sdk.document_templates import TemplateDraft
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.document_tools import (
    Compilation,
    DocumentCase,
    Invoker,
    JobRequest,
    RedactDocument,
    RedactRule,
    TemplateList,
    TemplateRequest,
    document_tools,
)
from galadril_scribe.errors import ToolFailure, UnavailableToolResult
from galadril_scribe.media import StorageMedia
from pydantic import InstanceOf, JsonValue, TypeAdapter, ValidationError
from pydantic_ai import RunContext
from pydantic_ai.models.test import TestModel
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage
from pydantic_ai_harness.ask_user import (
    AskUserAnswer,
    AskUserRequest,
    AskUserResponse,
)

_TEXT_RESULT = TypeAdapter(InstanceOf[str])
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class DocumentToolsTests(unittest.TestCase):
    def test_unknown_authority_and_storage_fields_are_rejected(self) -> None:
        for field in ("tenant", "owner", "bucket", "command", "endpoint"):
            with self.assertRaises(ValidationError):
                Compilation.model_validate(
                    {
                        "documents": [
                            {"template_id": "a" * 32, "version": "b" * 64}
                        ],
                        field: "other",
                    }
                )
        for path in ("../other.cls", "/etc/passwd", "a\\b.cls", "a//b.cls"):
            with self.assertRaises(ValidationError):
                TemplateDraft.model_validate(
                    {
                        "name": "Template",
                        "entrypoint": path,
                        "assets": [{"path": path, "data": "class"}],
                    }
                )

    def test_sources_are_encoded_without_interpreting_latex(self) -> None:
        draft = TemplateDraft.model_validate(
            {
                "name": "Letter",
                "entrypoint": "main.tex",
                "assets": [
                    {
                        "path": "main.tex",
                        "data": "\\newcommand{\\name}[1]{{#1}}",
                    }
                ],
            }
        )
        self.assertEqual(
            draft.wire()["assets"],
            [
                {
                    "path": "main.tex",
                    "data": list(b"\\newcommand{\\name}[1]{{#1}}"),
                }
            ],
        )
        with self.assertRaises(ValidationError):
            TypeAdapter(TemplateRequest).validate_python(
                {"action": "execute", "command": "sh"}
            )

    def test_native_schemas_never_expose_delegation_or_endpoints(self) -> None:
        async def invoke(*args: object) -> str:
            return "{}"

        tools = document_tools(invoke)
        self.assertEqual(
            {tool.name for tool in tools},
            {
                "redact_document",
                "read_document",
                "compile_document",
                "document_templates",
                "document_job",
            },
        )
        for tool in tools:
            schema = str(tool.tool_def.parameters_json_schema)
            for field in ("capability", "s3_endpoint", "turso", "credentials"):
                self.assertNotIn(field, schema)


class DocumentExecutionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: self.fail("Unexpected network request")
                )
            )
        )
        self.context = RunContext(
            deps=Dependencies(
                client=client,
                tools_url="https://gateway.example/tools",
                capability="fixture-capability",
                sandbox=None,
                media=StorageMedia(client),
            ),
            model=TestModel(),
            usage=RunUsage(),
            tool_call_id="fixture-call",
        )

    async def call_tool(
        self, invoke: Invoker, name: str, arguments: dict[str, object]
    ) -> str:
        toolset = FunctionToolset[Dependencies](document_tools(invoke))
        tool = (await toolset.get_tools(self.context))[name]
        return _TEXT_RESULT.validate_python(
            await toolset.call_tool(name, arguments, self.context, tool)
        )

    async def test_malformed_job_status_returns_unavailable_without_publication(
        self,
    ) -> None:
        operations: list[str] = []

        async def invoke(
            ctx: RunContext[Dependencies],
            operation: str,
            payload: dict[str, JsonValue],
        ) -> str:
            operations.append(operation)
            if operation == "compile_document":
                return json.dumps({"job_id": "c" * 64})
            self.assertEqual(
                payload, {"request": {"action": "status", "job_id": "c" * 64}}
            )
            return '{"status":{"private":"provider detail"}}'

        request = Compilation.model_validate(
            {"documents": [{"template_id": "a" * 32, "version": "b" * 64}]}
        )
        result = await self.call_tool(
            invoke, "compile_document", {"request": request}
        )

        self.assertIsInstance(result, UnavailableToolResult)
        self.assertEqual(
            _JSON_OBJECT.validate_json(result)["status"], "unavailable"
        )
        self.assertNotIn("provider detail", result)
        self.assertEqual(operations, ["compile_document", "document_job"])

    async def test_catalog_denial_does_not_abort_the_agent(self) -> None:
        async def denied(*args: object) -> str:
            raise ToolFailure("Authorization refused")

        result = await self.call_tool(
            denied,
            "document_templates",
            {"request": TemplateList(action="list")},
        )
        self.assertEqual(
            _JSON_OBJECT.validate_json(result)["status"], "unavailable"
        )
        self.assertNotIn("Authorization refused", result)

    async def test_document_case_update_requires_interactive_confirmation(
        self,
    ) -> None:
        async def invoke(*args: object) -> str:
            self.fail("An unconfirmed case update reached Gateway")

        response = await self.call_tool(
            invoke,
            "document_templates",
            {
                "request": DocumentCase(
                    action="document_case",
                    template_id="a" * 32,
                    fields={"administration_name": "Fictional Administration"},
                )
            },
        )
        self.assertEqual(
            _JSON_OBJECT.validate_json(response),
            {"status": "confirmation_required"},
        )

    async def test_redaction_forwards_only_document_reference_and_rules(
        self,
    ) -> None:
        calls: list[dict[str, JsonValue]] = []

        async def invoke(
            ctx: RunContext[Dependencies],
            operation: str,
            arguments: dict[str, JsonValue],
        ) -> str:
            self.assertEqual(operation, "redact_document")
            calls.append(arguments)
            return '{"download":{"url":"/pengolo/files/result","name":"redacted.pdf"}}'

        result = await self.call_tool(
            invoke,
            "redact_document",
            {
                "request": RedactDocument(
                    file_id="a" * 32,
                    rules=(RedactRule(kind="regex", pattern=r"\b\w*sal\w*\b"),),
                )
            },
        )
        self.assertIn("/pengolo/files/result", result)
        self.assertEqual(calls[0]["file_id"], "a" * 32)
        self.assertNotIn("content_base64", calls[0])

    async def test_document_case_sends_only_a_fully_confirmed_update(
        self,
    ) -> None:
        confirm_all = False
        calls: list[dict[str, JsonValue]] = []

        async def answerer(questionnaire: AskUserRequest) -> AskUserResponse:
            self.assertEqual(len(questionnaire.questions), 2)
            for question in questionnaire.questions:
                self.assertEqual(
                    tuple(option.label for option in question.options),
                    ("Confirmer", "Refuser"),
                )
            return AskUserResponse(
                answers=tuple(
                    AskUserAnswer(
                        header=question.header,
                        selected=(
                            "Confirmer"
                            if confirm_all or index == 0
                            else "Refuser",
                        ),
                    )
                    for index, question in enumerate(questionnaire.questions)
                )
            )

        async def invoke(
            ctx: RunContext[Dependencies],
            operation: str,
            payload: dict[str, JsonValue],
        ) -> str:
            self.assertEqual(operation, "document_templates")
            calls.append(payload)
            return '{"profile_ready":true}'

        self.context.deps.answerer = answerer
        fields = {
            "court_name": "Fixture court",
            "administration_name": "Fixture administration",
        }
        request = DocumentCase(
            action="document_case", template_id="a" * 32, fields=fields
        )
        declined = await self.call_tool(
            invoke, "document_templates", {"request": request}
        )
        self.assertEqual(
            _JSON_OBJECT.validate_json(declined), {"status": "not_confirmed"}
        )
        self.assertEqual(calls, [])

        confirm_all = True
        confirmed = await self.call_tool(
            invoke, "document_templates", {"request": request}
        )
        self.assertEqual(
            _JSON_OBJECT.validate_json(confirmed), {"profile_ready": True}
        )
        self.assertEqual(
            calls,
            [
                {
                    "request": {
                        "action": "document_case",
                        "template_id": "a" * 32,
                        "fields": fields,
                    }
                }
            ],
        )

    async def test_failed_or_cancelled_job_is_not_published(self) -> None:
        request = Compilation.model_validate(
            {"documents": [{"template_id": "a" * 32, "version": "b" * 64}]}
        )
        for state in ("failed", "cancelled"):
            with self.subTest(state=state):
                operations: list[str] = []

                async def invoke(
                    ctx: RunContext[Dependencies],
                    operation: str,
                    payload: dict[str, JsonValue],
                    job_state: str = state,
                    operations: list[str] = operations,
                ) -> str:
                    operations.append(operation)
                    if operation == "compile_document":
                        return json.dumps({"job_id": "c" * 64})
                    self.assertEqual(
                        payload,
                        {"request": {"action": "status", "job_id": "c" * 64}},
                    )
                    return json.dumps({"status": job_state})

                response = await self.call_tool(
                    invoke, "compile_document", {"request": request}
                )
                self.assertEqual(
                    _JSON_OBJECT.validate_json(response),
                    {"status": state, "job_ids": ["c" * 64]},
                )
                self.assertEqual(
                    operations, ["compile_document", "document_job"]
                )

    async def test_unavailable_compilation_or_poll_returns_a_tool_result(
        self,
    ) -> None:
        request = Compilation.model_validate(
            {"documents": [{"template_id": "a" * 32, "version": "b" * 64}]}
        )
        for blocked in ("compile_document", "document_job"):
            with self.subTest(operation=blocked):
                calls: list[str] = []

                async def invoke(
                    ctx: RunContext[Dependencies],
                    operation: str,
                    payload: dict[str, JsonValue],
                    blocked: str = blocked,
                    calls: list[str] = calls,
                ) -> str:
                    calls.append(operation)
                    if operation == blocked:
                        raise ToolFailure("Fixture service unavailable")
                    return json.dumps({"job_id": "c" * 64})

                response = await self.call_tool(
                    invoke, "compile_document", {"request": request}
                )
                result = _JSON_OBJECT.validate_json(response)
                self.assertEqual(result["status"], "unavailable")
                self.assertEqual(result["operation"], blocked)
                self.assertEqual(calls[-1], blocked)

    async def test_multiple_compilations_publish_one_zip_with_stable_request_ids(
        self,
    ) -> None:
        calls: list[tuple[str, dict[str, JsonValue]]] = []

        async def invoke(
            ctx: RunContext[Dependencies],
            operation: str,
            payload: dict[str, JsonValue],
        ) -> str:
            calls.append((operation, payload))
            if operation == "compile_document":
                return json.dumps(
                    {
                        "job_id": "c" * 64
                        if len([item for item in calls if item[0] == operation])
                        % 2
                        else "d" * 64,
                        "status": "queued",
                    }
                )
            arguments = payload.get("request")
            if (
                operation == "document_job"
                and isinstance(arguments, dict)
                and arguments.get("action") == "status"
            ):
                return json.dumps({"status": "completed"})
            return json.dumps(
                {"file": {"name": "letters.zip", "expiresAt": 604800000}}
            )

        request = Compilation.model_validate(
            {
                "documents": [
                    {"template_id": "a" * 32, "version": "b" * 64},
                    {"template_id": "a" * 32, "version": "e" * 64},
                ],
                "name": "letters.pdf",
            }
        )
        await self.call_tool(invoke, "compile_document", {"request": request})
        first = [
            payload
            for operation, payload in calls
            if operation == "compile_document"
        ]
        self.assertEqual(
            calls[-1],
            (
                "document_job",
                {
                    "request": {
                        "action": "save_batch",
                        "job_ids": ["c" * 64, "d" * 64],
                        "name": "letters.zip",
                    }
                },
            ),
        )
        calls.clear()
        await self.call_tool(invoke, "compile_document", {"request": request})
        self.assertEqual(
            first,
            [
                payload
                for operation, payload in calls
                if operation == "compile_document"
            ],
        )

    async def test_unfinished_job_is_returned_without_saving_after_poll_budget(
        self,
    ) -> None:
        operations: list[str] = []

        async def submit(
            ctx: RunContext[Dependencies],
            operation: str,
            payload: dict[str, JsonValue],
        ) -> str:
            operations.append(operation)
            self.assertEqual(operation, "compile_document")
            return json.dumps({"job_id": "c" * 64})

        request = Compilation.model_validate(
            {"documents": [{"template_id": "a" * 32, "version": "b" * 64}]}
        )
        with patch(
            "galadril_scribe.document_tools.monotonic", side_effect=[10.0, 81.0]
        ):
            response = await self.call_tool(
                submit, "compile_document", {"request": request}
            )

        result = _JSON_OBJECT.validate_json(response)
        self.assertEqual(result["status"], "queued")
        self.assertEqual(result["job_ids"], ["c" * 64])
        self.assertEqual(operations, ["compile_document"])

    async def test_job_actions_forward_only_the_requested_ids(self) -> None:
        calls: list[dict[str, JsonValue]] = []

        async def invoke(
            ctx: RunContext[Dependencies],
            operation: str,
            payload: dict[str, JsonValue],
        ) -> str:
            self.assertEqual(operation, "document_job")
            calls.append(payload)
            return '{"accepted":true}'

        first, second = "c" * 64, "d" * 64
        for request, expected in (
            (
                JobRequest(action="status", job_id=first),
                {"action": "status", "job_id": first},
            ),
            (
                JobRequest(action="cancel", job_id=first),
                {"action": "cancel", "job_id": first},
            ),
            (
                JobRequest(action="save", job_id=first, name="reply.pdf"),
                {"action": "save", "job_id": first, "name": "reply.pdf"},
            ),
            (
                JobRequest(
                    action="save_batch",
                    job_ids=(first, second),
                    name="replies.zip",
                ),
                {
                    "action": "save_batch",
                    "job_ids": [first, second],
                    "name": "replies.zip",
                },
            ),
        ):
            with self.subTest(action=request.action):
                response = await self.call_tool(
                    invoke, "document_job", {"request": request}
                )
                self.assertEqual(
                    _JSON_OBJECT.validate_json(response), {"accepted": True}
                )
                self.assertEqual(calls[-1], {"request": expected})

        for request, error in (
            (JobRequest(action="status"), "Job ID is required"),
            (JobRequest(action="save_batch"), "Job IDs are required"),
        ):
            with (
                self.subTest(action=request.action),
                self.assertRaisesRegex(ValueError, error),
            ):
                await self.call_tool(
                    invoke,
                    "document_job",
                    {"request": request},
                )
        self.assertEqual(len(calls), 4)

    async def test_read_document_preserves_the_published_version_and_offset(
        self,
    ) -> None:
        async def invoke(
            ctx: RunContext[Dependencies],
            operation: str,
            payload: dict[str, JsonValue],
        ) -> str:
            self.assertEqual(operation, "document_templates")
            self.assertEqual(
                payload,
                {
                    "request": {
                        "action": "read",
                        "template_id": "a" * 32,
                        "version": "b" * 64,
                        "path": "support/example.cls",
                        "offset": 4096,
                    }
                },
            )
            return '{"text":"Fixture class"}'

        result = await self.call_tool(
            invoke,
            "read_document",
            {
                "template_id": "a" * 32,
                "version": "b" * 64,
                "path": "support/example.cls",
                "offset": 4096,
            },
        )
        self.assertEqual(
            _JSON_OBJECT.validate_json(result), {"text": "Fixture class"}
        )


if __name__ == "__main__":
    unittest.main()
