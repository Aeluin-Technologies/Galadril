"""No labels are needed to seal either stage of a decision."""

import unittest

from science.causal_memory.transfer_score import plan, predict, score

_POLICY = b"".join(
    name + b"\t1/2\t1/10\t9/10\t0\t1/10\t1/10\t9/10\t9/10\t1/10\t9/10\t1\t1\n"
    for name in (
        b"flow\tsame",
        b"flow\topposite",
        b"flow\topen",
        b"lag\topen",
        b"lag\tunique",
    )
)
_CURRENT = b"0\t0\t1\tok\t1\n1\t1\t-1\tok\t1\n"
_HISTORY = b"0\t0\tok\t5\t1\t2\n1\t-1\tmissing\t1\t0\t0\n"
_TRUTH = b"0\t0\t0\n1\t1\t1\n"


class ScoringTest(unittest.TestCase):
    """Check mirror updates, payment on missing replies and seal binding."""

    def test_complement_and_abstention(self) -> None:
        plans = plan(_POLICY, _CURRENT)
        terminal = predict(plans, _HISTORY)
        result = score(plans, terminal, _HISTORY, _TRUTH)
        self.assertEqual(result.primary["gain"], 0.25)
        self.assertEqual(result.primary["interval"], [0.0, 0.5])
        self.assertEqual(result.primary["delete_one"], [0.0, 0.5])
        for name in ("lag-guard", "flow-guard"):
            row = result.arms[name]
            self.assertEqual(row["purchases"], 2)
            self.assertEqual(row["correct"], 1)
            self.assertEqual(row["abstain"], 1)
            self.assertEqual(row["priced_brier"], 0.27)

    def test_misalignment_or_mutated_decision_is_fatal(self) -> None:
        plans = plan(_POLICY, _CURRENT)
        terminal = predict(plans, _HISTORY)
        with self.assertRaises(ValueError):
            _ = plan(_POLICY, _CURRENT * 2)
        with self.assertRaises(ValueError):
            _ = predict(plans, b"")
        with self.assertRaises(ValueError):
            _ = score(plans, terminal + b" ", _HISTORY, _TRUTH)
        with self.assertRaises(ValueError):
            _ = score(plans, terminal, _HISTORY, _TRUTH * 2)

    def test_empty_cut_has_no_primary_estimate(self) -> None:
        plans = plan(_POLICY, b"")
        self.assertIsNone(
            score(plans, predict(plans, b""), b"", b"").primary["gain"]
        )


if __name__ == "__main__":
    _ = unittest.main()
