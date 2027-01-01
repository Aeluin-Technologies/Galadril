"""Custodian-only accounting for the frozen finite paired verification exercise."""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
from itertools import combinations
from math import comb
from time import perf_counter_ns, process_time_ns

from amarth.reassessment.authority import Action, Evidence, Scope
from verification.decision import Order, Orientation, Verdict, review
from verification.randomization import Boundary, critical


@dataclass(frozen=True, slots=True)
class Study:
    """Fixed integer readings on a canonical source, before any adaptive queries."""

    scope: Scope
    values: tuple[int, ...]


class _Ledger:
    """The custodian sees the complete source. Only direct queried signs leave it."""

    def __init__(self, study: Study) -> None:
        self.study = study
        self.requested: set[int] = set()
        self.permissions = 0
        self.rechecks = 0

    def permits(self, scope: Scope, method: str, action: Action) -> bool:
        self.permissions += 1
        return (
            scope == self.study.scope
            and action in (Action.READ, Action.RELEASE)
            and (
                method == "paired"
                or method
                in {f"pair/{i}" for i in range(len(self.study.values))}
            )
        )

    def gaps(self, scope: Scope) -> tuple[int, ...]:
        if scope != self.study.scope:
            raise PermissionError("Foreign study")
        return tuple(map(abs, self.study.values))

    def _record(self, index: int) -> Orientation:
        value = self.study.values[index]
        key = f"pair/{index}"
        material = f"{self.study.scope.snapshot}/{key}/{value}"
        evidence = Evidence(
            self.study.scope,
            key,
            sha256(material.encode()).hexdigest(),
            frozenset({self.study.scope.snapshot}),
            frozenset(),
        )
        return Orientation(index, 1 if value > 0 else -1, evidence)

    def read(self, scope: Scope, index: int) -> Orientation:
        if scope != self.study.scope or not 0 <= index < len(self.study.values):
            raise PermissionError("Outside source")
        if index in self.requested or not self.study.values[index]:
            raise ValueError("Repeated or uninformative query")
        self.requested.add(index)
        return self._record(index)

    def current(
        self,
        scope: Scope,
        gaps: tuple[int, ...],
        checks: tuple[Orientation, ...],
    ) -> bool:
        self.rechecks += 1
        return (
            scope == self.study.scope
            and gaps == self.gaps(scope)
            and len(self.requested) == len(checks)
            and {o.index for o in checks} == self.requested
            and all(o == self._record(o.index) for o in checks)
        )


@dataclass(frozen=True, slots=True)
class Attempt:
    """Single-budget outcome. Times include rebuilding the paired null once."""

    final: str
    initial: str
    acquired: int
    permissions: int
    rechecks: int
    wall_ns: int
    cpu_ns: int

    def metrics(self) -> dict[str, str | int]:
        """Export only aggregate counters for this budget, never the queried labels."""
        return {
            "final": self.final,
            "initial": self.initial,
            "acquired": self.acquired,
            "permissions": self.permissions,
            "rechecks": self.rechecks,
            "wall_ns": self.wall_ns,
            "cpu_ns": self.cpu_ns,
        }


def _attempt(
    study: Study, order: Order, limit: int, expected: Verdict
) -> Attempt:
    source = _Ledger(study)
    start, cpu = perf_counter_ns(), process_time_ns()
    run = review(study.scope, source, limit, order)
    wall_ns, cpu_ns = perf_counter_ns() - start, process_time_ns() - cpu
    if run.final not in (expected, Verdict.ABSTAIN) or len(run.checks) > limit:
        raise ValueError("Incorrect early decision or budget violation")
    if (
        limit == len(study.values) - study.values.count(0)
        and run.final is Verdict.ABSTAIN
    ):
        raise ValueError("Missing complete decision")
    if len(run.checks) != len(source.requested):
        raise ValueError("Incorrect disclosure count")
    return Attempt(
        run.final.value,
        run.initial.value,
        len(run.checks),
        source.permissions,
        source.rechecks,
        wall_ns,
        cpu_ns,
    )


def _unresolved(
    active: tuple[int, ...], limit: int, rule: Boundary, expected: Verdict
) -> tuple[int, str]:
    """Evaluate every size-k prefix set under uniform disclosure without replacement."""
    total = sum(map(abs, active))
    unresolved = 0
    trail = bytearray()
    for chosen in combinations(active, limit):
        decision = rule.decide(sum(chosen), total - sum(map(abs, chosen)))
        trail.append(
            0
            if decision is Verdict.ABSTAIN
            else 1
            if decision is Verdict.REFUTED
            else 2
        )
        if decision is Verdict.ABSTAIN:
            unresolved += 1
        elif decision is not expected:
            raise ValueError("A subset reversed the complete decision")
    return unresolved, sha256(trail).hexdigest()


def _budget(
    study: Study,
    active: tuple[int, ...],
    limit: int,
    rule: Boundary,
    cost: Fraction,
) -> tuple[dict[str, object], Fraction]:
    expected = rule.decide(sum(active), 0)
    count = comb(len(active), limit)
    pending, proof = _unresolved(active, limit, rule, expected)
    row: dict[str, object] = {
        "budget": limit,
        "subset_count": count,
        "unresolved": pending,
        "table": proof,
        "expected_uniform_disclosures": str(cost),
        "largest": _attempt(study, Order.LARGEST, limit, expected).metrics(),
        "source": _attempt(study, Order.SOURCE, limit, expected).metrics(),
    }
    return row, cost + Fraction(pending, count)


def audit(study: Study) -> dict[str, object]:
    """Report each budget independently, with the original full-audit reference.

    Raises:
        ValueError: A subset or trace violates the fixed decision or budget.
    """
    wall, cpu = perf_counter_ns(), process_time_ns()
    rule = critical(tuple(map(abs, study.values)))
    active = tuple(x for x in study.values if x)
    budgets: list[dict[str, object]] = []
    cost = Fraction()
    for limit in range(len(active) + 1):
        row, cost = _budget(study, active, limit, rule, cost)
        budgets.append(row)
    return {
        "source": study.scope.snapshot,
        "pairs": len(study.values),
        "full_disclosures": len(active),
        "reference_size": 1 << len(study.values),
        "last_nonreject": rule.last,
        "distribution": rule.distribution,
        "full": rule.decide(sum(active), 0).value,
        "uniform": str(cost),
        "budgets": budgets,
        "wall_ns": perf_counter_ns() - wall,
        "cpu_ns": process_time_ns() - cpu,
    }
