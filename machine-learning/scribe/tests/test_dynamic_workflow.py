"""Exercise native plugin delegation with isolated model conversations."""

import asyncio
import json
import sys
import unittest
from collections.abc import AsyncIterator
from unittest.mock import patch

import httpx
from galadril_plugins.recours_contentieux_administratif.litigation.instruction import (
    Decomposition,
    Ground,
    instruct,
)
from galadril_scribe.builtin import PolicyFailure, Progress, SecretPolicy
from galadril_scribe.contracts import (
    HistoryMessage,
    ModelConfig,
    RunRequest,
    Settings,
)
from galadril_scribe.dependencies import Dependencies
from galadril_scribe.execution import StreamingText, safe_to_replay
from galadril_scribe.media import StorageMedia
from galadril_scribe.teams import AgentDefinition, TeamDefinition
from galadril_scribe.workflows import TaskGraph, TaskResult, TaskSpec
from pydantic import JsonValue, SecretStr
from pydantic_ai import RunContext
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage, UsageLimits
from scribe_fixture_runtime import FixtureRuntime as Runtime


class ToolExecutionPolicyTest(unittest.IsolatedAsyncioTestCase):
    def test_rotated_credentials_never_cross_the_stream_boundary(self) -> None:
        policy = SecretPolicy(())
        stream = StreamingText(policy)
        secret = "fixture-rotated-grant"
        policy.register_secret(secret)

        self.assertEqual(stream.feed("Public " + secret[:6]), "Public ")
        self.assertEqual(
            stream.feed(secret[6:] + " evidence", final=True),
            "[REDACTED] evidence",
        )

        for index in range(15):
            policy.register_secret(f"spare-fixture-{index}")
        policy.register_secret(secret)
        with self.assertRaises(PolicyFailure):
            policy.register_secret("over-budget-fixture")

    def test_a_transport_result_cannot_rename_a_pending_tool(self) -> None:
        effect = ModelResponse(
            parts=[ToolCallPart("publish_report", {}, "pending-report")]
        )
        for outcome in ("success", "interrupted"):
            with self.subTest(outcome=outcome):
                result = ModelRequest(
                    parts=[
                        ToolReturnPart(
                            "web_search",
                            "A separate result",
                            "pending-report",
                            outcome=outcome,
                        ),
                    ]
                )
                self.assertFalse(safe_to_replay([effect, result]))
        duplicate = ModelResponse(
            parts=[ToolCallPart("web_search", {}, "pending-report")]
        )
        self.assertFalse(safe_to_replay([effect, duplicate]))

    async def test_cancelled_progress_preserves_private_web_consent(
        self,
    ) -> None:
        started = asyncio.Event()
        waiting = asyncio.Event()
        limits = UsageLimits(request_limit=3, tool_calls_limit=2)

        async def emit(value: str) -> None:
            started.set()
            await waiting.wait()

        async with httpx.AsyncClient() as client:
            ctx = RunContext(
                deps=Dependencies(
                    client=client,
                    tools_url="http://gateway/tools",
                    capability="fixture-grant",
                    sandbox=None,
                    media=StorageMedia(client),
                ),
                model=TestModel(),
                usage=RunUsage(requests=3, tool_calls=2),
                usage_limits=limits,
            )
            progress = Progress(emit=emit, policy=SecretPolicy(()))

            async def publish_tool() -> None:
                await progress.tool(
                    ctx,
                    FunctionToolCallEvent(
                        ToolCallPart("read_file", {}, "read")
                    ),
                )

            callback = asyncio.create_task(publish_tool())
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
            finally:
                callback.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await callback

            self.assertTrue(ctx.deps.web_requires_approval)
            budget = progress.get_instructions()(ctx)
            self.assertIn("Remaining tool calls: 0", budget)
            self.assertIn("remaining model requests: 0", budget)
            self.assertIn(
                "Do not start another research or planning cycle.", budget
            )
            with self.assertRaises(UsageLimitExceeded):
                limits.check_before_request(ctx.usage)

    async def test_tool_progress_rejects_a_generation_secret(self) -> None:
        emitted: list[str] = []

        async def emit(value: str) -> None:
            emitted.append(value)

        async with httpx.AsyncClient() as client:
            ctx = RunContext(
                deps=Dependencies(
                    client=client,
                    tools_url="http://gateway/tools",
                    capability="fixture-grant",
                    sandbox=None,
                    media=StorageMedia(client),
                ),
                model=TestModel(),
                usage=RunUsage(),
            )
            progress = Progress(
                emit=emit, policy=SecretPolicy(("fixture-grant",))
            )
            with self.assertRaises(PolicyFailure):
                await progress.tool(
                    ctx,
                    FunctionToolCallEvent(
                        ToolCallPart("read_file", {}, "fixture-grant")
                    ),
                )
            self.assertEqual(emitted, [])


