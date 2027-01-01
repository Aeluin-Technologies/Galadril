"""Fixture authority and authenticated readings for an offline decision loop."""

import unittest
from copy import copy
from dataclasses import replace
from fractions import Fraction

from amarth.knowledge.acquisition import Offer, Problem
from amarth.knowledge.diagnosis import Interval
from amarth.knowledge.investigation import (
    Answer,
    Baseline,
    Calibration,
    Dependency,
    Diagnostic,
    Menu,
    Retained,
    TwoStep,
    investigate,
    retain,
)
from amarth.reassessment.authority import Action, Evidence, Scope

_SCOPE = Scope("tenant", "study", "path", 1, "a" * 64)
_BASE = Evidence(_SCOPE, "amarth", "b" * 64, frozenset({"c" * 64}), frozenset())
_HALF = Fraction(1, 2)
_FIRST = Offer(
    "lab", ("lab",), Fraction(1, 100), (Fraction(1, 5), Fraction(4, 5))
)
_SECOND = Offer(
    "field", ("camera",), Fraction(1, 50), (Fraction(1, 5), Fraction(4, 5))
)


class _Host:
    def __init__(self) -> None:
        self.deny: set[str] = set()
        self.seen: list[str] = []
        self.calls: list[str] = []
        self.blocked: set[str] = set()
        self.block_action = Action.RELEASE
        self.block_after = 0
        self.unavailable = False
        self.nested: Retained | None = None
        self.revoke = False
        self.withdraw_earlier = False
        self.first = Evidence(
            _SCOPE, "eskg", "d" * 64, frozenset({"e" * 64}), frozenset()
        )

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        if self.revoke and self.calls and action == Action.RELEASE:
            return False
        return scope == _SCOPE and method not in self.deny

    def permits_lineage(
        self,
        scope: Scope,
        dependencies: tuple[Dependency, ...],
        action: Action,
    ) -> bool:
        if self.nested is not None:
            nested, self.nested = self.nested, None
            nested.read()
        if self.unavailable:
            raise TimeoutError("Fixture authority unavailable")
        if action != self.block_action or len(self.calls) < self.block_after:
            return True
        return scope == _SCOPE and all(
            d.digest not in self.blocked
            and d.references.isdisjoint(self.blocked)
            for d in dependencies
        )

    def initial(self, scope: Scope) -> Baseline:
        self.seen.append("amarth")
        return Baseline(
            Problem((_HALF, _HALF), (0, 1), (), Fraction(1), ("raw",)), _BASE
        )

    def describe(self, scope: Scope, method: str) -> Menu:
        self.seen.append(method)
        digest, root = ("2", "3") if method == "eskg" else ("4", "5")
        return Menu(
            scope,
            method,
            (_FIRST,) if method == "eskg" else (_SECOND,),
            Evidence(
                scope, method, digest * 64, frozenset({root * 64}), frozenset()
            ),
        )

    def observe(self, scope: Scope, method: str, offer: Offer) -> Answer:
        self.calls.append(method)
        if self.withdraw_earlier and method == "vision":
            self.deny.add("eskg")
        evidence = (
            self.first
            if method == "eskg"
            else Evidence(
                scope, method, "f" * 64, frozenset({"1" * 64}), frozenset()
            )
        )
        return Answer(offer, method == "eskg", evidence)


_GOAL = Diagnostic(_SCOPE, _BASE.digest, Fraction())


