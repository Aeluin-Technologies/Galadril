"""Five-node witness transport and exact marginal regression boundaries."""

import unittest
from struct import unpack

from science.amarth_inference import finite
from science.amarth_inference.audit import orders


class OrdersTest(unittest.TestCase):
    def test_isolates_bows_and_hidden_edges(self) -> None:
        self.assertEqual(orders.edges(0), ([], []))
        self.assertEqual(
            orders.edges(1023),
            (
                [
                    ("B", "X"),
                    ("C", "X"),
                    ("D", "X"),
                    ("B", "Y"),
                    ("C", "Y"),
                    ("D", "Y"),
                    ("X", "Y"),
                ],
                [("B", "D"), ("C", "D"), ("X", "Y")],
            ),
        )

    def test_fixing_steps_never_reordered(self) -> None:
        trace = ((("D", "B"), ("Y", "X", "C")), (("Y",), ("X", "B", "C", "D")))
        self.assertEqual(
            orders.frame(True, trace),
            bytes([2, 2, 2, 0, 4, 3, 1, 1, 4, 3, 0, 1, 2]),
        )
        # OneLineID may leave a partial trace when a later district fails.
        self.assertEqual(orders.frame(False, trace), bytes([0]))

    def test_invalid_success_cannot_turn_into_refusal(self) -> None:
        for trace in (
            (),
            ((("Y",), ("B", "C", "D")),),
            ((("Y",), ("B", "C", "D", "D")),),
            ((("Z",), ("B", "C", "D", "X")),),
            (((), ("B", "C", "D", "X", "Y")),),
        ):
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                orders.frame(True, trace)

    def test_marginal_law_and_denominator(self) -> None:
        panel = list(finite.marginals())
        self.assertEqual(len(panel), 1024)
        self.assertEqual(sum(q.values is None for _, q in panel), 256)
        for mask, (table, question) in enumerate(panel):
            self.assertEqual(question.key, f"{mask}:2:1:all")
            self.assertTrue(question.primary)
            self.assertGreater(min(unpack("<32H", table)), 0)


if __name__ == "__main__":
    unittest.main()
