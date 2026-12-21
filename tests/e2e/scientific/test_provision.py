"""Approval provenance checks for the ephemeral two-tenant fixture."""

import unittest
from dataclasses import replace

from science.models import author
from science.models.publication import Review

from scientific.provision import FixtureReview


class ApprovalTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_exact_authorized_source_and_order(self) -> None:
        for tenant, dataset, model in (
            ("debug_tenant", "causrca", "science_machine"),
            ("isolated_e2e_tenant", "rivers", "science_river"),
        ):
            draft = author(
                dataset,
                tenant,
                model=model,
                artifact_path="/models/v1",
                operational=True,
            )
            gate = FixtureReview(tenant)
            start = Review(tenant, draft, "save", None)
            self.assertFalse(await gate(replace(start, tenant="someone_else")))
            self.assertFalse(await gate(replace(start, action="deploy")))
            self.assertFalse(
                await gate(
                    replace(start, draft=replace(draft, definition="{}"))
                )
            )
            self.assertTrue(await gate(start))
            self.assertFalse(await gate(start))
            for action in (
                "activate",
                "create",
                "bind.infer",
                "bind.resolve",
                "bind.sink",
                "bind.discover",
                "approve",
                "publish",
                "deploy",
            ):
                self.assertTrue(
                    await gate(
                        Review(
                            tenant,
                            draft,
                            action,
                            None if action == "create" else "a" * 40,
                        )
                    )
                )
            self.assertFalse(await gate(start))


if __name__ == "__main__":
    unittest.main()