class _Instruments(_Host):
    def __init__(self) -> None:
        super().__init__()
        self.prior = (_HALF, _HALF)
        self.initial_reading = False
        self.follow_up = True
        self.missing: set[str] = set()
        self.offers = {
            "eskg": replace(
                _FIRST, positive=(Fraction(1, 20), Fraction(18, 25))
            ),
            "vision": _SECOND,
        }
        self.ranges = {
            key: Interval(offer.key, offer.positive, offer.positive)
            for key, offer in self.offers.items()
        }
        self.records = {
            "eskg": Evidence(
                _SCOPE, "eskg", "2" * 64, frozenset({"3" * 64}), frozenset()
            ),
            "vision": Evidence(
                _SCOPE, "vision", "4" * 64, frozenset({"5" * 64}), frozenset()
            ),
        }

    def initial(self, scope: Scope) -> Baseline:
        value = super().initial(scope)
        return replace(value, model=replace(value.model, prior=self.prior))

    def describe(self, scope: Scope, method: str) -> Menu:
        self.seen.append(method)
        record = (
            self.records[method]
            if method in self.missing
            else Calibration(
                _BASE.digest, self.records[method], (self.ranges[method],)
            )
        )
        return Menu(scope, method, (self.offers[method],), record)

    def observe(self, scope: Scope, method: str, offer: Offer) -> Answer:
        result = super().observe(scope, method, offer)
        return replace(
            result,
            value=self.initial_reading if method == "eskg" else self.follow_up,
        )


class WithdrawalTest(unittest.TestCase):
    """Object access may change independently of every method grant."""

    def test_denied_dependency_stops_before_another_purchase(self) -> None:
        for action in Action:
            for digit, calls in (
                ("c", 0),
                ("3", 0),
                ("d", 1),
                ("e", 1),
                ("6", 1),
            ):
                with self.subTest(action=action, digit=digit):
                    host = _Instruments()
                    host.first = replace(
                        host.first, ancestors=frozenset({"6" * 64})
                    )
                    host.blocked.add(digit * 64)
                    host.block_action = action
                    with self.assertRaises(PermissionError):
                        investigate(
                            _SCOPE,
                            ("eskg", "vision"),
                            host,
                            host,
                            diagnostic=_GOAL,
                        )
                    self.assertEqual(len(host.calls), calls)
                    if digit == "c":
                        self.assertEqual(host.seen, ["amarth"])

    def test_ancestor_lost_during_later_read(self) -> None:
        host = _Host()
        host.first = replace(host.first, ancestors=frozenset({"6" * 64}))
        host.blocked.add("6" * 64)
        host.block_after = 2
        with self.assertRaises(PermissionError):
            investigate(_SCOPE, ("eskg", "vision"), host, host)
        self.assertEqual(host.calls, ["eskg", "vision"])

    def test_retained_results_require_every_right_on_every_read(self) -> None:
        # The full Cartesian product includes both calibrations, both
        # readings, the baseline and a non-terminal ancestor of the first.
        for action in Action:
            for digit in "bc2345de6f1":
                with self.subTest(action=action, digit=digit):
                    host = _Instruments()
                    host.first = replace(
                        host.first, ancestors=frozenset({"6" * 64})
                    )
                    held = retain(
                        _SCOPE,
                        ("eskg", "vision"),
                        host,
                        host,
                        diagnostic=_GOAL,
                    )
                    first = held.read()
                    host.blocked.add("7" * 64)
                    self.assertEqual(held.read(), first)
                    host.block_action = action
                    host.blocked.add(digit * 64)
                    with self.assertRaises(PermissionError):
                        held.read()
                    host.blocked.clear()
                    with self.assertRaises(PermissionError):
                        held.read()
                    self.assertEqual(host.calls, ["eskg", "vision"])
                    self.assertEqual(host.seen, ["amarth", "eskg", "vision"])

    def test_offer_that_was_never_bought_can_invalidate_the_plan(self) -> None:
        host = _Instruments()
        host.initial_reading = True
        held = retain(_SCOPE, ("eskg", "vision"), host, host, diagnostic=_GOAL)
        self.assertEqual(len(held.read().steps), 1)
        self.assertEqual(host.calls, ["eskg"])
        host.blocked.add("5" * 64)
        with self.assertRaises(PermissionError):
            held.read()

    def test_method_withdrawal_and_outage_destroy_the_retained_cut(
        self,
    ) -> None:
        for outage in (False, True):
            host = _Instruments()
            held = retain(_SCOPE, ("eskg",), host, host)
            held.read()
            host.unavailable = outage
            if not outage:
                host.deny.add("eskg")
            with self.assertRaises(TimeoutError if outage else PermissionError):
                held.read()
            host.unavailable = False
            host.deny.clear()
            with self.assertRaises(PermissionError):
                held.read()

    def test_menu_without_rates_still_has_revocable_terms(self) -> None:
        host = _Host()
        result = retain(
            _SCOPE,
            ("eskg",),
            host,
            host,
            two_step=TwoStep(_SCOPE, _BASE.digest, None),
        )
        self.assertFalse(result.read().steps)
        host.blocked.add("3" * 64)
        with self.assertRaises(PermissionError):
            result.read()
        self.assertFalse(host.calls)

    def test_unrated_menu_cannot_recycle_the_baseline(self) -> None:
        host = _Instruments()
        host.missing.add("eskg")
        host.records["eskg"] = replace(host.records["eskg"], roots=_BASE.roots)
        with self.assertRaises(ValueError):
            investigate(_SCOPE, ("eskg",), host, host)
        self.assertFalse(host.calls)

    def test_an_alias_cannot_restore_an_invalidated_handle(self) -> None:
        host = _Host()
        held = retain(_SCOPE, (), host, host)
        other = copy(held)
        host.deny.add("amarth")
        with self.assertRaises(PermissionError):
            held.read()
        host.deny.clear()
        with self.assertRaises(PermissionError):
            other.read()

    def test_reentrant_authority_cannot_obtain_the_pending_result(self) -> None:
        host = _Host()
        held = retain(_SCOPE, (), host, host)
        host.nested = held
        with self.assertRaises(RuntimeError):
            held.read()
        with self.assertRaises(PermissionError):
            held.read()

    def test_stop_with_no_offers_still_requires_the_baseline(self) -> None:
        host = _Host()
        held = retain(_SCOPE, (), host, host)
        host.blocked.add(_BASE.digest)
        with self.assertRaises(PermissionError):
            held.read()
        self.assertFalse(host.calls)


