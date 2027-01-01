"""Private histogram contract examples with no river data."""

import unittest

from science.pilot.network import project


class NetworkTest(unittest.TestCase):
    """Retain ordered questions, non-simple sets and exact induced topology."""

    def test_path(self) -> None:
        report = project({0: (1,), 1: (2,), 2: (3,), 3: ()}, 3)
        self.assertEqual(report.groups, 2)
        self.assertEqual(report.histogram, {96: 2, 132: 2})
        self.assertEqual(report.questions, 4)
        self.assertEqual(report.nodes, 4)
        self.assertEqual(report.edges, 3)

    def test_induced_four_set_is_unique_with_both_label_orders(self) -> None:
        direct = project({0: (1,), 1: (2,), 2: (3,), 3: ()}, 4)
        relabeled = project({0: (2,), 2: (1,), 1: (3,), 3: ()}, 4)
        for report in (direct, relabeled):
            self.assertEqual((report.groups, report.questions), (1, 6))
            self.assertEqual(report.sets.total(), 1)
        self.assertIn(10244, direct.histogram)
        self.assertIn(16904, relabeled.histogram)
        self.assertNotEqual(direct.histogram, relabeled.histogram)

    def test_connected_sets_can_have_no_admissible_question(self) -> None:
        cycle = project({0: (1,), 1: (2,), 2: (0,)}, 3)
        self.assertEqual(cycle.cycles, 1)
        both = project({0: (1,), 1: (0, 2), 2: ()}, 3)
        self.assertEqual(both.non_simple, 1)
        clique = project({0: (1, 2), 1: (2,), 2: ()}, 3)
        self.assertEqual(clique.cliques, 1)
        self.assertFalse(clique.histogram)

    def test_repeated_successor_is_invalid(self) -> None:
        with self.assertRaises(ValueError):
            project({0: (1, 1), 1: (2,), 2: ()}, 3)


if __name__ == "__main__":
    unittest.main()
