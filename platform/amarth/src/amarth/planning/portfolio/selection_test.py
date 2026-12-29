"""Controlled discovery portfolios over the official Amarth provider contracts."""

import unittest
from random import Random

from amarth.discovery.constraint import StaticDesign, fit_static
from amarth.discovery.regimes import RegimeDesign
from amarth.discovery.temporal import Design
from amarth.planning.portfolio.selection import Goal, Mission, review_methods


def _static(sufficient: bool = True) -> Mission:
    return Mission(
        profile="discovery_portfolio_v1",
        protocol_sha256="b" * 64,
        projection_sha256="a" * 64,
        design=StaticDesign(
            method="fci",
            columns=("x", "y", "z"),
            independent_sampling_units=True,
            acyclic=True,
            faithful=True,
            linear_gaussian=True,
            selection_free=True,
            causal_sufficiency=sufficient,
        ),
        goals=(
            Goal(evidence="cpdag", value=7, required=True),
            Goal(evidence="separators", value=1),
            Goal(evidence="bic", value=3),
            Goal(evidence="pag", value=2),
        ),
        prices=(("ges", 4), ("pc", 2), ("fci", 2)),
        available=6,
        max_calls=2,
        samples=512,
    )


class PortfolioTest(unittest.TestCase):
    def test_select_by_evidence_without_counting_a_cpdag_twice(self) -> None:
        mission = _static()
        decision = review_methods(mission, mission.digest())
        only = decision.selected
        assert only is not None
        self.assertEqual(
            (only.methods, only.cost, only.value), (("fci", "ges"), 6, 12)
        )
        self.assertEqual(only.unmet, ("separators",))
        self.assertEqual(len(only.designs), 2)
        rng = Random(31)
        rows = tuple(
            (rng.gauss(), rng.gauss(), rng.gauss())
            for _ in range(mission.samples)
        )
        families: list[str] = []
        for design in only.designs:
            assert isinstance(design, StaticDesign)
            candidate = fit_static(rows, design)
            self.assertEqual(candidate.design, design)
            families.append(candidate.family)
        self.assertEqual(families, ["PAG", "CPDAG"])

    def test_every_static_budget_against_an_independent_menu(self) -> None:
        """All feasible sets containing the required CPDAG, by hand."""
        mission = _static()
        menu = (
            (("pc",), 2, 8),
            (("ges",), 4, 10),
            (("fci", "pc"), 4, 10),
            (("ges", "pc"), 6, 11),
            (("fci", "ges"), 6, 12),
            (("fci", "ges", "pc"), 8, 13),
        )
        for funds in range(9):
            for calls in range(4):
                bounded = mission.model_copy(
                    update={"available": funds, "max_calls": calls}
                )
                decision = review_methods(bounded, bounded.digest())
                feasible = [
                    entry
                    for entry in menu
                    if entry[1] <= funds and len(entry[0]) <= calls
                ]
                optimum = max((entry[2] for entry in feasible), default=0)
                self.assertEqual(
                    {(p.methods, p.cost, p.value) for p in decision.options},
                    {entry for entry in feasible if entry[2] == optimum},
                )
                if not optimum:
                    self.assertEqual(decision.reason, "budget")

    def test_never_buy_a_missing_assumption(self) -> None:
        hidden = _static(False)
        review = review_methods(hidden, hidden.digest())
        self.assertIsNone(review.selected)
        self.assertEqual(review.reason, "required_evidence_unavailable")
        self.assertEqual(review.inadmissible, ("ges", "pc"))
        pag = hidden.model_copy(
            update={"goals": (Goal(evidence="pag", value=1),)}
        )
        only = review_methods(pag, pag.digest()).selected
        assert only is not None
        self.assertEqual(only.methods, ("fci",))
        self.assertFalse(only.designs[0].causal_sufficiency)
        for size in (24, 255, 4097):
            small = pag.model_copy(update={"samples": size})
            self.assertEqual(
                review_methods(small, small.digest()).reason, "sample_count"
            )
        blocked = pag.model_copy(update={"max_calls": 0})
        self.assertEqual(
            review_methods(blocked, blocked.digest()).reason, "budget"
        )

    def test_no_substitute_when_no_requested_product_is_available(self) -> None:
        """Ample budget cannot make PC or GES supply a PAG."""
        mission = _static().model_copy(
            update={
                "goals": (Goal(evidence="pag", value=7),),
                "prices": (("pc", 1), ("ges", 1)),
            }
        )
        decision = review_methods(mission, mission.digest())
        self.assertEqual(decision.reason, "no_relevant_evidence")
        self.assertIsNone(decision.selected)
        self.assertEqual(decision.inadmissible, ())
        self.assertEqual(decision.options, ())

    def test_tied_goals_preserve_all_choices_without_voting(self) -> None:
        fixed = _static()
        goal = Goal(evidence="cpdag", value=2, required=True)
        tied = fixed.model_copy(
            update={
                "prices": (("pc", 1), ("ges", 1)),
                "goals": (goal,),
            }
        )
        result = review_methods(tied, tied.digest())
        self.assertIsNone(result.selected)
        self.assertEqual(result.reason, "tied")
        self.assertEqual(
            tuple(p.methods for p in result.options), (("ges",), ("pc",))
        )
        with self.assertRaisesRegex(ValueError, "Unbound"):
            review_methods(tied, fixed.digest())
        for invalid in (
            {"goals": (goal, goal)},
            {"prices": (("pc", 1), ("pc", 1))},
            {"available": True},
            {"projection_sha256": "stale"},
            {"design": fixed.design.model_copy(update={"faithful": False})},
        ):
            with self.assertRaises(ValueError):
                fixed.model_copy(update=invalid).digest()

    def test_stationary_and_piecewise_profiles_never_substitute(self) -> None:
        temporal = Design(
            method="lpcmci",
            columns=("x", "y"),
            step=1,
            stationary=True,
            faithful=True,
            causal_markov=True,
            acyclic_within_tick=True,
            adequate_history=True,
            valid_serial_ci=True,
            selection_free=True,
            linear_gaussian=True,
            causal_sufficiency=False,
        )
        changing = RegimeDesign(
            columns=("x", "y"),
            step=1,
            persistent_two_regimes=True,
            stationary_within_regime=True,
            causal_sufficiency=True,
            faithful=True,
            causal_markov=True,
            lag_one_only=True,
            linear_gaussian=True,
            selection_free=True,
            valid_serial_ci=True,
        )
        mission = _static().model_copy(
            update={
                "design": temporal,
                "goals": (
                    Goal(evidence="dynamic_pag", value=1),
                    Goal(evidence="separators", value=2),
                    Goal(evidence="regime_lag_one", value=20),
                ),
                "prices": (("pcmci+", 1), ("lpcmci", 2), ("rpcmci", 1)),
            }
        )
        sensitive = review_methods(mission, mission.digest())
        assert sensitive.selected is not None
        self.assertEqual(sensitive.selected.methods, ("lpcmci",))
        self.assertEqual(sensitive.inadmissible, ("pcmci+", "rpcmci"))
        both = mission.model_copy(
            update={
                "design": temporal.model_copy(
                    update={"causal_sufficiency": True}
                )
            }
        )
        selected = review_methods(both, both.digest()).selected
        assert selected is not None
        self.assertEqual(selected.methods, ("lpcmci", "pcmci+"))
        switching = mission.model_copy(update={"design": changing})
        regime = review_methods(switching, switching.digest()).selected
        assert regime is not None
        self.assertEqual(regime.designs, (changing,))
        large = switching.model_copy(update={"samples": 513})
        self.assertEqual(
            review_methods(large, large.digest()).reason, "sample_count"
        )


if __name__ == "__main__":
    unittest.main()