class TwoStepTest(unittest.TestCase):
    """The host cannot buy unsupported or withdrawn continuations."""

    def test_scope_and_point_calibration_are_required(self) -> None:
        host = _Instruments()
        methods = ("vision", "eskg")
        goal = TwoStep(_SCOPE, _BASE.digest, Fraction(1, 4))
        with self.assertRaises(ValueError):
            investigate(
                _SCOPE,
                methods,
                host,
                host,
                two_step=replace(goal, baseline_digest="0" * 64),
            )
        with self.assertRaises(ValueError):
            investigate(
                _SCOPE, methods, host, host, two_step=goal, diagnostic=_GOAL
            )
        self.assertFalse(host.calls)
        host.missing.add("vision")
        host.ranges["eskg"] = replace(
            host.ranges["eskg"], lower=(Fraction(), Fraction())
        )
        trace = investigate(_SCOPE, methods, host, host, two_step=goal)
        self.assertFalse(host.calls)
        self.assertEqual(trace.final, trace.initial)
        self.assertEqual(trace.two_step, goal)
        self.assertEqual(len(trace.plans), 1)

    def test_withdrawal_invalidates_a_planned_continuation(self) -> None:
        host = _Instruments()
        host.revoke = True
        goal = TwoStep(_SCOPE, _BASE.digest, None)
        with self.assertRaises(PermissionError):
            investigate(_SCOPE, ("vision", "eskg"), host, host, two_step=goal)
        self.assertEqual(len(host.calls), 1)


