"""Price noisy direction checks without changing exact causal admission.

The fixture owner must authenticate a fresh, complete, currently authorized
cut, the independent reviews and the calibration registration before each
call. These local comparisons neither confer rights nor prove independence.
Discard the projection on withdrawal. Never feed an answer back as a pin.
"""

import re
from dataclasses import dataclass
from fractions import Fraction

from amarth.knowledge.acquisition import Offer, Problem, Review, evaluate
from amarth.knowledge.classes import Arrow, Members, directions
from amarth.knowledge.identification import Advice, advise
from amarth.knowledge.records import Snapshot
from amarth.knowledge.reuse import Question, challenged


@dataclass(frozen=True, slots=True, repr=False)
class Mass:
    """Positive prior on an entire oriented graph, independent of graph order."""

    edges: tuple[Arrow, ...]
    weight: Fraction


@dataclass(frozen=True, slots=True, repr=False)
class Direction:
    """An independently calibrated binary reading of the ordered pair.

    Sensitivity is P(yes | forward). Specificity is P(no | reverse).
    Lineage includes the calibration and response sources for this offer.
    """

    key: str
    pair: Arrow
    lineage: tuple[str, ...]
    sensitivity: Fraction
    specificity: Fraction


@dataclass(frozen=True, slots=True, repr=False)
class Calibration:
    """Owner-supplied registration bound to one exact authorized cut.

    Origins document the prior. The owner must attest the applicability of
    this closed DAG class and error model, and conditional independence of
    readings given the graph. The unit converts one tariff unit to Brier loss.
    """

    question: Question
    rows: Snapshot
    pins: Snapshot
    origins: tuple[str, ...]
    masses: tuple[Mass, ...]
    directions: tuple[Direction, ...]
    unit: Fraction
    applicable: bool
    independent: bool


@dataclass(frozen=True, slots=True, repr=False)
class Projection:
    """Keep exact advice separate from a forecast of path existence.

    Target 1 means that a directed path from x to y exists in the assumed DAG.
    It does not imply a nonzero effect. A missing review preserves exact advice
    on contested, already determined or unpriced questions.
    """

    certificate: Advice
    review: Review | None


def _fraction(value: Fraction) -> None:
    if (
        type(value) is not Fraction
        or max(value.numerator.bit_length(), value.denominator.bit_length())
        > 128
    ):
        raise ValueError("Expected a bounded exact fraction")


def _claim(used: set[str], lineage: tuple[str, ...]) -> None:
    if type(lineage) is not tuple or not 1 <= len(lineage) <= 64:
        raise ValueError("Missing or excessive provenance")
    for key in lineage:
        if type(key) is not str or not re.fullmatch(
            "[a-z][a-z0-9_]{0,31}", key
        ):
            raise ValueError("Invalid provenance token")
        if key in used:
            raise ValueError("Source already used")
        used.add(key)


def _scope(
    question: Question, rows: Snapshot, pins: Snapshot, profile: Calibration
) -> None:
    if profile.applicable is not True or profile.independent is not True:
        raise ValueError("Unattested calibration assumptions")
    if (question, rows, pins) != (
        profile.question,
        profile.rows,
        profile.pins,
    ):
        raise ValueError("Calibration scope or revision changed")
    if len(rows) > 64 or len(pins) > len(rows) or not set(pins) <= set(rows):
        raise ValueError("Expected current reviewed records")
    _fraction(profile.unit)
    if profile.unit <= 0:
        raise ValueError("Expected a positive tariff conversion")


def _prior(members: Members, masses: tuple[Mass, ...]) -> tuple[Fraction, ...]:
    if type(masses) is not tuple or len(masses) != len(members):
        raise ValueError("Incomplete graph prior")
    weights: dict[frozenset[Arrow], Fraction] = {}
    for mass in masses:
        _fraction(mass.weight)
        edges = frozenset(mass.edges)
        if len(edges) != len(mass.edges) or mass.weight <= 0:
            raise ValueError("Invalid graph mass")
        weights[edges] = mass.weight
    if set(weights) != {directions(graph) for graph in members}:
        raise ValueError("Graph support changed")
    if sum(weights.values(), Fraction(0)) != 1:
        raise ValueError("Unnormalized graph prior")
    return tuple(weights[directions(graph)] for graph in members)


def _menu(
    profile: Calibration,
) -> tuple[tuple[str, ...], dict[Arrow, Direction]]:
    used = {row.source for row in profile.rows}
    _claim(used, profile.origins)
    origins = tuple(sorted(used))
    if len(origins) > 64:
        raise ValueError("Excessive evidence scope")
    prices = profile.question.prices
    if type(profile.directions) is not tuple or len(profile.directions) != len(
        prices
    ):
        raise ValueError("Incomplete review menu")
    keys: set[str] = set()
    menu: dict[Arrow, Direction] = {}
    for item in profile.directions:
        _claim(keys, (item.key,))
        _claim(used, item.lineage)
        for rate in (item.sensitivity, item.specificity):
            _fraction(rate)
            if not 0 <= rate <= 1:
                raise ValueError("Invalid response probability")
        menu[item.pair] = item
    if set(menu) != {(a, b) for a, b, _ in prices}:
        raise ValueError("Price and calibration must use the same direction")
    return origins, menu


def _offer(item: Direction, cost: Fraction, members: Members) -> Offer:
    positive = tuple(
        item.sensitivity
        if item.pair in directions(graph)
        else Fraction(1) - item.specificity
        for graph in members
    )
    return Offer(item.key, item.lineage, cost, positive)


def _targets(members: Members) -> tuple[int, ...]:
    result: list[int] = []
    for graph in members:
        structure = graph.adjustment_graph("x", "y")
        if isinstance(structure, str) and structure != "no_directed_path":
            raise ValueError("Unsupported causal structure")
        result.append(int(not isinstance(structure, str)))
    return tuple(result)


def project(
    question: Question, rows: Snapshot, pins: Snapshot, calibration: Calibration
) -> Projection:
    """Price a first reading on a freshly admitted conditional CPDAG.

    Every surviving graph must retain positive mass. Withhold the forecast
    if even one candidate orientation would contradict a local objection.
    Rebuild from a newly authorized cut on revision. No answer is executed.

    Raises:
        ValueError: Invalid causal question, provenance, scope or calibration.
    """
    _scope(question, rows, pins, calibration)
    certificate = advise(question, rows, pins)
    decision = certificate.initial
    origins, menu = _menu(calibration)
    if decision.contested:
        return Projection(certificate, None)
    members = decision.plan.graphs
    prior = _prior(members, calibration.masses)
    if any(
        challenged(decision.evidence, question.scope.target, directions(graph))
        for graph in members
    ):
        return Projection(certificate, None)
    targets = _targets(members)
    if len(set(targets)) == 1 or not menu:
        return Projection(certificate, None)
    offers = tuple(
        _offer(menu[a, b], price * calibration.unit, members)
        for a, b, price in question.prices
    )
    problem = Problem(
        prior, targets, offers, question.budget * calibration.unit, origins
    )
    return Projection(certificate, evaluate(problem))
