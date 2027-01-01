"""Workflow contracts remain usable without importing the Scribe service."""

import sys
import unittest

from galadril_plugin_sdk.scribe import (
    MediatedToolset,
    ModelConfig,
    Question,
    RegisteredModel,
    TaskResult,
    TaskSpec,
    TokenWindow,
    WorkflowToolset,
)
from pydantic_ai.models.test import TestModel


class WorkflowContractTest(unittest.TestCase):
    def test_character_budget_is_distinct_from_utf8_size(self) -> None:
        payload = "é" * 196608
        self.assertEqual(
            TaskResult(id="task", content=payload).content, payload
        )
        with self.assertRaises(ValueError):
            TaskResult(id="task", content=payload + "x")

    def test_extended_question_is_still_bounded_by_task_contract(self) -> None:
        issue = Question(
            id="q1",
            worker="worker",
            objective="Verify",
            criterion="Evidence",
            request_budget=48,
        )
        self.assertEqual(
            issue.bind({"worker": ("fixture.skill",)}).request_budget, 48
        )
        with self.assertRaises(ValueError):
            Question.model_validate(
                {**issue.model_dump(), "request_budget": 257}
            )

    def test_model_factory_without_host(self) -> None:
        model = TestModel(call_tools=[])
        config = ModelConfig(
            model="survey", base_url="https://fixture.invalid/v1"
        )
        self.assertIs(RegisteredModel(model, config).model, model)
        self.assertNotIn("galadril_scribe", sys.modules)
        with self.assertRaises(ValueError):
            ModelConfig(
                provider="openai",
                model="chat",
                base_url="https://fixture.invalid",
            )
        with self.assertRaises(ValueError):
            ModelConfig(provider="registry", model="unapproved")
        with self.assertRaises(ValueError):
            TokenWindow(output=2048, context=2048)

    def test_scoped_workflow_without_host(self) -> None:
        workflow = WorkflowToolset(
            instructions="Review",
            skill_ids=("sample.skill.check",),
            research_factory=MediatedToolset,
            workers={"review": ("sample.skill.check",)},
        )
        self.assertIn("investigate_questions", workflow.tools)
        self.assertNotIn("galadril_scribe", sys.modules)

    def test_reject_foreign_worker_and_sealed_prompt(self) -> None:
        with self.assertRaises(ValueError):
            WorkflowToolset(
                instructions="Review",
                skill_ids=("sample.skill.check",),
                research_factory=MediatedToolset,
                workers={"review": ("foreign.skill.check",)},
            )
        with self.assertRaises(ValueError):
            TaskSpec(
                id="review", skill_ids=("check",), prompt="hidden", sealed=True
            )


if __name__ == "__main__":
    unittest.main()