class DynamicWorkflowTest(unittest.IsolatedAsyncioTestCase):
    async def test_additional_evidence_never_widens_the_authorized_source_scope(
        self,
    ) -> None:
        ground = Ground(
            id="m0",
            question="Question",
            cause="legalite_externe",
            branches=("procedure",),
            passages=("Original",),
        )
        research_roles = {"normes", "jurisprudence", "preuves", "objections"}

        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            return None

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            if spec.id.endswith("-decomposition"):
                return Decomposition(grounds=(ground,)).model_dump_json()
            if spec.role not in research_roles:
                return "Fixture text for an independent task"
            if spec.evidence:
                return json.dumps({"analysis": "Verified authorized exhibit"})
            return json.dumps(
                {
                    "analysis": "An exhibit is missing",
                    "requested_evidence": [0],
                    "access_reason": "Verify the notification date",
                }
            )

        denied = TaskGraph(
            execute, storage, RunUsage(), UsageLimits(request_limit=100)
        )
        with self.assertRaises(ExceptionGroup) as error:
            await instruct(denied, "Original", (), (), refinements=1)
        self.assertIsNotNone(
            error.exception.subgroup(
                lambda item: (
                    isinstance(item, ValueError)
                    and "source authorization" in str(item)
                )
            )
        )
        denied_research = [
            spec
            for spec in denied.specs.values()
            if spec.role in research_roles
        ]
        self.assertEqual(len(denied_research), 4)
        self.assertEqual([spec.evidence for spec in denied_research], [()] * 4)

        authorized = TaskGraph(
            execute, storage, RunUsage(), UsageLimits(request_limit=100)
        )
        result = await instruct(authorized, "Original", (0,), (), refinements=1)
        self.assertEqual(result["status"], "human_validation_required")
        research = [
            spec
            for spec in authorized.specs.values()
            if spec.role in research_roles
        ]
        self.assertEqual(len(research), 8)
        self.assertTrue(all(spec.id in authorized.results for spec in research))
        self.assertCountEqual(
            [spec.evidence for spec in research], [()] * 4 + [(0,)] * 4
        )
        self.assertEqual(
            [
                spec.evidence
                for spec in authorized.specs.values()
                if spec.sealed
            ],
            [()] * 3,
        )

    async def test_full_workflow_does_not_share_reports_with_independent_defenses(
        self,
    ) -> None:
        await self._exercise(refine=False)

    async def test_discovery_refines_one_ground_without_sharing_internal_reports(
        self,
    ) -> None:
        await self._exercise(refine=True)

    async def _exercise(self, *, refine: bool) -> None:
        seen: list[str] = []
        errors: list[BaseException] = []

        async def model(
            messages: list[ModelMessage], info: AgentInfo
        ) -> ModelResponse:
            instructions = info.instructions or ""
            context = str(messages)
            tools = {item.name for item in info.function_tools}
            if "Task role:" in instructions:
                self.assertIn("Raisonnement et vocabulaire", instructions)
                self.assertNotIn("PRIVATE_HISTORY", context)
                self.assertNotIn("PRIVATE_PROJECT", context)
                self.assertNotIn("instruct_litigation", " ".join(tools))
                if "Identifie exclusivement les moyens" in context:
                    return ModelResponse(
                        parts=[
                            TextPart(
                                json.dumps(
                                    {
                                        "grounds": [
                                            {
                                                "id": f"m{i}",
                                                "question": f"Question {i}",
                                                "cause": "legalite_externe",
                                                "branches": ["procedure"],
                                                "passages": ["Texte original."],
                                                "evidence": [],
                                            }
                                            for i in range(3)
                                        ]
                                    }
                                )
                            )
                        ]
                    )
                role = instructions.split("Task role: ")[1].split("\n")[0]
                seen.append(role)
                if role in {"procedure", "sources", "rejet"}:
                    self.assertIn("DRAFT_PUBLIC", context)
                    self.assertNotIn("PRIVATE_REPORT", context)
                    self.assertIn("web_search", tools)
                    self.assertIn("search_official_law", tools)
                    self.assertNotIn("document_search", tools)
                    self.assertNotIn("search_conversation_history", tools)
                    return ModelResponse(
                        parts=[TextPart("Independent defense")]
                    )
                if "Rédaction contentieuse" in instructions:
                    return ModelResponse(parts=[TextPart("DRAFT_PUBLIC")])
                if "Vérification finale distincte" in context:
                    return ModelResponse(
                        parts=[TextPart("Human validation required")]
                    )
                self.assertNotIn("PRIVATE_REPORT", context)
                if (
                    refine
                    and role == "normes"
                    and "Question actuelle : Question 0" in context
                ):
                    return ModelResponse(
                        parts=[
                            TextPart(
                                json.dumps(
                                    {
                                        "analysis": "PRIVATE_REPORT",
                                        "follow_up_question": "Question reformulée",
                                    }
                                )
                            )
                        ]
                    )
                return ModelResponse(
                    parts=[TextPart(json.dumps({"analysis": "PRIVATE_REPORT"}))]
                )
            self.assertIn("PRIVATE_HISTORY", context)
            tool = "recours_contentieux_c966e1489825_instruct_litigation"
            self.assertIn(tool, tools)
            if "human_validation_required" in context:
                return ModelResponse(
                    parts=[TextPart("Draft ready for human review")]
                )
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        tool,
                        {
                            "memorandum": "Texte original.",
                            "refinements": int(refine),
                        },
                    )
                ]
            )

        async def stream(
            messages: list[ModelMessage], info: AgentInfo
        ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
            response = await model(messages, info)
            for part in response.parts:
                if isinstance(part, TextPart):
                    yield part.content
                elif isinstance(part, ToolCallPart):
                    yield {
                        0: DeltaToolCall(
                            name=part.tool_name,
                            json_args=json.dumps(part.args_as_dict()),
                            tool_call_id="call-workflow",
                        )
                    }

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http:
            runtime = Runtime(
                Settings(
                    gateway_tools_url="http://gateway/internal/chat/tools",
                    models={
                        "test": ModelConfig(
                            provider="vllm",
                            model="fixture",
                            base_url="http://model/v1",
                        )
                    },
                    default_model="test",
                ),
                http,
                model=FunctionModel(model, stream_function=stream),
            )
            replayable = runtime.extensions.replayable(
                (
                    "recours_contentieux_administratif.algorithm.dossier",
                    "recours_contentieux_administratif.mcp.research",
                )
            )
            self.assertIn(
                "recours_contentieux_7f577edfeb94_search_official_law",
                replayable,
            )
            self.assertIn(
                "recours_contentieux_c966e1489825_instruct_litigation",
                replayable,
            )
            self.assertNotIn(
                "recours_contentieux_7f577edfeb94_delete_document", replayable
            )
            pending = [
                ModelResponse(
                    parts=[
                        ToolCallPart(
                            "recours_contentieux_7f577edfeb94_search_official_law",
                            {},
                        )
                    ]
                )
            ]
            self.assertFalse(safe_to_replay(pending))
            self.assertTrue(
                safe_to_replay(pending, replayable_tools=replayable)
            )
            request = RunRequest(
                prompt="Instruis ce mémoire",
                capability=SecretStr("a" * 64),
                execution_mode="research",
                execution_context="recours_contentieux_administratif.administratif",
                web_search=True,
                tool_ids=(
                    "recours_contentieux_administratif.algorithm.dossier",
                    "recours_contentieux_administratif.mcp.research",
                ),
                history=[
                    HistoryMessage(role="user", content="PRIVATE_HISTORY")
                ],
                team=TeamDefinition(
                    id="user.team.case",
                    name="Law",
                    agents=(
                        AgentDefinition(
                            id="selected",
                            mission="PRIVATE_PROJECT",
                            skill_ids=(
                                "recours_contentieux_administratif.skill.faits",
                            ),
                        ),
                    ),
                ),
            )

            def fail_on_runtime_error(event: str, **fields: object) -> None:
                if event == "scribe.run.failed":
                    error = sys.exception()
                    if error is not None:
                        errors.append(error)

            with patch(
                "galadril_scribe.runtime.logger.warning",
                side_effect=fail_on_runtime_error,
            ):
                chunks = [chunk async for chunk in runtime.stream(request)]
            if errors:
                raise errors[0]
        self.assertEqual(chunks[-1].kind, "completed")
        self.assertEqual(
            sum(
                role in {"normes", "jurisprudence", "preuves", "objections"}
                for role in seen
            ),
            16 if refine else 12,
        )
        self.assertEqual(
            set(seen) & {"procedure", "sources", "rejet"},
            {"procedure", "sources", "rejet"},
        )


if __name__ == "__main__":
    unittest.main()
