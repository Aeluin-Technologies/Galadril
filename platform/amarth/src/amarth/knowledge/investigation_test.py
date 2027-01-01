"""Fixture authority and authenticated readings for an offline decision loop."""

import unittest
from dataclasses import replace
from fractions import Fraction

from amarth.knowledge.acquisition import Offer, Problem
from amarth.knowledge.investigation import Answer, Baseline, Menu, investigate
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
        self.revoke = False
        self.withdraw_earlier = False
        self.first = Evidence(
            _SCOPE, "eskg", "d" * 64, frozenset({"e" * 64}), frozenset()
        )

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        if self.revoke and self.calls and action == Action.RELEASE:
            return False
        return scope == _SCOPE and method not in self.deny

    def initial(self, scope: Scope) -> Baseline:
        self.seen.append("amarth")
        return Baseline(
            Problem((_HALF, _HALF), (0, 1), (), Fraction(1), ("raw",)), _BASE
        )

    def describe(self, scope: Scope, method: str) -> Menu:
        self.seen.append(method)
        return Menu(
            scope, method, (_FIRST,) if method == "eskg" else (_SECOND,)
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
