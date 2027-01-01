"""Enumerate one-step responses on admitted classes, with no station information."""

from dataclasses import dataclass, replace
from itertools import combinations

from amarth.knowledge.classes import (
    Arrow,
    Members,
    Prices,
    complete,
    directions,
)
from amarth.knowledge.identification import Route, advise
from amarth.knowledge.records import Scope, Snapshot, parse
from amarth.knowledge.reuse import Question
from science.causal_memory.delivery import read_flat, read_journal


@dataclass(frozen=True)
class Branches:
    """Preserve both potential responses and the actual adjustment certificates."""

    edge: int
    forward: str
    reverse: str
    forward_set: tuple[str, ...] | None
    reverse_set: tuple[str, ...] | None


@dataclass(frozen=True)
class Plan:
    """Preserve tied requests for an initially unresolved question."""

    pin: int
    state: str
    adjustment: tuple[str, ...] | None
    old: tuple[int, ...]
    new: tuple[int, ...]
    sensitive_guarantee: bool
    answers: tuple[Branches, ...]


def _snapshot(observations: tuple[Arrow, ...]) -> Snapshot:
    if not observations:
        return ()
    rows = "".join(
        f"1\te{i}\tput\tedge\t{a}\t{b}\tline\tpos\t1\t51\treview{i}\n"
        for i, (a, b) in enumerate(observations)
    ).encode("ascii")
    frame = b"1\t10\tnone\n" + rows
    if not read_flat(frame) == rows == read_journal(frame):
        raise ValueError("Both releases must preserve the reviewed directions")
    return parse(rows)


def _class(n: int, codes: tuple[int, ...]) -> Question:
    if n not in (3, 4) or not 1 <= len(codes) <= 4:
        raise ValueError("Invalid universe")
    names = tuple("xyzw"[:n])

    def mark(i: int, j: int) -> int:
        if all(code & (1 << (j * n + i)) for code in codes):
            return 1
        if codes[0] & ((1 << (i * n + j)) | (1 << (j * n + i))):
            return -1
        return 0

    matrix = tuple(tuple(mark(i, j) for j in range(n)) for i in range(n))
    family = complete(names, matrix)
    found = sorted(
        sum(
            1 << (names.index(a) * n + names.index(b)) for a, b in directions(g)
        )
        for g in family
    )
    if tuple(found) != codes or matrix[0][1] != 0:
        raise ValueError("Expected the complete nonadjacent class")
    return Question(
        names,
        matrix,
        Scope(target="line", origin="lab", profile="river"),
        (),
        1,
    )


def _menu(names: tuple[str, ...], family: Members) -> Prices:
    return tuple(
        (a, b, 1)
        for a, b in combinations(names, 2)
        if 0 < sum((a, b) in directions(g) for g in family) < len(family)
    )


def _plan(q: Question, prior: tuple[Arrow, ...]) -> Plan:
    def index(edge: Arrow) -> int:
        a, b = edge
        return q.names.index(a) * len(q.names) + q.names.index(b)

    rows = _snapshot(prior)
    graphs = q.evaluate(rows, rows).plan.graphs
    question = replace(q, prices=_menu(q.names, graphs))
    proposal = advise(question, rows, rows)
    backup = proposal.without_premises.cost
    route = proposal.conditional
    if route.state == "contested":
        raise ValueError("An admitted direction led to a contested input")
    choices = proposal.initial.next_checks if route.state == "open" else ()

    def branch(a: str, b: str) -> Route:
        actual = _snapshot((*prior, (a, b)))
        resolved = advise(
            replace(question, budget=0), actual, actual
        ).conditional
        if resolved.state == "contested" or resolved.first:
            raise ValueError("Inconsistent branch or overspent review")
        return resolved

    answers: list[Branches] = []
    for a, b, _ in question.prices:
        if not choices:
            break
        left = branch(a, b)
        right = branch(b, a)
        answers.append(
            Branches(
                index((a, b)),
                left.state,
                right.state,
                left.adjustment,
                right.adjustment,
            )
        )
    return Plan(
        index(prior[0]) if prior else -1,
        route.state,
        route.adjustment,
        tuple(sorted(map(index, choices))),
        tuple(sorted(map(index, route.first))),
        backup is not None and backup <= 1,
        tuple(answers),
    )


def reviews(n: int, codes: tuple[int, ...]) -> tuple[Plan, ...]:
    """Seal both response branches, with and without every possible prior.

    Args:
        n: Number of observed variables in the frozen class.
        codes: Every member of that class in ascending bit-mask order.

    Raises:
        ValueError: Invalid class, response, or delivery mismatch.
        PermissionError: A previously reviewed direction is unavailable.
        RuntimeError: Journal reader or transport failure.
    """
    q = _class(n, codes)
    menu = _menu(q.names, complete(q.names, q.matrix))
    return (
        _plan(q, ()),
        *(_plan(q, (edge,)) for a, b, _ in menu for edge in ((a, b), (b, a))),
    )
