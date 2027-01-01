"""Exhaustive completions and adversarial authorization on a fixed paired design."""

from dataclasses import replace
from itertools import product
from unittest import TestCase, main

from amarth.reassessment.authority import Action, Evidence, Scope
from verification.decision import Order, Orientation, Verdict, review
from verification.randomization import critical

_SCOPE = Scope("tenant", "fixture", "paired", 1, "a" * 64)
_GAPS = (1, 1, 4, 4, 4, 4, 4, 4)


class _Ledger:
    def __init__(self) -> None:
        self.reads: list[int] = []
        self.scope = _SCOPE
        self.changed = False
        self.final_cut = False
        self.inverted: set[int] = set()
        self.blocked: tuple[str, Action] | None = None
        self.obsolete = False
        self.crossed = False
        self.recycled = False

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        return scope == self.scope and self.blocked != (method, action)

    def gaps(self, scope: Scope) -> tuple[int, ...]:
        return _GAPS

    def read(self, scope: Scope, index: int) -> Orientation:
        self.reads.append(index)
        if self.changed and len(self.reads) == 2:
            self.inverted.add(self.reads[0])
        evidence = Evidence(
            replace(scope, revision=2) if self.crossed else scope,
            f"pair/{index}",
            f"{index:064x}",
            frozenset({scope.snapshot}),
            frozenset({"d" * 64}) if self.recycled else frozenset(),
        )
        return Orientation(index, -1 if index in self.inverted else 1, evidence)

    def current(
        self,
        scope: Scope,
        gaps: tuple[int, ...],
        checks: tuple[Orientation, ...],
    ) -> bool:
        if self.final_cut and len(checks) == 6:
            return False
        if self.obsolete and checks:
            return False
        return all(
            o.sign == (-1 if o.index in self.inverted else 1) for o in checks
        )


def _answers(weights: tuple[int, ...]) -> dict[tuple[int, ...], Verdict]:
    totals = {
        row: abs(sum(x * w for x, w in zip(row, weights, strict=True)))
        for row in product((-1, 1), repeat=len(weights))
    }
    return {
        row: Verdict.REFUTED
        if 20 * sum(other >= value for other in totals.values()) <= len(totals)
        else Verdict.NOT_REFUTED
        for row, value in totals.items()
    }


class VerificationTest(TestCase):
    """No early decision may change under any compatible complete assignment."""

    def test_completion_sets(self) -> None:
        """Check all missingness patterns, signs, ties and central gaps."""
        for weights in ((0, 0), (1, 2, 4), (0, 3, 3, 3, 3, 3, 4), _GAPS):
            table = _answers(weights)
            rule = critical(weights)
            for slots in product((0, -1, 1), repeat=len(weights)):
                known = sum(x * w for x, w in zip(slots, weights, strict=True))
                unseen = sum(
                    w for x, w in zip(slots, weights, strict=True) if not x
                )
                possible = {
                    answer
                    for row, answer in table.items()
                    if all(
                        not x or x == y for x, y in zip(slots, row, strict=True)
                    )
                }
                expected = (
                    possible.pop() if len(possible) == 1 else Verdict.ABSTAIN
                )
                self.assertEqual(rule.decide(known, unseen), expected)

    def test_acquisition(self) -> None:
        """Stop once the remaining two small pairs cannot change the conclusion."""
        source = _Ledger()
        result = review(_SCOPE, source, 8, Order.LARGEST)
        self.assertEqual(result.initial, Verdict.ABSTAIN)
        self.assertEqual(result.final, Verdict.REFUTED)
        self.assertEqual(source.reads, list(range(2, 8)))
        self.assertEqual([o.index for o in result.checks], source.reads)
        other = _Ledger()
        self.assertEqual(
            review(_SCOPE, other, 8, Order.SOURCE).final, result.final
        )
        self.assertEqual(other.reads, list(range(8)))

    def test_budget_and_nonrejection(self) -> None:
        """Running out of information differs from failure to reject."""
        short = _Ledger()
        self.assertEqual(
            review(_SCOPE, short, 5, Order.LARGEST).final, Verdict.ABSTAIN
        )
        self.assertEqual(len(short.reads), 5)
        short.inverted.add(3)
        self.assertEqual(
            review(_SCOPE, short, 8, Order.LARGEST).final, Verdict.NOT_REFUTED
        )
        self.assertEqual(short.reads[5:], [2, 3])
        self.assertEqual(review(_SCOPE, short, 0, Order.LARGEST).checks, ())

    def test_access(self) -> None:
        """Authorization of magnitudes never confers authority over orientation."""
        source = _Ledger()
        source.blocked = ("pair/2", Action.READ)
        with self.assertRaises(PermissionError):
            review(_SCOPE, source, 8, Order.LARGEST)
        self.assertEqual(source.reads, [])
        source.blocked = ("pair/2", Action.RELEASE)
        with self.assertRaises(PermissionError):
            review(_SCOPE, source, 8, Order.LARGEST)
        self.assertTrue(source.reads)
        with self.assertRaises(PermissionError):
            review(replace(_SCOPE, tenant="other"), source, 0, Order.LARGEST)

    def test_premises(self) -> None:
        """Forbid stale reads, aliases across revisions and reused derivations."""
        for field in ("crossed", "recycled", "obsolete"):
            source = _Ledger()
            setattr(source, field, True)
            with self.assertRaises(ValueError):
                review(_SCOPE, source, 8, Order.LARGEST)
            self.assertEqual(source.reads, [2])

    def test_updated_correspondence(self) -> None:
        """Invalidate a prior answer during the same investigation."""
        source = _Ledger()
        source.changed = True
        with self.assertRaisesRegex(ValueError, "Stale study"):
            review(_SCOPE, source, 8, Order.LARGEST)
        self.assertEqual(source.reads, [2, 3])

    def test_fresh_revision(self) -> None:
        """A withdrawal fences even a sufficient record. Start over at revision two."""
        source = _Ledger()
        prior = review(_SCOPE, source, 8, Order.LARGEST)
        self.assertEqual(prior.final, Verdict.REFUTED)
        source.final_cut = True
        with self.assertRaisesRegex(ValueError, "Stale study"):
            review(_SCOPE, source, 8, Order.LARGEST)
        restored = _Ledger()
        restored.scope = replace(_SCOPE, revision=2, snapshot="e" * 64)
        restored.inverted.add(3)
        with self.assertRaises(PermissionError):
            review(_SCOPE, restored, 8, Order.LARGEST)
        updated = review(restored.scope, restored, 8, Order.LARGEST)
        self.assertEqual(updated.final, Verdict.NOT_REFUTED)
        self.assertEqual(restored.reads, [2, 3])
        self.assertEqual(prior.scope, _SCOPE)

    def test_validation(self) -> None:
        """Reject coercions and prevent enumeration beyond the admitted bound."""
        for gaps in ((1,), (-1, 1), (True, 1), (1,) * 19, (2**53, 1)):
            with self.assertRaises(ValueError):
                critical(gaps)
        for limit in (-1, True, 9):
            with self.assertRaises(ValueError):
                review(_SCOPE, _Ledger(), limit, Order.LARGEST)


if __name__ == "__main__":
    main()