class GuardedTest(unittest.TestCase):
    def test_past_noise_is_conditioned_and_never_reset(self) -> None:
        host = _Instruments()
        methods = ("vision", "eskg")
        trace = investigate(_SCOPE, methods, host, host, diagnostic=_GOAL)
        self.assertEqual(host.calls, ["eskg", "vision"])
        self.assertEqual(trace.final.spent, Fraction(3, 100))
        self.assertEqual(trace.steps[0].after, trace.steps[1].before)
        self.assertEqual(
            trace.steps[0].after.probabilities[1], Fraction(28, 123)
        )
        self.assertEqual(trace.final.probabilities[1], Fraction(112, 207))
        self.assertGreater(trace.checks[1].quotes[0].decision, 0)
        host = _Instruments()
        host.initial_reading = True
        investigate(_SCOPE, methods, host, host, diagnostic=_GOAL)
        self.assertEqual(host.calls, ["eskg"])
        host = _Instruments()
        host.ranges["eskg"] = replace(
            host.ranges["eskg"], upper=(Fraction(1, 20), Fraction(17, 20))
        )
        trace = investigate(_SCOPE, methods, host, host, diagnostic=_GOAL)
        self.assertEqual(host.calls, ["eskg"])
        self.assertEqual(trace.final.spent, Fraction(1, 100))
        self.assertEqual(trace.final.probabilities[1], Fraction(28, 123))
        self.assertEqual(trace.checks[1].quotes[0].decision, Fraction(-7, 110))
        self.assertIsNone(trace.final.next_key)

    def test_condition_original_prior_and_stop_exactly_at_equality(
        self,
    ) -> None:
        # After "no" the least possible weight on target one is
        # 28(1-e)/(95(1+e)+28(1-e)). An 80% follow-up changes the
        # verdict only on yes, so its decision gain is this weight minus 1/5.
        for e in (Fraction(1, 25), Fraction(17, 207), Fraction(1, 10)):
            with self.subTest(e=e):
                host = _Instruments()
                trace = investigate(
                    _SCOPE,
                    ("eskg", "vision"),
                    host,
                    host,
                    diagnostic=replace(_GOAL, contamination=e),
                )
                adverse = 28 * (1 - e) / (95 * (1 + e) + 28 * (1 - e))
                (follow,) = trace.checks[1].quotes
                self.assertEqual(follow.decision, adverse - Fraction(1, 5))
                self.assertGreater(follow.brier_net, 0)
                if e < Fraction(17, 207):
                    self.assertEqual(host.calls, ["eskg", "vision"])
                    self.assertEqual(trace.final.spent, Fraction(3, 100))
                    self.assertEqual(
                        trace.final.probabilities[1], Fraction(112, 207)
                    )
                else:
                    self.assertEqual(host.calls, ["eskg"])
                    self.assertEqual(trace.final.spent, Fraction(1, 100))
                    self.assertEqual(
                        trace.final.probabilities[1], Fraction(28, 123)
                    )

    def test_all_terminal_forecasts_under_positive_contamination(self) -> None:
        for first, second, target, spent in (
            (True, False, Fraction(72, 77), Fraction(1, 100)),
            (False, False, Fraction(7, 102), Fraction(3, 100)),
            (False, True, Fraction(112, 207), Fraction(3, 100)),
        ):
            host = _Instruments()
            host.initial_reading = first
            host.follow_up = second
            result = investigate(
                _SCOPE,
                ("vision", "eskg"),
                host,
                host,
                diagnostic=replace(_GOAL, contamination=Fraction(1, 25)),
            )
            self.assertEqual(result.final.probabilities[1], target)
            self.assertEqual(result.final.spent, spent)
            self.assertEqual(len(result.checks), len(host.calls) + 1)
            self.assertIsNone(result.final.next_key)

    def test_possible_null_history_keeps_the_scored_forecast(self) -> None:
        for response in (False, True):
            host = _Instruments()
            host.initial_reading = response
            rates = (Fraction(), Fraction(1))
            host.offers["eskg"] = replace(_FIRST, positive=rates)
            host.ranges["eskg"] = Interval("lab", rates, rates)
            trace = investigate(
                _SCOPE,
                ("vision", "eskg"),
                host,
                host,
                diagnostic=replace(_GOAL, contamination=Fraction(1)),
            )
            self.assertEqual(host.calls, ["eskg"])
            self.assertFalse(trace.checks[-1].supported)
            self.assertIsNone(trace.final.next_key)
            self.assertEqual(trace.final.probabilities[int(response)], 1)
            self.assertEqual(trace.final.spent, Fraction(1, 100))
            self.assertEqual(
                trace.checks[0].quotes[1].brier_net, Fraction(49, 100)
            )
            self.assertEqual(trace.checks[0].quotes[1].decision, _HALF)

    def test_limits_apply_before_inspecting_calibration(self) -> None:
        class Oversized(_Instruments):
            def describe(self, scope: Scope, method: str) -> Menu:
                menu = super().describe(scope, method)
                return replace(menu, offers=menu.offers * 65)

        host = Oversized()
        with self.assertRaisesRegex(ValueError, "resource limits"):
            investigate(
                _SCOPE, ("eskg", "vision"), host, host, diagnostic=_GOAL
            )
        self.assertFalse(host.calls)

    def test_positive_brier_can_harm_the_diagnosis(self) -> None:
        host = _Instruments()
        host.prior = (Fraction(1, 4), Fraction(3, 4))
        rates = (Fraction(9, 20), Fraction(17, 20))
        host.offers["eskg"] = replace(_FIRST, positive=rates)
        host.ranges["eskg"] = Interval(
            "lab", (rates[0], Fraction(49, 60)), (Fraction(11, 20), rates[1])
        )
        trace = investigate(_SCOPE, ("eskg",), host, host, diagnostic=_GOAL)
        (quote,) = trace.checks[0].quotes
        self.assertEqual(quote.brier_net, Fraction(1, 100))
        self.assertEqual(quote.decision, Fraction(-1, 40))
        self.assertEqual(trace.initial, trace.final)
        self.assertFalse(host.calls)
        investigate(_SCOPE, ("eskg",), host, host)
        self.assertEqual(host.calls, ["eskg"])

    def test_select_a_safer_instrument_and_withhold_unrated_offers(
        self,
    ) -> None:
        host = _Instruments()
        methods = ("eskg", "vision")
        host.ranges["eskg"] = Interval(
            "lab", (Fraction(), Fraction()), (Fraction(1), Fraction(1))
        )
        investigate(_SCOPE, methods, host, host, diagnostic=_GOAL)
        self.assertEqual(host.calls, ["vision"])
        host = _Instruments()
        host.missing.add("eskg")
        host.deny.add("vision")
        trace = investigate(_SCOPE, methods, host, host, diagnostic=_GOAL)
        self.assertEqual(trace.initial, trace.final)
        self.assertEqual(host.seen, ["amarth", "eskg"])
        self.assertFalse(host.calls)

    def test_stale_objective_and_invalid_interval_prevent_acquisition(
        self,
    ) -> None:
        host = _Instruments()
        for goal in (
            replace(_GOAL, scope=replace(_SCOPE, revision=2)),
            replace(_GOAL, baseline_digest="9" * 64),
            replace(_GOAL, contamination=Fraction(2)),
            replace(_GOAL, outside=2),
        ):
            with self.assertRaises(ValueError):
                investigate(_SCOPE, ("eskg",), host, host, diagnostic=goal)
        self.assertNotIn("eskg", host.seen)
        interval = host.ranges["eskg"]
        for bad in (
            replace(interval, key="other"),
            replace(interval, lower=()),
            replace(interval, upper=(Fraction(), Fraction(1))),
        ):
            host.ranges["eskg"] = bad
            with self.assertRaises(ValueError):
                investigate(_SCOPE, ("eskg",), host, host, diagnostic=_GOAL)
        self.assertFalse(host.calls)

    def test_omitted_mechanism_can_mimic_the_named_candidate(self) -> None:
        host = _Instruments()
        rates = (Fraction(4, 5), _HALF)
        host.offers["eskg"] = replace(_FIRST, positive=rates)
        host.ranges["eskg"] = Interval(
            "lab", (rates[0], Fraction(1, 5)), (rates[0], Fraction(4, 5))
        )
        result = investigate(
            _SCOPE, ("eskg",), host, host, diagnostic=replace(_GOAL, outside=1)
        )
        (quote,) = result.checks[0].quotes
        self.assertLess(quote.brier_net, 0)
        self.assertEqual(quote.decision, 0)
        self.assertEqual(result.initial, result.final)
        self.assertFalse(host.calls)

    def test_contract_overlap_scope_and_revocation(self) -> None:
        host = _Instruments()
        record = host.records["eskg"]
        for bad in (
            replace(record, scope=replace(_SCOPE, tenant="other")),
            replace(record, roots=_BASE.roots),
            replace(record, ancestors=frozenset({_BASE.digest})),
        ):
            host.records["eskg"] = bad
            with self.assertRaises(ValueError):
                investigate(_SCOPE, ("eskg",), host, host, diagnostic=_GOAL)
        self.assertFalse(host.calls)
        host = _Instruments()
        host.first = replace(host.first, roots=record.roots)
        with self.assertRaises(ValueError):
            investigate(_SCOPE, ("eskg",), host, host, diagnostic=_GOAL)
        host = _Instruments()
        host.revoke = True
        with self.assertRaises(PermissionError):
            investigate(_SCOPE, ("eskg",), host, host, diagnostic=_GOAL)


