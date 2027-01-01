"""Exact finite accounting of independent review costs on admissible CPDAGs."""

from collections.abc import Iterator
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from itertools import combinations, permutations, product

from amarth.knowledge.classes import (
    Arrow,
    Members,
    Prices,
    checks,
    common_set,
    complete,
    directions,
    plan_for,
)
from amarth.knowledge.identification import advise
from amarth.knowledge.records import Scope, Snapshot, parse
from amarth.knowledge.reuse import Question

type _Graph = frozenset[Arrow]
type _Family = tuple[_Graph, ...]
type _Skeleton = frozenset[frozenset[str]]
type _Colliders = frozenset[tuple[str, str, str]]
_SCOPE = Scope(target="line", origin="lab", profile="pump")


def _families(names: tuple[str, ...]) -> tuple[_Family, ...]:
    """Group all nonempty acyclic assignments by adjacencies and v-structures."""
    groups: dict[tuple[_Skeleton, _Colliders], list[_Graph]] = {}
    pairs = tuple(combinations(names, 2))
    for options in product((0, 1, -1), repeat=len(pairs)):
        edges = frozenset(
            (a, b) if orient == 1 else (b, a)
            for (a, b), orient in zip(pairs, options, strict=True)
            if orient
        )
        if not edges:
            continue
        ordering = TopologicalSorter[str]()
        for a, b in edges:
            ordering.add(b, a)
        try:
            ordering.prepare()
        except CycleError:
            continue
        skeleton = frozenset(frozenset(edge) for edge in edges)
        colliders = frozenset(
            (a, b, c)
            for a, b, c in permutations(names, 3)
            if a < c
            and (a, b) in edges
            and (c, b) in edges
            and frozenset((a, c)) not in skeleton
        )
        groups.setdefault((skeleton, colliders), []).append(edges)
    return tuple(tuple(members) for members in groups.values())


def _reversible(names: tuple[str, ...], family: _Family) -> tuple[Arrow, ...]:
    possible = frozenset(e for graph in family for e in graph)
    return tuple(
        (a, b)
        for a, b in combinations(names, 2)
        if (a, b) in possible and (b, a) in possible
    )


def _paths(members: Members) -> int:
    return sum(
        not isinstance(g.adjustment_graph("x", "y"), str) for g in members
    )


def _greedy(q: Question, members: Members, budget: int) -> bool:
    """Give the historical policy the best continuation at each exact tie."""
    if (
        not _paths(members)
        or common_set(plan_for(q.names, q.scope.target, members)) is not None
    ):
        return True
    menu = {(a, b): cost for a, b, cost in q.prices}
    for a, b in checks(members, q.prices, budget):
        left = tuple(g for g in members if (a, b) in directions(g))
        right = tuple(g for g in members if (b, a) in directions(g))
        remain = budget - menu[a, b]
        if _greedy(q, left, remain) and _greedy(q, right, remain):
            return True
    return False


def _pins(edge: Arrow | None) -> Snapshot:
    if edge is None:
        return ()
    a, b = edge
    return parse(
        f"1\ta\tput\tedge\t{a}\t{b}\tline\tpos\t1\t51\treview\n".encode("ascii")
    )


@dataclass(frozen=True)
class _Case:
    question: Question
    full: _Family
    premise: Arrow | None
    active: _Family

    def _index(self, edge: Arrow) -> int:
        names = self.question.names
        return names.index(edge[0]) * len(names) + names.index(edge[1])

    def _code(self, g: _Graph) -> int:
        return sum(1 << self._index(e) for e in g)

    def _first(self, pairs: tuple[Arrow, ...]) -> str:
        return (
            ".".join(str(k) for k in sorted(self._index(a) for a in pairs))
            or "-"
        )

    def report(self) -> tuple[str, str]:
        """Retain the complete class, price schedule and seven hard-budget verdicts."""
        q = self.question
        evidence = _pins(self.premise)
        pair = advise(q, evidence, evidence)
        models = pair.initial.plan.graphs
        if set(self.active) != {directions(g) for g in models}:
            raise ValueError("Reviewed class mismatch")
        route = pair.conditional
        if route.cost is None or route.cost > 6:
            raise ValueError("Unsettled under complete offers")
        identity = ".".join(
            str(k) for k in sorted(self._code(g) for g in self.full)
        )
        cost = route.cost
        flags = "".join(str(int(b >= cost)) for b in range(7))
        historical = "".join(str(int(_greedy(q, models, b))) for b in range(7))
        key = (
            str(len(q.names)),
            identity,
            str(-1 if self.premise is None else self._index(self.premise)),
            "".join(str(c) for _, _, c in q.prices),
        )
        baseline = pair.without_premises
        unconditioned = "\t".join(
            (
                *key,
                baseline.state,
                "-" if baseline.cost is None else str(baseline.cost),
                self._first(baseline.first),
            )
        )
        conditioned = "\t".join(
            (
                *key,
                route.state,
                str(len(models)),
                str(_paths(models)),
                flags,
                historical,
                self._first(route.first),
            )
        )
        return conditioned, unconditioned


def _matrix(
    names: tuple[str, ...], family: _Family
) -> tuple[tuple[int, ...], ...]:
    fixed = family[0].intersection(*family[1:])
    skeleton = {frozenset(e) for e in family[0]}

    def mark(a: str, b: str) -> int:
        if frozenset((a, b)) not in skeleton:
            return 0
        return 1 if (b, a) in fixed else -1

    return tuple(tuple(mark(a, b) for b in names) for a in names)


def _offers(names: tuple[str, ...], active: _Family) -> Iterator[Prices]:
    pairs = _reversible(names, active)
    for prices in product((1, 2), repeat=len(pairs)):
        yield tuple((a, b, c) for (a, b), c in zip(pairs, prices, strict=True))


def _cases(names: tuple[str, ...], family: _Family) -> Iterator[_Case]:
    matrix = _matrix(names, family)
    if {directions(g) for g in complete(names, matrix)} != set(family):
        raise ValueError("Supplied CPDAG and enumerated class differ")
    pins: list[Arrow | None] = [None]
    for a, b in _reversible(names, family):
        pins.extend(((a, b), (b, a)))
    for pin in pins:
        active = tuple(g for g in family if pin is None or pin in g)
        for menu in _offers(names, active):
            question = Question(names, matrix, _SCOPE, menu, 6)
            yield _Case(question, family, pin, active)


def census(names: tuple[str, ...]) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Return all counts, including the classes above the receiver's cap.

    Only the locked three- and four-name universes are admissible.
    Raises ValueError on a provider or membership disagreement.
    """
    if names not in (("x", "y", "z"), ("x", "y", "z", "w")):
        raise ValueError("Expected the frozen labeled universe")
    families = _families(names)
    retained = tuple(f for f in families if len(f) <= 4)
    rows = tuple(case.report() for f in retained for case in _cases(names, f))
    counts = (
        len(names),
        sum(map(len, families)),
        len(families),
        len(retained),
        sum(map(len, retained)),
        len(rows),
    )
    return "\t".join(str(value) for value in counts), rows
