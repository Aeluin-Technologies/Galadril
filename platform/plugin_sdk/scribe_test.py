"""Workflow contracts remain usable without importing the Scribe service."""

import sys
import unittest

from galadril_plugin_sdk.scribe import (
    MediatedToolset,
    TaskSpec,
    WorkflowToolset,
)


class WorkflowContractTest(unittest.TestCase):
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
