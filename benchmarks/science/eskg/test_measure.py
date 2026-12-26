"""Synthetic regressions for the private LongMemEval evaluator."""

import unittest

from measure import History, Turn, metric, parse_rankings, payload


class Measurement(unittest.TestCase):
    """Grading must stay independent of model inputs."""

    def test_blind(self) -> None:
        """Only session text and query may enter the native payload."""
        record = History(
            question_id="hidden_abs",
            question_type="hidden",
            question="ask",
            question_date="hidden",
            answer="hidden",
            answer_session_ids=["hidden"],
            haystack_dates=["hidden"],
            haystack_session_ids=["hidden"],
            haystack_sessions=[
                [Turn(role="user", content="some\ntext", has_answer=True)]
            ],
        )
        self.assertEqual(payload(record), b"1\nsome text\nask\n")

    def test_invalid(self) -> None:
        """Malformed worker output must invalidate the measurement."""
        for data in [
            b"0\n" * 4,
            b"0 0\n" * 5,
            b"1\n" * 5,
            b"-1\n" * 5,
            b"notanid\n" * 5,
        ]:
            with self.assertRaises(ValueError):
                parse_rankings(data, 1)

    def test_score(self) -> None:
        """Missing support remains in every relevant denominator."""
        self.assertEqual(metric([1, 0], {0, 2})[:3], (0.5, 0.0, 0.5))
        self.assertEqual(metric([], {0}), (0.0, 0.0, 0.0, 0.0))
        self.assertEqual(parse_rankings(b"", 1), [[] for _ in range(5)])


if __name__ == "__main__":
    unittest.main()