class InvestigationTest(unittest.TestCase):
    def test_denial_precedes_lookup_and_unavailable_sources_are_optional(
        self,
    ) -> None:
        host = _Host()
        host.deny = {"vision", "eskg"}
        result = investigate(_SCOPE, ("eskg", "vision"), host, host)
        self.assertEqual(host.seen, ["amarth"])
        self.assertEqual(result.initial, result.final)
        self.assertFalse(host.calls)
        host.deny.add("amarth")
        with self.assertRaises(PermissionError):
            investigate(_SCOPE, (), host, host)
        self.assertEqual(host.seen, ["amarth"])

    def test_conflicting_readings_do_not_count_as_proof(self) -> None:
        host = _Host()
        result = investigate(_SCOPE, ("vision", "eskg"), host, host)
        self.assertEqual(host.calls, ["eskg", "vision"])
        self.assertEqual(result.steps[0].after.probabilities, _FIRST.positive)
        self.assertEqual(
            result.initial.probabilities, result.final.probabilities
        )
        self.assertEqual(result.final.spent, Fraction(3, 100))
        self.assertEqual(result.baseline, _BASE)

    def test_earlier_source_revoked_during_later_read(self) -> None:
        host = _Host()
        host.withdraw_earlier = True
        with self.assertRaises(PermissionError):
            investigate(_SCOPE, ("eskg", "vision"), host, host)
        self.assertEqual(host.calls, ["eskg", "vision"])

    def test_stale_overlap_cycle_and_release_revocation(self) -> None:
        host = _Host()
        original = host.first
        for bad in (
            replace(original, scope=replace(_SCOPE, revision=0)),
            replace(original, scope=replace(_SCOPE, tenant="other")),
            replace(original, roots=_BASE.roots),
            replace(original, ancestors=frozenset({_BASE.digest})),
            replace(original, method="other"),
        ):
            host.first = bad
            with self.assertRaises(ValueError):
                investigate(_SCOPE, ("eskg",), host, host)
        host = _Host()
        host.revoke = True
        with self.assertRaises(PermissionError):
            investigate(_SCOPE, ("eskg", "vision"), host, host)
        self.assertEqual(host.calls, ["eskg"])


if __name__ == "__main__":
    unittest.main()
