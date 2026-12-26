"""Private synthetic vectors for fixed-denominator evaluation."""

from itertools import combinations, product
from unittest import TestCase, main

from science.amarth_eval.scorer import (
    CalibrationRule,
    Disposition,
    Prediction,
    Reference,
    evaluate,
    lag_error,
    structure,
)
from science.contracts import Edge


class EvaluationTest(TestCase):
    def test_selective_calibration_requires_predeclared_coverage(self) -> None:
        rule = CalibrationRule(
            minimum_coverage=0.5, maximum_brier=0.25, maximum_risk=0.25
        )
        labels = {"a": Reference(True), "b": Reference(False)}
        abstain = Prediction(Disposition.ABSTAIN)
        yes = Prediction(Disposition.ALARM, probability=0.5)
        for other in (abstain, Prediction(Disposition.FAILED)):
            self.assertFalse(
                rule.accepts(evaluate(labels, {"a": other, "b": other}))
            )
            self.assertTrue(
                rule.accepts(evaluate(labels, {"a": yes, "b": other}))
            )
        for invalid in (
            Prediction(Disposition.CLEAR),
            Prediction(Disposition.ALARM, probability=0),
            Prediction(Disposition.CLEAR, probability=1),
            Prediction(Disposition.ALARM, probability=0.25),
        ):
            self.assertFalse(
                rule.accepts(evaluate(labels, {"a": yes, "b": invalid}))
            )
        with self.assertRaises(ValueError):
            CalibrationRule(0, 0, 0)

    def test_selective_rule_matches_exhaustive_integer_oracle(self) -> None:
        rule = CalibrationRule(0.5, 0.25, 0.5)
        actions = (
            Prediction(Disposition.FAILED),
            Prediction(Disposition.ABSTAIN),
            Prediction(Disposition.CLEAR),
            Prediction(Disposition.CLEAR, probability=0.25),
            Prediction(Disposition.ALARM, probability=0.75),
        )
        for bits in product((False, True), repeat=3):
            labels = {str(i): Reference(bit) for i, bit in enumerate(bits)}
            for choices in product(range(5), repeat=3):
                submitted = {str(i): actions[j] for i, j in enumerate(choices)}
                answers = sum(j >= 2 for j in choices)
                errors = sum(
                    (j == 4) != bit
                    for j, bit in zip(choices, bits, strict=True)
                    if j >= 2
                )
                # With probabilities 1/4 and 3/4, squared errors scaled by 16
                # are 1 for a correct answer and 9 for a wrong one.
                expected = (
                    answers >= 2
                    and 2 not in choices
                    and answers + 8 * errors <= 4 * answers
                    and 2 * errors <= answers
                )
                self.assertEqual(
                    rule.accepts(evaluate(labels, submitted)), expected
                )

    def test_scoring_key_changes_score_only(self) -> None:
        frozen = Prediction(Disposition.ALARM, ("a", "b", "c"), 0.75)
        sealed = {"unit": frozen}
        first = evaluate({"unit": Reference(True, ("c",))}, sealed)
        second = evaluate({"unit": Reference(False, ("a",))}, sealed)
        self.assertEqual((first.at1, first.at3), (0, 1))
        self.assertEqual(first.brier, 0.0625)
        self.assertEqual(second.brier, 0.5625)
        self.assertEqual(second.false_alarms, 1)
        self.assertEqual(sealed, {"unit": frozen})

    def test_abstention_cannot_improve_coverage(self) -> None:
        labels = {key: Reference(True, ("a",)) for key in ("x", "y")}
        submitted = {"x": Prediction(Disposition.ABSTAIN)}
        with self.assertRaises(ValueError):
            evaluate(labels, submitted)
        submitted["y"] = Prediction(Disposition.FAILED)
        score = evaluate(labels, submitted)
        self.assertEqual((score.coverage, score.at3, score.recall), (0, 0, 0))
        self.assertIsNone(score.answered_risk)
        self.assertIsNone(score.brier)
        self.assertEqual((score.failures, score.abstentions), (1, 1))
        with self.assertRaises(ValueError):
            Prediction(Disposition.ABSTAIN, ("a",))

    def test_lag_matching_matches_exhaustive_subsequence_oracle(self) -> None:
        for i in range(1, 5):
            for j in range(i, 6):
                for left in combinations(range(6), i):
                    for right in combinations(range(6), j):
                        expected = min(
                            sum(
                                abs(a - b)
                                for a, b in zip(left, chosen, strict=True)
                            )
                            for chosen in combinations(right, i)
                        )
                        self.assertEqual(lag_error(left, right), expected)
                        self.assertEqual(lag_error(right, left), expected)

    def test_unmatched_pairs_obey_the_same_lag_cap_on_each_side(self) -> None:
        panel = tuple(Edge("a", "b", lag) for lag in range(513))
        channels = ("a", "b")
        for truth, predicted in (((), panel), (panel, ())):
            with self.subTest(count=len(truth)), self.assertRaises(ValueError):
                structure(channels, truth, predicted)
        allowed = panel[:-1]
        self.assertEqual(
            structure(channels, (), allowed).unmatched_prediction, 512
        )
        self.assertEqual(structure(channels, allowed, ()).unmatched_truth, 512)

    def test_reversal_and_secondary_lag(self) -> None:
        truth = (Edge("a", "b", 1), Edge("a", "a", 1), Edge("a", "a", 10))
        predicted = (Edge("b", "a", 1), Edge("a", "a", 9))
        result = structure(("a", "b", "isolated"), truth, predicted)
        self.assertEqual(result.directed.shd, 1)
        self.assertEqual(result.skeleton_f1, 1)
        self.assertEqual(result.orientation, 0)
        self.assertEqual((result.matched, result.lag_mae), (1, 1))
        self.assertEqual(
            (result.unmatched_truth, result.unmatched_prediction), (2, 1)
        )
        with self.assertRaises(ValueError):
            structure(("b",), truth, predicted)


if __name__ == "__main__":
    main()
