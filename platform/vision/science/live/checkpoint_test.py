"""Check the replay probe before it can interpret Gateway decisions."""

import unittest
from dataclasses import replace
from hashlib import sha256
from uuid import UUID

from study_checkpoint import Handoff, LedgerRow


class CheckpointTest(unittest.TestCase):
    def setUp(self) -> None:
        self.handoff: Handoff = Handoff(
            "tenant",
            "pipeline",
            "revision",
            "causal",
            "raw:tenant/raw/a",
            "model::Observation",
            UUID(int=1),
            "lineage",
        )
        self.row: LedgerRow = LedgerRow(
            "tenant",
            "pipeline",
            "revision",
            "causal",
            UUID(int=1),
            '{"n":1.00}',
            "opaque-checkpoint",
        )

    def test_digest_commits_to_original_bytes_not_reserialized_json(
        self,
    ) -> None:
        request = self.handoff.restore(self.row)
        self.assertEqual(
            request["commandProofHash"], list(sha256(b"lineage").digest())
        )
        self.assertEqual(
            request["resultHash"], list(sha256(b'{"n":1.00}').digest())
        )
        self.assertEqual(request["checkpoint"], "opaque-checkpoint")
        self.assertNotIn("lineage", repr(self.handoff))
        self.assertNotIn("opaque-checkpoint", repr(self.row))

    def test_refuse_cross_scope_missing_or_oversized_ledger(self) -> None:
        for bad in (
            replace(self.row, tenant="other"),
            replace(self.row, pipeline="other"),
            replace(self.row, revision="other"),
            replace(self.row, step="other"),
            replace(self.row, command=UUID(int=2)),
            replace(self.row, wire=""),
            replace(self.row, checkpoint=""),
            replace(self.row, wire="ø" * 524289),
            replace(self.row, checkpoint="ø" * 32769),
        ):
            with self.assertRaises(ValueError):
                self.handoff.restore(bad)


if __name__ == "__main__":
    unittest.main()
