"""Contract examples before any network observation."""

import unittest

from science.causal_memory.direction import reviews


class DirectionTest(unittest.TestCase):
    """Preserve different objectives and the option to abstain."""

    def test_middle_versus_first_edge_in_a_path(self) -> None:
        plans = reviews(4, (10244, 10496, 16768, 24832))
        baseline = plans[0]
        self.assertEqual(baseline.pin, -1)
        self.assertEqual(baseline.state, "open")
        self.assertEqual(baseline.old, (11,))
        self.assertEqual(baseline.new, (2,))
        self.assertEqual(len(plans), 7)
        self.assertEqual(baseline.answers[0].forward, "adjustable")
        self.assertEqual(baseline.answers[0].reverse, "refusal")
        prior = next(p for p in plans if p.pin == 2)
        self.assertEqual(prior.state, "adjustable")
        self.assertEqual(prior.new, ())
        self.assertFalse(prior.sensitive_guarantee)

    def test_all_graphs_have_to_be_present(self) -> None:
        with self.assertRaises(ValueError):
            reviews(3, (96, 132))

    def test_no_query_for_a_collider(self) -> None:
        plans = reviews(3, (36,))
        self.assertEqual(len(plans), 1)
        plan = plans[0]
        self.assertEqual((plan.state, plan.new, plan.old), ("refusal", (), ()))


if __name__ == "__main__":
    unittest.main()
