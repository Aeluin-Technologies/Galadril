"""Verify text-only task delegation over the Registry and Gateway wire contracts."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import httpx
from galadril_scribe.contracts import (
    Attachment,
    GenerationRequest,
    ModelConfig,
    Settings,
)
from galadril_scribe.model_gateway import RetrievalPort, model_tenant
from galadril_scribe.registry_generation import RegistryGeneration
from galadril_scribe.registry_workflow import registry_workflow
from galadril_scribe.runtime import Runtime
from galadril_scribe.teams import (
    AgentDefinition,
    TeamDefinition,
    TeamRegistry,
    WorkflowSkill,
)
from galadril_scribe.workflows import TaskSpec
from pydantic import JsonValue, SecretStr, TypeAdapter

_OBJECT = TypeAdapter(dict[str, JsonValue])
_SKILL = "environmental_observatory.skill."


class RegistryWorkflowTest(unittest.IsolatedAsyncioTestCase):
    def test_research_ceiling_preserves_chat_and_explicit_operator_caps(
        self,
    ) -> None:
        self.assertEqual(self.settings.max_output_tokens, 4096)
        self.assertEqual(self.settings.research_output_limit, 12288)
        self.assertEqual(
            self.settings.model_copy(
                update={"max_output_tokens": 2048}
            ).research_output_limit,
            2048,
        )
        self.assertEqual(
            self.settings.model_copy(
                update={"research_output_tokens": 24576}
            ).research_output_limit,
            24576,
        )

    async def test_report_state_uses_gateway_serialized_byte_limit(
        self,
    ) -> None:
        storage = self.runtime.generation_state(self.request)
        key = "public_report:" + "d" * 64
        report: dict[str, JsonValue] = {"content": "é" * 786425}
        self.assertIs(await storage(key, report), True)
        self.assertEqual(await storage(key, None), report)
        with self.assertRaisesRegex(ValueError, "Gateway limit"):
            await storage(key, {"content": "é" * 786425 + "x"})
        self.assertEqual(await storage(key, None), report)

    async def asyncSetUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        key = Path(directory.name) / "key"
        key.write_bytes(b"a" * 32)
        self.storage: dict[str, JsonValue] = {}
        self.denied = False
        self.tamper = False
        self.turns: list[bytes] = []
        self.receipts: dict[str, JsonValue] = {}
        self.model = RegistryGeneration(
            RetrievalPort(
                "http://gateway", key, httpx.MockTransport(self._broker)
            )
        )
        self.client = httpx.AsyncClient(
            transport=httpx.MockTransport(self._gateway)
        )
        self.addAsyncCleanup(self.client.aclose)
        self.settings = Settings(
            gateway_tools_url="http://gateway/internal/chat/tools",
            models={
                "registry": ModelConfig(
                    provider="registry", model="scribe.generation"
                )
            },
            default_model="registry",
        )
        self.runtime = Runtime(self.settings, self.client, model=self.model)
        self.request = GenerationRequest(
            id="b" * 32,
            prompt="Independent analysis",
            capability=SecretStr("c" * 64),
            execution_mode="research",
            execution_context="environmental_observatory.observations",
            tool_ids=(
                "environmental_observatory.algorithm.report",
                "environmental_observatory.mcp.research",
            ),
            team=TeamDefinition(
                id="user.team.survey",
                name="survey",
                agents=(
                    AgentDefinition(
                        id="observer",
                        mission="CONFIDENTIAL_COORDINATION",
                        skill_ids=(_SKILL + "record",),
                    ),
                ),
            ),
        )
        self.record = TaskSpec(
            id="measurement",
            skill_ids=(_SKILL + "record",),
            prompt="Check the scale",
        )
        self.draft = TaskSpec(
            id="release",
            skill_ids=(_SKILL + "writer",),
            input_ids=("measurement",),
            output_kind="draft",
        )
        self.review = TaskSpec(
            id="review",
            skill_ids=(_SKILL + "reviewer",),
            input_ids=("release",),
            sealed=True,
        )

    def _gateway(self, request: httpx.Request) -> httpx.Response:
        self.assertEqual(request.headers["authorization"], "Bearer " + "c" * 64)
        self.assertEqual(request.url.path, "/internal/chat/tools")
        if self.denied:
            return httpx.Response(403, text="PRIVATE_GATEWAY_ERROR")
        body = _OBJECT.validate_json(request.content)
        self.assertEqual(body["operation"], "agent_state")
        key = body["key"]
        if not isinstance(key, str):
            self.fail("Invalid storage key")
        if body["value"] is None:
            result = self.storage.get(key)
            return (
                httpx.Response(200, json=result)
                if result is not None
                else httpx.Response(200, content="null")
            )
        self.storage[key] = body["value"]
        return httpx.Response(200, json=True)

    def _broker(self, request: httpx.Request) -> httpx.Response:
        self.assertEqual(
            request.headers["authorization"], "Bearer " + (b"a" * 32).hex()
        )
        body = _OBJECT.validate_json(request.content)
        self.assertEqual(body["tenant"], "tenant_a")
        self.assertEqual(body["slot"], "scribe.generation")
        self.assertEqual(body["capability"], "generation")
        if request.url.path == "/internal/models/resolve":
            self.assertNotIn("input", body)
            self.receipts = {
                "tenant": "tenant_a",
                "slot": "scribe.generation",
                "capability": "generation",
                "model": "gen",
                "adapter": "openai",
                "deployment": "api",
                "revision": "r1",
                "profile_revision": "a" * 32,
                "provider": "vendor",
                "remote_weights_unverified": True,
                "execution_id": str(uuid4()),
                "origin": "platform",
                "contract_sha256": "a" * 64,
            }
            return httpx.Response(
                200,
                json={
                    "execution": self.receipts,
                    "target": {"kind": "remote"},
                    "definition": {
                        "id": "gen",
                        "model": "gen",
                        "capabilities": ["generation"],
                        "modalities": ["text"],
                        "input_schema": "text",
                        "output_schema": "text",
                        "max_batch": 1,
                        "context": 131072,
                        "streaming": False,
                        "partition": "none",
                        "composition": "single",
                    },
                },
            )
        self.assertEqual(request.url.path, "/internal/models/execute")
        self.assertEqual(body["execution"], self.receipts)
        data = _OBJECT.validate_python(body["input"])
        self.assertEqual(set(data), {"messages", "temperature", "max_tokens"})
        self.assertEqual(data["max_tokens"], 12288)
        self.assertNotIn(b"c" * 64, request.content)
        self.assertNotIn(b"CONFIDENTIAL_COORDINATION", request.content)
        self.assertIn(b"No tools", request.content)
        self.turns.append(request.content)
        result = "PRIVATE_FINDING"
        if b"Writer survey notes" in request.content:
            self.assertIn(b"PRIVATE_FINDING", request.content)
            result = "RELEASED_DRAFT"
        elif b"Reviewer survey notes" in request.content:
            self.assertIn(b"RELEASED_DRAFT", request.content)
            self.assertNotIn(b"PRIVATE_FINDING", request.content)
            result = "Missing proof"
        receipt = (
            self.receipts | {"tenant": "other"}
            if self.tamper
            else self.receipts
        )
        return httpx.Response(
            200, json={"execution": receipt, "output": {"text": result}}
        )

    async def test_real_broker_contract_and_same_scope_recovery(self) -> None:
        with self.assertRaisesRegex(ValueError, "plain text"):
            self.runtime.select_model(self.request)
        with model_tenant("tenant_a"):
            for _ in range(2):
                async with registry_workflow(
                    self.runtime, self.request
                ) as graph:
                    await graph.run(self.record)
                    await graph.run(self.draft)
                    self.assertEqual(
                        (await graph.run(self.review)).content, "Missing proof"
                    )
                    self.assertEqual(graph.usage.requests, 3)
                with self.assertRaises(ValueError):
                    await graph.run(self.record)
        self.assertEqual(len(self.turns), 3)
        self.assertEqual(self.runtime.active, 0)

    async def test_long_skills_and_prompt_are_transmitted_without_truncation(
        self,
    ) -> None:
        skills = (_SKILL + "record", _SKILL + "search")
        self.runtime.teams = TeamRegistry(
            (),
            tuple(
                WorkflowSkill(
                    capability=capability,
                    instructions="Note de doctrine. " * 1500
                    + "END_"
                    + capability.id,
                )
                for capability in self.runtime.teams.capabilities
                if capability.id in skills
            ),
        )
        with model_tenant("tenant_a"):
            async with registry_workflow(self.runtime, self.request) as graph:
                self.assertTrue(graph.text_only)
                await graph.run(
                    TaskSpec(
                        id="long",
                        skill_ids=skills,
                        prompt="motif " * 2500 + "END_PROMPT",
                    )
                )
                self.assertGreater(graph.usage.input_tokens, 69000)
        self.assertEqual(len(self.turns), 1)
        for marker in (
            b"END_PROMPT",
            *[(f"END_{skill}").encode() for skill in skills],
        ):
            self.assertIn(marker, self.turns[0])

    async def test_forbidden_features_fail_before_dispatch(self) -> None:
        with model_tenant("tenant_a"):
            for update in (
                {"attachments": [Attachment(kind="text", text="PRIVATE")]},
                {"web_search": True},
                {"tool_ids": ("environmental_observatory.algorithm.report",)},
                {"execution_context": "alien"},
                {"library_enabled": True},
                {"team": None},
            ):
                with self.subTest(update=update), self.assertRaises(ValueError):
                    async with registry_workflow(
                        self.runtime, self.request.model_copy(update=update)
                    ) as graph:
                        await graph.run(self.record)
            async with registry_workflow(self.runtime, self.request) as graph:
                with self.assertRaises(ValueError):
                    await graph.run(
                        self.record.model_copy(update={"evidence": (0,)})
                    )
                with model_tenant("tenant_b"), self.assertRaises(ValueError):
                    await graph.run(self.record)
        self.assertEqual(self.turns, [])

    async def test_budget_and_unmetered_cost_fail_before_release(self) -> None:
        with model_tenant("tenant_a"):
            for limits in (
                {"research_token_limit": 8},
                {"research_cost_limit_usd": "1.00"},
            ):
                settings = Settings.model_validate(
                    self.settings.model_dump() | limits
                )
                runtime = Runtime(settings, self.client, model=self.model)
                with self.subTest(limits=limits), self.assertRaises(ValueError):
                    async with registry_workflow(
                        runtime, self.request
                    ) as graph:
                        await graph.run(self.record)
                self.assertEqual(runtime.active, 0)
        self.assertEqual(self.turns, [])

    async def test_authority_denial_and_wrong_receipt_are_terminal(
        self,
    ) -> None:
        with model_tenant("tenant_a"):
            self.denied = True
            with self.assertRaises(ValueError) as error:
                async with registry_workflow(
                    self.runtime, self.request
                ) as graph:
                    await graph.run(self.record)
            self.assertNotIn("PRIVATE_GATEWAY_ERROR", str(error.exception))
            self.assertEqual(self.turns, [])
            self.denied = False
            self.tamper = True
            async with registry_workflow(self.runtime, self.request) as graph:
                with self.assertRaises(ValueError):
                    await graph.run(self.record)
                self.assertEqual(graph.results, {})
                self.assertEqual(graph.usage.requests, 1)
        self.assertEqual(self.runtime.active, 0)


if __name__ == "__main__":
    unittest.main()
