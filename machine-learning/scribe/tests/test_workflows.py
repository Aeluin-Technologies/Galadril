"""Exercise scoped delegation independently of domain prompts and live models."""

import asyncio
import hashlib
import re
import sys
import unittest
from decimal import Decimal
from time import perf_counter

from galadril_scribe.dependencies import Dependencies, WebSearchBudget
from galadril_scribe.extensions import MediatedToolset
from galadril_scribe.workflow_execution import ArtifactReader, WorkflowExecutor
from galadril_scribe.workflows import (
    Question,
    StateAccess,
    TaskGraph,
    TaskResult,
    TaskSpec,
    WorkflowToolset,
)
from pydantic import JsonValue, SecretStr
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.usage import RunUsage, UsageLimits


def _score(
    text: str, expected: str, sources: tuple[str, ...]
) -> tuple[bool, int, int]:
    """Score only the final report, including extraneous identifiers in precision."""
    words = text.upper().split()
    cited = set(re.findall(r"\bF[0-9]+\b", text.upper()))
    valid = (
        len(words) == 1 + len(cited)
        and words[:1] == [expected]
        and set(words[1:]) == cited
    )
    return valid, len(cited.intersection(sources)), len(cited)


async def _pair(
    executor: WorkflowExecutor,
    workers: dict[str, tuple[str, ...]],
    storage: StateAccess,
) -> None:
    """Compare single and split reviews on the same closed, wholly synthetic record."""
    for name, packet, expected, sources in (
        (
            "permit",
            "Règle fictive : la formation est régulière si au moins trois membres votent. F1 projet de procès-verbal : quatre votants. F2 procès-verbal signé qui remplace le projet : trois présents. F3 rectification signée : un des trois présents n'a pas voté. F4 tarif du parking. La formation est-elle régulière ? Citer la version définitive et sa correction.",
            "NO",
            ("F2", "F3"),
        ),
        (
            "grant",
            "Règle fictive : il faut une inscription avant le 4 juin et un séjour d'au moins deux nuits. F5 inscription enregistrée le 3 juin. F6 facture acquittée : nuits des 5 et 6 juin. F7 inscription du 7 juin concernant un autre bénéficiaire. F8 horaires des cours. Les deux conditions sont-elles remplies ? Citer les preuves directes.",
            "YES",
            ("F5", "F6"),
        ),
    ):
        for split in (False, True) if name == "permit" else (True, False):
            usage = RunUsage()
            graph = TaskGraph(
                executor,
                storage,
                usage,
                UsageLimits(request_limit=8, total_tokens_limit=32000),
                concurrency=2,
            )
            started = perf_counter()
            inputs: tuple[str, ...] = ()
            if split:
                reports = await graph.investigate(
                    tuple(
                        Question(
                            id=role,
                            worker=role,
                            objective=packet,
                            criterion=criterion,
                            request_budget=2,
                        )
                        for role, criterion in (
                            (
                                "facts",
                                "Repère les preuves directes avec leurs identifiants. Deux phrases au plus.",
                            ),
                            (
                                "review",
                                "Teste l'objection la plus forte et identifie les pièces à écarter. Deux phrases au plus.",
                            ),
                        )
                    ),
                    workers,
                )
                inputs = tuple(row.id for row in reports)
            (report,) = await graph.investigate(
                (
                    Question(
                        id="verdict",
                        worker="check",
                        objective=packet,
                        criterion="Réponds uniquement par YES ou NO suivi des identifiants utiles séparés par des espaces, sans ponctuation ni justification.",
                        input_ids=inputs,
                        request_budget=2,
                    ),
                ),
                workers,
            )
            elapsed = round((perf_counter() - started) * 1000)
            valid, correct, total = _score(report.content, expected, sources)
            print(
                "PAIR",
                name,
                int(split),
                usage.requests,
                usage.input_tokens,
                usage.cache_read_tokens,
                usage.output_tokens,
                usage.cost,
                elapsed,
                int(valid),
                correct,
                total,
                len(sources),
                flush=True,
            )
            if usage.requests > 8 or usage.total_tokens > 32000:
                raise ValueError("Exceeded the common comparison budget")


