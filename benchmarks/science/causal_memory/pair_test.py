"""One scoped journal candidate and an independent two-alias fixture.

This is a port contract test. The identity bit models an external check of
an alias permutation. No LI resolver or distributed authority is exercised.
"""

import unittest
from collections.abc import Callable
from fractions import Fraction

from amarth.knowledge.acquisition import Offer, Problem
from amarth.knowledge.diagnosis import Interval
from amarth.knowledge.investigation import (
    Answer,
    Baseline,
    Calibration,
    Dependency,
    Menu,
    TwoStep,
    investigate,
    retain,
)
from amarth.knowledge.records import parse
from amarth.reassessment.authority import Action, Evidence, Scope
from science.causal_memory.cases import panels
from science.causal_memory.delivery import read_flat, read_journal
from science.causal_memory.noisy import frame, paired_frame

_SCOPE = Scope("tenant", "aliases", "direction", 1, "a" * 64)
_GOAL = TwoStep(_SCOPE, "b" * 64, Fraction(1, 4))
_METHODS = ("eskg", "identity")
_YES = Fraction(9, 10)
_NO = Fraction(1, 10)
_COST = Fraction(1, 100)


def _evidence(method: str, digest: str, root: str) -> Evidence:
    return Evidence(
        _SCOPE, method, digest * 64, frozenset({root * 64}), frozenset()
    )


class _Host:
    """Expose just one imperfect direction and one imperfect alias match."""

    def __init__(self, reader: Callable[[bytes], bytes]) -> None:
        self.reader = reader
        self.calls: list[str] = []
        self.withdraw = False
        self.denied = False
        self.identity = True

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        return scope == _SCOPE and not (
            self.withdraw and self.calls != [] and method == "eskg"
        )

    def permits_lineage(
        self,
        scope: Scope,
        dependencies: tuple[Dependency, ...],
        action: Action,
    ) -> bool:
        archive = {
            ("amarth", "b" * 64): frozenset({"c" * 64}),
            ("eskg", "d" * 64): frozenset({"e" * 64}),
            ("eskg", "4" * 64): frozenset({"5" * 64}),
            ("identity", "f" * 64): frozenset({"1" * 64}),
            ("identity", ("2" if self.identity else "6") * 64): frozenset(
                {"3" * 64}
            ),
        }
        return bool(dependencies) and all(
            self.permits(scope, d.method, action)
            and d.references == archive.get((d.method, d.digest))
            for d in dependencies
        )

    def initial(self, scope: Scope) -> Baseline:
        # The target is a direction in the current names. It agrees with the
        # old orientation only when the two aliases have not been swapped.
        return Baseline(
            Problem(
                (Fraction(1, 4),) * 4, (1, 0, 0, 1), (), 2 * _COST, ("current",)
            ),
            _evidence("amarth", "b", "c"),
        )

    def describe(self, scope: Scope, method: str) -> Menu:
        if method == "eskg":
            offer = Offer(
                "candidate", ("proposal",), _COST, (_NO, _NO, _YES, _YES)
            )
            evidence = _evidence(method, "d", "e")
        else:
            offer = Offer(
                "mapping", ("external",), _COST, (_NO, _YES, _NO, _YES)
            )
            evidence = _evidence(method, "f", "1")
        bounds = Interval(offer.key, offer.positive, offer.positive)
        return Menu(
            scope,
            method,
            (offer,),
            Calibration(_GOAL.baseline_digest, evidence, (bounds,)),
        )

    def observe(self, scope: Scope, method: str, offer: Offer) -> Answer:
        self.calls.append(method)
        if method == "identity":
            return Answer(
                offer,
                self.identity,
                _evidence(method, "2" if self.identity else "6", "3"),
            )
        (packet,) = (p for p in panels() if p.label == "candidate")
        data = packet.frame()
        if self.denied:
            data = data.replace(b"\tnone\n", b"\tproposal\n")
        (row,) = parse(self.reader(data))
        if (row.predicate, row.context, row.sign, row.source) != (
            "candidate",
            "lab",
            "pos",
            "proposal",
        ) or row.pair not in (("x", "m"), ("m", "x")):
            raise ValueError("Unbound candidate")
        return Answer(
            offer, row.pair == ("m", "x"), _evidence(method, "4", "5")
        )


class CouplingTest(unittest.TestCase):
    """Preserve response uncertainty and revoke the dependent plan as a unit."""

    def test_acquire_only_the_jointly_useful_pair(self) -> None:
        for reader in (read_journal, read_flat):
            for methods in ((), ("eskg",), ("identity",)):
                host = _Host(reader)
                isolated = investigate(
                    _SCOPE, methods, host, host, two_step=_GOAL
                )
                self.assertEqual(isolated.initial, isolated.final)
                self.assertFalse(host.calls)
            for identity in (True, False):
                host = _Host(reader)
                host.identity = identity
                trace = investigate(
                    _SCOPE, _METHODS, host, host, two_step=_GOAL
                )
                self.assertEqual(host.calls, ["eskg", "identity"])
                start, follow, stop = trace.plans
                self.assertEqual(start.after_yes, follow.review.next_key)
                self.assertEqual(follow.review.next_key, "mapping")
                self.assertEqual(start.review.net, Fraction(1, 20))
                self.assertEqual(stop.review, trace.final)
                self.assertEqual(stop.review.spent, 2 * _COST)
                self.assertEqual(
                    trace.final.probabilities[int(identity)], Fraction(41, 50)
                )
                self.assertEqual(
                    trace.initial.probabilities, follow.review.probabilities
                )

    def test_retained_identity_answer_is_bound_to_its_bit(self) -> None:
        host = _Host(read_journal)
        result = retain(_SCOPE, _METHODS, host, host, two_step=_GOAL)
        result.read()
        host.identity = False
        with self.assertRaises(PermissionError):
            result.read()
        self.assertEqual(host.calls, ["eskg", "identity"])

    def test_withdrawal_or_peer_denial_prevents_second_read(self) -> None:
        for denied in (False, True):
            host = _Host(read_journal)
            host.denied = denied
            host.withdraw = not denied
            with self.assertRaises(PermissionError):
                investigate(_SCOPE, _METHODS, host, host, two_step=_GOAL)
            self.assertEqual(host.calls, ["eskg"])

    def test_old_policy_columns_are_unchanged(self) -> None:
        for mask in (0, 1, 6, 127):
            fields = paired_frame(mask).split("\t")
            self.assertEqual(len(fields), 44)
            self.assertEqual("\t".join(fields[:16]), frame(mask))


if __name__ == "__main__":
    _ = unittest.main()
