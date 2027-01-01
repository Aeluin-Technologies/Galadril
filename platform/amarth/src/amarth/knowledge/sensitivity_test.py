"""Cross-check a frozen one-step question using direct risks, including ties."""

import unittest
from dataclasses import replace
from fractions import Fraction as F
from itertools import product

from amarth.knowledge.acquisition import Distribution, Offer, Problem, evaluate
from amarth.knowledge.sensitivity import Purpose, assess

_BASE = Problem(
    prior=(F(1, 2),) * 2,
    targets=(0, 1),
    offers=(Offer("check", ("sensor",), F(1, 100), (F(1, 5), F(4, 5))),),
    budget=F(1, 100),
    origins=("initial",),
)


def _distance(probabilities: Distribution, truth: int) -> F:
    errors = (p - int(t == truth) for t, p in enumerate(probabilities))
    return sum((e * e for e in errors), F())


class SensitivityTest(unittest.TestCase):
    def test_world_and_prior_error_do_not_trigger_refit(self) -> None:
        case = assess(_BASE, (F(1, 5), F(4, 5)), (F(2, 5), F(4, 5)))
        self.assertIsNotNone(case)
        if case is None:
            self.fail("An admitted purchase was lost")
        result = case.brier_net
        self.assertEqual(result.nominal, F(17, 100))
        self.assertEqual(result.minimum, F(1, 20))
        self.assertEqual(result.worst_world, F(-7, 100))
        self.assertEqual(result.epsilon, F(5, 12))
        self.assertEqual(result.floor(F(5, 12)), 0)
        self.assertGreater(result.floor(F(2, 5)), 0)
        self.assertEqual(case.purpose(F(5, 12)), Purpose.CHECK_ASSUMPTIONS)
        self.assertEqual(case.purpose(F()), Purpose.DECISION)
        with self.assertRaises(ValueError):
            result.floor(F(2))

    def test_prior_only_or_omitted_mechanism(self) -> None:
        self.assertIsNone(assess(replace(_BASE, offers=()), (), ()))
        rates = (F(4, 5), F(1, 2))
        case = replace(
            _BASE, offers=(replace(_BASE.offers[0], positive=rates),)
        )
        result = assess(
            case, (rates[0], F(1, 5)), (rates[0], F(4, 5)), outside=1
        )
        if result is None:
            self.fail("Expected positive nominal information")
        self.assertLess(result.brier_net.minimum, 0)
        self.assertEqual(result.brier_net.epsilon, 0)
        self.assertEqual(result.decision.minimum, 0)
        self.assertEqual(result.purpose(F()), Purpose.CHECK_ASSUMPTIONS)

    def test_information_need_not_change_a_verdict(self) -> None:
        rates = (F(1, 5), F(4, 5)) * 2
        offer = replace(_BASE.offers[0], positive=rates)
        case = replace(
            _BASE, offers=(offer,), targets=(0, 1, 2, 3), prior=(F(1, 4),) * 4
        )
        result = assess(case, rates, rates)
        if result is None:
            self.fail("Expected informative contrast")
        self.assertIsNone(result.brier_net.epsilon)
        self.assertEqual(result.purpose(F(1)), Purpose.PROBABILITY)
        self.assertEqual(result.decision.maximum, 0)

    def test_grouped_worlds_and_every_corner(self) -> None:
        rates = (F(1, 5), F(2, 5), F(4, 5))
        low = (F(), F(1, 5), F(7, 10))
        high = (F(2, 5), F(4, 5), F(1))
        offer = replace(_BASE.offers[0], positive=rates)
        model = replace(
            _BASE,
            prior=(F(1, 4), F(1, 4), F(1, 2)),
            targets=(0, 0, 1),
            offers=(offer,),
        )
        case = assess(model, low, high)
        if case is None:
            self.fail("Expected informative partition")
        initial = evaluate(model).probabilities
        no, yes = (
            evaluate(model, ((offer.key, answer),)).probabilities
            for answer in (False, True)
        )
        for epsilon in (F(), F(2, 3), F(1)):
            values: list[F] = []
            for corner in product(*zip(low, high, strict=True)):
                for selected in range(3):
                    total = F()
                    for i, (p, t, q) in enumerate(
                        zip(model.prior, model.targets, corner, strict=True)
                    ):
                        delta = (
                            _distance(initial, t)
                            - (1 - q) * _distance(no, t)
                            - q * _distance(yes, t)
                            - offer.cost
                        )
                        total += (
                            (1 - epsilon) * p + epsilon * int(i == selected)
                        ) * delta
                    values.append(total)
            self.assertEqual(case.brier_net.floor(epsilon), min(values))
            if not epsilon:
                self.assertEqual(case.brier_net.maximum, max(values))

    def test_reject_incomplete_or_inapplicable_ranges(self) -> None:
        nominal = _BASE.offers[0].positive
        for lower, upper in (
            ((), nominal),
            ((F(-1), F(0)), nominal),
            (nominal, (F(1), F(3, 5))),
        ):
            with self.assertRaises(ValueError):
                assess(_BASE, lower, upper)
        for outside in (-1, 2, True):
            with self.assertRaises(ValueError):
                assess(_BASE, nominal, nominal, outside=outside)


if __name__ == "__main__":
    unittest.main()
