"""Finite laws for paid questions on a common, already admitted release."""

import unittest
from dataclasses import replace
from fractions import Fraction as F
from itertools import product

from amarth.knowledge.acquisition import Offer, Problem, evaluate

_HALF = F(1, 2)
_WEAK = Offer("cheap", ("first",), F(1, 100), (F(1, 5), F(4, 5)))
_STRONG = Offer("costly", ("second",), F(2, 5), (F(), F(1)))
_BASE = Problem((_HALF, _HALF), (0, 1), (_STRONG, _WEAK), F(1), ("raw",))


class AcquisitionTest(unittest.TestCase):
    """The posterior is conditional, never a new authorization or certificate."""

    def test_selects_for_net_value_and_replans(self) -> None:
        initial = evaluate(_BASE)
        self.assertEqual((initial.next_key, initial.net), ("cheap", F(17, 100)))
        revised = evaluate(_BASE, (("cheap", True),))
        self.assertEqual(revised.probabilities, (F(1, 5), F(4, 5)))
        self.assertIsNone(revised.next_key)
        self.assertEqual(revised.spent, F(1, 100))
        self.assertEqual(evaluate(_BASE), initial)
        self.assertEqual(evaluate(replace(_BASE, offers=())).net, 0)
        self.assertIsNone(evaluate(replace(_BASE, budget=F())).next_key)

    def test_information_about_nuisance_is_not_target_value(self) -> None:
        offer = replace(_WEAK, positive=(F(), F(1), F(), F(1)))
        study = Problem((F(1, 4),) * 4, (0, 0, 1, 1), (offer,), F(1), ("raw",))
        self.assertIsNone(evaluate(study).next_key)
        self.assertIsNone(
            evaluate(
                replace(_BASE, offers=(replace(_WEAK, cost=F(9, 50)),))
            ).next_key
        )

    def test_expected_squared_posterior_change(self) -> None:
        for i, j in product(range(5), repeat=2):
            offer = replace(_WEAK, positive=(F(i, 4), F(j, 4)))
            case = replace(_BASE, offers=(offer,))
            gain = F()
            for observed, weight in (
                (True, F(i + j, 8)),
                (False, 1 - F(i + j, 8)),
            ):
                if weight:
                    p = evaluate(case, ((offer.key, observed),)).probabilities
                    gain += weight * sum((v - _HALF) * (v - _HALF) for v in p)
            self.assertEqual(evaluate(case).net, max(F(), gain - offer.cost))

    def test_origins_cannot_be_recycled(self) -> None:
        cousin = replace(_WEAK, key="copy")
        case = replace(_BASE, offers=(_WEAK, cousin))
        self.assertIsNone(evaluate(case, (("cheap", True),)).next_key)
        for history in (
            (("cheap", True), ("copy", False)),
            (("cheap", True), ("cheap", True)),
            (("gone", False),),
        ):
            with self.assertRaises(ValueError):
                evaluate(case, history)
        with self.assertRaises(ValueError):
            evaluate(replace(case, origins=("first",)))
        with self.assertRaises(ValueError):
            evaluate(replace(case, budget=F()), (("copy", True),))
        with self.assertRaises(ValueError):
            evaluate(replace(case, offers=(_WEAK, _WEAK)))

    def test_disagreement_and_impossible_history(self) -> None:
        other = replace(_WEAK, key="other", lineage=("third",))
        pair = (("cheap", True), ("other", False))
        symmetric = replace(_BASE, offers=(_WEAK, other))
        self.assertEqual(evaluate(symmetric, pair).probabilities, _BASE.prior)
        perfect = replace(
            symmetric,
            offers=tuple(
                replace(o, positive=_STRONG.positive) for o in symmetric.offers
            ),
        )
        with self.assertRaises(ValueError):
            evaluate(perfect, pair)
        with self.assertRaises(ValueError):
            evaluate(replace(_BASE, prior=(F(), F(1))))
        with self.assertRaises(ValueError):
            evaluate(replace(_BASE, targets=(0, 2)))


if __name__ == "__main__":
    unittest.main()