class WorkflowTest(unittest.IsolatedAsyncioTestCase):
    def test_inquiry_scoring_rejects_spurious_sources_and_wrong_conclusions(
        self,
    ) -> None:
        self.assertEqual(
            _score("YES F1 F2 F3", "YES", ("F1", "F2", "F3")), (True, 3, 3)
        )
        self.assertEqual(
            _score("NO F1 F1 F3 F9", "YES", ("F1", "F2", "F3")), (False, 2, 3)
        )
        self.assertEqual(_score("YES NO F1", "YES", ("F1",)), (False, 1, 1))

    async def test_unavailable_questions_resume_without_charging_completed_siblings(
        self,
    ) -> None:
        from galadril_scribe.workflows import ProviderDeferred

        state: dict[str, JsonValue] = {}
        attempts: list[str] = []

        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            if value is not None:
                state[key] = value
            return state.get(key)

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            self.assertIsNotNone(limits.tool_calls_limit)
            self.assertIsNotNone(limits.cost_limit)
            attempts.append(spec.id)
            usage.requests += 1
            usage.tool_calls += 1
            usage.cost = Decimal("0.001")
            if spec.id == "supplier" and attempts.count(spec.id) == 1:
                raise ProviderDeferred(60)
            return "checked"

        limits = UsageLimits(
            request_limit=16,
            total_tokens_limit=40000,
            tool_calls_limit=8,
            cost_limit=Decimal("1"),
        )
        graph = TaskGraph(execute, storage, RunUsage(), limits, concurrency=2)

        def question(name: str, parent: str | None = None) -> Question:
            return Question(
                id=name,
                worker="check",
                objective="Review evidence",
                criterion="Verify source",
                parent=parent,
            )

        tasks = (
            question("supplier"),
            question("independent"),
            question("later", "supplier"),
        )
        workers = {"check": ("test.skill",)}
        from unittest.mock import patch

        with patch("galadril_scribe.workflows.time.time", return_value=1000):
            results = await graph.investigate(tasks, workers)
            self.assertEqual([row.id for row in results], ["independent"])
            self.assertEqual(graph.usage.tool_calls, 2)
            self.assertEqual(graph.usage.cost, Decimal("0.002"))
            self.assertNotIn("later", attempts)
            resumed = TaskGraph(execute, storage, RunUsage(), limits)
            await resumed.restore_questions(graph.question_ids(), workers)
            self.assertEqual(resumed.usage.requests, 2)
            await resumed.investigate(tasks, workers)
            self.assertEqual(len(attempts), 2)
        with patch("galadril_scribe.workflows.time.time", return_value=1061):
            await resumed.investigate(tasks, workers)
        self.assertEqual(attempts.count("independent"), 1)
        self.assertEqual(attempts.count("supplier"), 2)
        self.assertEqual(attempts.count("later"), 1)
        self.assertEqual(resumed.usage.requests, 4)
        self.assertEqual(
            resumed.current_results().keys(),
            {"independent", "supplier", "later"},
        )
        for stop in (
            UsageLimits(request_limit=10, tool_calls_limit=0),
            UsageLimits(request_limit=10),
        ):
            expired = TaskGraph(
                execute,
                storage,
                RunUsage(),
                stop,
                deadline=0.0 if stop.tool_calls_limit is None else None,
            )
            with self.assertRaises(ValueError):
                await expired.investigate((question("exhausted"),), workers)
        self.assertNotIn("exhausted", attempts)
        # Framework charges the sequential tool and subsequent calls on return.
        constrained = TaskGraph(
            execute,
            storage,
            RunUsage(),
            UsageLimits(
                request_limit=10, tool_calls_limit=2, cost_limit=Decimal("1")
            ),
        )
        with self.assertRaises(ValueError):
            await constrained.investigate(
                (question("exhausted"),), workers, coordinator_calls=2
            )
        self.assertNotIn("exhausted", attempts)
        self.assertEqual(constrained.held_tools, 0)
        await constrained.investigate(
            (question("new"),), workers, coordinator_calls=1
        )
        self.assertEqual(constrained.held_tools, 0)
        self.assertEqual(constrained.usage.tool_calls, 1)

    async def test_questions_reopen_without_sibling_grants_or_duplicate_spend(
        self,
    ) -> None:
        from galadril_scribe.workflows import Question

        state: dict[str, JsonValue] = {}
        seen: dict[str, tuple[str, ...]] = {}

        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            if value is not None:
                state[key] = value
            return state.get(key)

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            seen[spec.id] = tuple(row.id for row in inputs)
            await asyncio.sleep(0)
            usage.requests += 1
            return "checked " + spec.id

        graph = TaskGraph(
            execute,
            storage,
            RunUsage(),
            UsageLimits(request_limit=16, total_tokens_limit=100000),
            concurrency=2,
        )
        workers = {"review": ("test.skill",)}

        def ask(
            key: str,
            *,
            after: tuple[str, ...] = (),
            parent: str | None = None,
            reopen: str | None = None,
        ) -> Question:
            return Question(
                id=key,
                worker="review",
                objective="Resolve the discrepancy",
                criterion="Compare primary records",
                depends_on=after,
                parent=parent,
                reopens=reopen,
                request_budget=2,
            )

        for invalid in (
            (ask("a", after=("b",)), ask("b", after=("a",))),
            (ask("a", parent="missing"),),
        ):
            with self.assertRaises(ValueError):
                await graph.investigate(invalid, workers)
        self.assertFalse(seen)
        first = (ask("checks", parent="sample"), ask("sample"), ask("second"))
        await graph.investigate(first, workers)
        self.assertEqual(seen["checks"], ())
        revised = ask("again", after=("second",), reopen="sample")
        await graph.investigate((revised,), workers)
        self.assertEqual(seen["again"], ())
        await graph.investigate((revised,), workers)
        self.assertEqual(graph.usage.requests, 4)
        self.assertEqual(graph.current_results().keys(), {"second", "again"})

        def resume() -> TaskGraph:
            return TaskGraph(
                execute,
                storage,
                RunUsage(requests=4),
                UsageLimits(request_limit=16),
                prior_consumption=graph.consumption(),
            )

        keys = graph.question_ids()
        restored = resume()
        await restored.restore_questions(keys, workers)
        self.assertEqual(restored.current_results(), graph.current_results())
        self.assertEqual(restored.usage.requests, 4)
        await restored.investigate((ask("extra", parent="again"),), workers)
        self.assertEqual(restored.usage.requests, 5)
        with self.assertRaises(ValueError):
            await restored.investigate(
                (ask("stale", parent="checks"),), workers
            )
        with self.assertRaises(ValueError):
            await resume().restore_questions(
                keys, {"review": ("changed.skill",)}
            )
        with self.assertRaises(ValueError):
            await resume().restore_questions((*keys, "unknown"), workers)
        self.assertNotIn("unknown", seen)

        with self.assertRaises(ValueError):
            await graph.investigate((ask("branch", reopen="sample"),), workers)
        with self.assertRaises(ValueError):
            await graph.investigate((ask("wrong", after=("checks",)),), workers)

    async def test_parallel_workflow_children_reserve_one_generation_web_budget(
        self,
    ) -> None:
        from collections.abc import AsyncIterator

        import httpx
        from galadril_pipeline.capabilities import Capability
        from galadril_scribe.builtin import SecretPolicy
        from galadril_scribe.contracts import ModelConfig, RunRequest, Settings
        from galadril_scribe.media import StorageMedia
        from galadril_scribe.runtime import web_search
        from galadril_scribe.teams import WorkflowSkill
        from galadril_scribe.workflow_execution import WorkflowExecutor
        from pydantic import SecretStr
        from pydantic_ai.messages import (
            ModelMessage,
            ModelResponse,
            TextPart,
            ToolCallPart,
            ToolReturnPart,
        )
        from pydantic_ai.models.function import (
            AgentInfo,
            DeltaToolCall,
            FunctionModel,
        )
        from scribe_fixture_runtime import FixtureRuntime as Runtime

        entered = asyncio.Event()
        release = asyncio.Event()
        dispatched: list[tuple[str, int]] = []

        async def progress(_operation: str) -> None:
            entered.set()
            await release.wait()

        async def search(query: str, limit: int) -> str:
            dispatched.append((query, limit))
            return "public evidence"

        async def emit(_activity: str) -> None:
            return None

        async def storage(_key: str, _value: JsonValue | None) -> JsonValue:
            return None

        def responder(
            messages: list[ModelMessage], _info: AgentInfo
        ) -> ModelResponse:
            for message in messages:
                for part in message.parts:
                    if isinstance(part, ToolReturnPart):
                        return ModelResponse(
                            parts=[TextPart(part.model_response_str())]
                        )
            query = "first" if "Research first" in str(messages) else "second"
            return ModelResponse(
                parts=[ToolCallPart("web_search", {"query": query})]
            )

        async def response_stream(
            messages: list[ModelMessage], info: AgentInfo
        ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
            for part in responder(messages, info).parts:
                if isinstance(part, TextPart):
                    yield part.content
                elif isinstance(part, ToolCallPart):
                    yield {
                        0: DeltaToolCall(
                            name=part.tool_name,
                            json_args=part.args_as_json_str(),
                        )
                    }

        skill = WorkflowSkill(
            capability=Capability.model_validate(
                {
                    "id": "user.skill.web-research",
                    "origin": "user",
                    "kind": "skill",
                    "targets": ["scribe"],
                    "name": "Research",
                    "description": "Research sources",
                    "parameters_schema": {"type": "object"},
                }
            ),
            instructions="Review public evidence.",
        )
        selected = RunRequest(prompt="Research", capability=SecretStr("a" * 64))
        configured = Settings(
            gateway_tools_url="http://gateway/tools",
            models={
                "local": ModelConfig(model="local", base_url="http://model/v1")
            },
            default_model="local",
        )
        model = FunctionModel(responder, stream_function=response_stream)
        async with httpx.AsyncClient() as client:
            runtime = Runtime(configured, client, model=model, skills=(skill,))
            parent = Dependencies(
                client,
                configured.gateway_tools_url,
                selected.capability.get_secret_value(),
                None,
                StorageMedia(client),
                public_search=search,
                web_budget=WebSearchBudget(2),
                web_enabled=True,
                progress=progress,
            )
            executor = WorkflowExecutor(
                parent=parent,
                request=selected,
                workflow=WorkflowToolset(
                    instructions="Research public sources.",
                    skill_ids=(skill.capability.id,),
                    research_factory=MediatedToolset,
                ),
                teams=runtime.teams,
                catalog=runtime.capabilities,
                agent=runtime.sealed_agent,
                model=model,
                model_settings={},
                base_tools=FunctionToolset[Dependencies](tools=[web_search]),
                policy=SecretPolicy(()),
                emit=emit,
                storage=storage,
                team_id="research",
            )

            async def run(id: str) -> str:
                return await executor(
                    TaskSpec(
                        id=id,
                        prompt=f"Research {id}",
                        skill_ids=(skill.capability.id,),
                    ),
                    (),
                    UsageLimits(request_limit=4),
                    RunUsage(),
                )

            async with asyncio.timeout(3), asyncio.TaskGroup() as group:
                first = group.create_task(run("first"))
                await entered.wait()
                second = group.create_task(run("second"))
                await asyncio.sleep(0)
                release.set()

        self.assertEqual(first.result(), "public evidence")
        self.assertIn("budget exhausted", second.result())
        self.assertEqual(dispatched, [("first", 2)])

    async def test_independent_single_and_distributed_inquiries_under_the_same_limits(
        self,
    ) -> None:
        """Exercise actual Scribe agent execution under a deterministic, unbilled provider."""
        await self.compare_inquiries(None)

    async def compare_inquiries(self, key: SecretStr | None) -> None:
        """Only the explicit live command can inject a provider credential."""
        import httpx
        from galadril_pipeline.capabilities import Capability
        from galadril_scribe.builtin import SecretPolicy
        from galadril_scribe.contracts import ModelConfig, RunRequest, Settings
        from galadril_scribe.media import StorageMedia
        from galadril_scribe.teams import WorkflowSkill
        from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
        from pydantic_ai.models.function import AgentInfo, FunctionModel
        from scribe_fixture_runtime import FixtureRuntime as Runtime

        async def emit(_activity: str) -> None:
            return None

        async def storage(_key: str, _value: JsonValue | None) -> JsonValue:
            return None

        def respond(
            messages: list[ModelMessage], info: AgentInfo
        ) -> ModelResponse:
            self.assertNotIn("sibling_secret", str(messages))
            ids = [
                key
                for key in ("record-a", "record-b", "record-c", "record-d")
                if key in str(messages)
            ]
            return ModelResponse(parts=[TextPart(" ".join(ids))])

        skill = WorkflowSkill(
            capability=Capability.model_validate(
                {
                    "id": "user.skill.record",
                    "origin": "user",
                    "kind": "skill",
                    "targets": ["scribe"],
                    "name": "Record review",
                    "description": "Compare evidence",
                    "parameters_schema": {"type": "object"},
                }
            ),
            instructions="Apply only the supplied fictional rule. Follow the completion criterion."
            if key
            else "Return supporting records.",
        )
        from collections.abc import AsyncIterator

        from pydantic_ai.models.function import DeltaToolCall

        async def stream(
            messages: list[ModelMessage], info: AgentInfo
        ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
            for part in respond(messages, info).parts:
                if isinstance(part, TextPart):
                    yield part.content

        model = None if key else FunctionModel(respond, stream_function=stream)
        settings = Settings(
            gateway_tools_url="http://gateway/tools",
            models={
                "local": ModelConfig(
                    provider="openai",
                    model="gpt-5.4-mini",
                    api_key=key,
                    reasoning_efforts=("medium",),
                    default_reasoning_effort="medium",
                )
            }
            if key
            else {
                "local": ModelConfig(model="local", base_url="http://model/v1")
            },
            default_model="local",
        )
        request = RunRequest(
            prompt="sibling_secret", capability=SecretStr("b" * 64)
        )
        async with httpx.AsyncClient(timeout=45, trust_env=False) as client:
            runtime = Runtime(settings, client, model=model, skills=(skill,))
            workers: dict[str, tuple[str, ...]] = {
                role: (skill.capability.id,)
                for role in ("check", "facts", "review")
            }
            executor = WorkflowExecutor(
                parent=Dependencies(
                    client,
                    settings.gateway_tools_url,
                    request.capability.get_secret_value(),
                    None,
                    StorageMedia(client),
                ),
                request=request,
                workflow=WorkflowToolset(
                    instructions="Find evidence",
                    skill_ids=workers["check"],
                    workers=workers,
                    research_factory=MediatedToolset,
                ),
                teams=runtime.teams,
                catalog=runtime.capabilities,
                agent=runtime.sealed_agent,
                model=runtime.models["local"],
                model_settings=runtime.select_model_options("local")[1]
                if key
                else {},
                base_tools=FunctionToolset[Dependencies](),
                policy=SecretPolicy((key.get_secret_value(),) if key else ()),
                emit=emit,
                storage=storage,
                team_id="review",
            )
            if key:
                async with asyncio.timeout(160):
                    await _pair(executor, workers, storage)
                return
            for topic, ids in (
                ("permit", ("record-a", "record-b")),
                ("benefit", ("record-c", "record-d")),
            ):
                for distributed in (False, True):
                    usage = RunUsage()
                    limits = UsageLimits(
                        request_limit=8, total_tokens_limit=32000
                    )
                    graph = TaskGraph(executor, storage, usage, limits)
                    inputs = ids if distributed else (" ".join(ids),)
                    tasks = tuple(
                        Question(
                            id=f"{topic}-{i}",
                            objective=key,
                            criterion="Identify the record",
                            worker="check",
                            request_budget=2,
                        )
                        for i, key in enumerate(inputs)
                    )
                    result = await graph.investigate(tasks, workers)
                    self.assertEqual(
                        {key for row in result for key in row.content.split()},
                        set(ids),
                    )
                    self.assertEqual(usage.requests, len(inputs))
                    self.assertLessEqual(usage.total_tokens, 32000)

    def test_workflow_policy_preserves_framework_instruction_registration(
        self,
    ) -> None:
        workflow = WorkflowToolset(
            instructions="Review only the selected evidence.",
            skill_ids=(),
            research_factory=MediatedToolset,
        )

        @workflow.instructions
        def instruction() -> str:
            return "Use the scoped test context."

        self.assertEqual(instruction(), "Use the scoped test context.")
        self.assertEqual(
            workflow.workflow_instructions, "Review only the selected evidence."
        )

    async def test_parallel_source_reviews_are_not_starved_by_a_large_request_ceiling(
        self,
    ) -> None:
        usage = RunUsage()
        ready = asyncio.Event()
        admitted = 0
        reservations: list[int] = []

        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            return None

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            child: RunUsage,
        ) -> str:
            nonlocal admitted
            self.assertIsNotNone(limits.total_tokens_limit)
            reservations.append(limits.total_tokens_limit or 0)
            admitted += 1
            if admitted == 4:
                ready.set()
            await ready.wait()
            child.requests += 4
            child.input_tokens += 100000
            limits.check_tokens(child)
            return "Exact primary source reviewed"

        graph = TaskGraph(
            execute,
            storage,
            usage,
            UsageLimits(request_limit=4096, total_tokens_limit=8000000),
            concurrency=4,
        )
        results = await graph.run_many(
            tuple(
                TaskSpec(
                    id=f"review-{i}",
                    skill_ids=("fixture.skill.norms",),
                    request_budget=32,
                )
                for i in range(4)
            )
        )
        self.assertEqual(len(results), 4)
        self.assertEqual(usage.input_tokens, 400000)
        self.assertLessEqual(sum(reservations), 8000000)
        self.assertEqual(graph.held_tokens, 0)

    async def test_zero_remaining_cost_and_tokens_stop_before_model_access(
        self,
    ) -> None:
        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            return None

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            self.fail("Exhausted consumption must not call a model")

        for limits, usage in (
            (
                UsageLimits(request_limit=20, cost_limit=Decimal("0.5")),
                RunUsage(cost=Decimal("0.5")),
            ),
            (
                UsageLimits(request_limit=20, total_tokens_limit=100),
                RunUsage(input_tokens=100),
            ),
        ):
            graph = TaskGraph(execute, storage, usage, limits)
            with self.assertRaisesRegex(ValueError, "consumption"):
                await graph.run(
                    TaskSpec(id="bounded", skill_ids=("fixture.skill.norms",))
                )

    async def test_exact_artifact_pages_never_read_sibling_reports(
        self,
    ) -> None:
        reader = ArtifactReader(
            (
                TaskResult(
                    id="draft",
                    content="a" * 8192 + "EXACT_END",
                    output_kind="draft",
                ),
            )
        )
        first = await reader.read_task_source("draft")
        excerpt = first["text"]
        if not isinstance(excerpt, str):
            self.fail("Missing authorized excerpt")
        self.assertEqual(len(excerpt), 8192)
        self.assertEqual(first["next_offset"], 8192)
        last = await reader.read_task_source("draft", 8192)
        self.assertEqual(last["text"], "EXACT_END")
        self.assertIsNone(last["next_offset"])
        for task, offset in (("private", 0), ("draft", -1), ("draft", 99999)):
            self.assertEqual(
                await reader.read_task_source(task, offset),
                {"status": "unavailable"},
            )

    async def test_dependency_order_does_not_implicitly_disclose_its_report(
        self,
    ) -> None:
        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            return None

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            if spec.id == "child":
                self.assertEqual(inputs, ())
                return "Independent"
            return "INTERNAL_UPSTREAM"

        graph = TaskGraph(
            execute, storage, RunUsage(), UsageLimits(request_limit=100)
        )
        task = TaskSpec(
            id="child",
            skill_ids=("fixture.skill.norms",),
            prompt="Scoped",
            depends_on=("parent",),
        )
        with self.assertRaisesRegex(ValueError, "dependencies"):
            await graph.run(task)
        await graph.run(
            TaskSpec(
                id="parent",
                skill_ids=("fixture.skill.norms",),
                prompt="Private",
            )
        )
        self.assertEqual((await graph.run(task)).content, "Independent")

    async def test_batch_recovers_slow_checkpoint_before_reserving(
        self,
    ) -> None:
        stored: dict[str, JsonValue] = {}
        reads_started, release = asyncio.Event(), asyncio.Event()
        reservations: list[int] = []

        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            if value is not None:
                stored[key] = value
            elif key == "native:task:saved" and key in stored:
                reads_started.set()
                await release.wait()
            return stored.get(key)

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            if spec.id == "pending" and not reservations:
                raise RuntimeError("Interrupted before request")
            usage.requests += limits.request_limit or 0
            reservations.append(usage.requests)
            return "Done"

        saved = TaskSpec(
            id="saved", skill_ids=("fixture.skill.norms",), request_budget=4
        )
        pending = TaskSpec(
            id="pending", skill_ids=saved.skill_ids, request_budget=4
        )
        limits = UsageLimits(request_limit=7)
        first = TaskGraph(execute, storage, RunUsage(), limits)
        with self.assertRaisesRegex(RuntimeError, "Interrupted before request"):
            await first.run(pending)
        await first.run(saved)
        resumed = TaskGraph(execute, storage, RunUsage(), limits)
        async with asyncio.timeout(3):
            batch = asyncio.create_task(resumed.run_many((pending, saved)))
            await reads_started.wait()
            await asyncio.sleep(0)
            before_release = reservations.copy()
            release.set()
            results = await batch
        self.assertEqual(before_release, [4])
        self.assertEqual(reservations, [4, 1])
        self.assertEqual(resumed.usage.requests, 5)
        self.assertEqual(
            tuple(result.id for result in results), ("pending", "saved")
        )

    async def test_resume_charges_work_after_the_last_coordinator_checkpoint(
        self,
    ) -> None:
        stored: dict[str, JsonValue] = {}

        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            if value is not None:
                stored[key] = value
            return stored.get(key)

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            usage.requests += 2
            return "Done"

        first = TaskGraph(
            execute, storage, RunUsage(), UsageLimits(request_limit=20)
        )
        task = TaskSpec(
            id="saved", skill_ids=("fixture.skill.norms",), prompt="Q"
        )
        await first.run(task)
        legacy_digest = hashlib.sha256(
            (task.model_dump_json(exclude={"question"}) + "\0").encode()
        ).hexdigest()
        self.assertIn(legacy_digest, str(stored["native:task:saved"]))
        usage = RunUsage(requests=1)
        resumed = TaskGraph(
            execute, storage, usage, UsageLimits(request_limit=20)
        )
        await resumed.run(task)
        self.assertEqual(usage.requests, 3)
        checkpoint = resumed.consumption()
        usage_after_checkpoint = RunUsage(requests=3)
        again = TaskGraph(
            execute,
            storage,
            usage_after_checkpoint,
            UsageLimits(request_limit=20),
            prior_consumption=checkpoint,
        )
        await again.run(task)
        self.assertEqual(usage_after_checkpoint.requests, 3)

    async def test_more_than_eight_tasks_are_bounded_and_resumed(self) -> None:
        stored: dict[str, JsonValue] = {}
        active = 0
        peak = 0
        calls = 0

        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            if value is not None:
                stored[key] = value
            return stored.get(key)

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            nonlocal active, peak, calls
            calls += 1
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0)
            usage.requests += 1
            active -= 1
            return spec.prompt

        graph = TaskGraph(
            execute,
            storage,
            RunUsage(),
            UsageLimits(request_limit=100),
            concurrency=3,
        )
        tasks = tuple(
            TaskSpec(
                id=f"ground-{i}",
                skill_ids=("fixture.skill.norms",),
                prompt=f"Question {i}",
            )
            for i in range(12)
        )
        await asyncio.gather(*(graph.run(task) for task in tasks))
        self.assertEqual(calls, 12)
        self.assertLessEqual(peak, 3)
        resumed = TaskGraph(
            execute,
            storage,
            RunUsage(),
            UsageLimits(request_limit=100),
            concurrency=3,
        )
        await resumed.run(tasks[0])
        self.assertEqual(calls, 12)
        with self.assertRaisesRegex(ValueError, "changed"):
            await resumed.run(
                tasks[0].model_copy(update={"prompt": "Another question"})
            )

    async def test_sealed_task_rejects_internal_reports_and_free_text(
        self,
    ) -> None:
        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            return None

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            return "internal strategy"

        graph = TaskGraph(
            execute, storage, RunUsage(), UsageLimits(request_limit=100)
        )
        await graph.run(
            TaskSpec(
                id="internal",
                skill_ids=("fixture.skill.norms",),
                prompt="Private",
            )
        )
        with self.assertRaisesRegex(ValueError, "draft"):
            await graph.run(
                TaskSpec(
                    id="review",
                    skill_ids=("fixture.skill.defense",),
                    input_ids=("internal",),
                    sealed=True,
                )
            )
        with self.assertRaises(ValueError):
            TaskSpec(
                id="leak",
                skill_ids=("fixture.skill.defense",),
                prompt="strategy",
                input_ids=("draft",),
                sealed=True,
            )

    async def test_interruption_can_replay_research_but_never_reuse_changed_scope(
        self,
    ) -> None:
        stored: dict[str, JsonValue] = {}
        attempts = 0

        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            if value is not None:
                stored[key] = value
            return stored.get(key)

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            nonlocal attempts
            attempts += 1
            usage.requests += 1
            if attempts == 1:
                raise asyncio.CancelledError
            return "Recovered"

        task = TaskSpec(
            id="search", skill_ids=("fixture.skill.norms",), prompt="Scope"
        )
        graph = TaskGraph(
            execute, storage, RunUsage(), UsageLimits(request_limit=100)
        )
        with self.assertRaises(asyncio.CancelledError):
            await graph.run(task)
        resumed = TaskGraph(
            execute, storage, RunUsage(), UsageLimits(request_limit=100)
        )
        self.assertEqual((await resumed.run(task)).content, "Recovered")
        self.assertEqual(attempts, 2)

    async def test_request_budget_is_reserved_before_parallel_calls(
        self,
    ) -> None:
        async def storage(key: str, value: JsonValue | None) -> JsonValue:
            return None

        async def execute(
            spec: TaskSpec,
            inputs: tuple[TaskResult, ...],
            limits: UsageLimits,
            usage: RunUsage,
        ) -> str:
            await asyncio.sleep(0)
            usage.requests += 1
            return "Done"

        usage = RunUsage()
        graph = TaskGraph(
            execute,
            storage,
            usage,
            UsageLimits(request_limit=3),
            concurrency=3,
            coordinator_reserve=1,
        )
        outcomes = await asyncio.gather(
            *(
                graph.run(
                    TaskSpec(
                        id=f"n{i}",
                        skill_ids=("fixture.skill.norms",),
                        prompt="Q",
                    )
                )
                for i in range(3)
            ),
            return_exceptions=True,
        )
        self.assertTrue(any(isinstance(item, ValueError) for item in outcomes))
        self.assertLessEqual(usage.requests, 2)


if __name__ == "__main__":
    if sys.argv[1:] == ["--live-pair"]:
        try:
            asyncio.run(
                WorkflowTest().compare_inquiries(
                    SecretStr(sys.stdin.read(4097).strip())
                )
            )
        except Exception as error:
            print("PAIR failed", type(error).__name__)
            raise SystemExit(1) from None
    else:
        unittest.main()
