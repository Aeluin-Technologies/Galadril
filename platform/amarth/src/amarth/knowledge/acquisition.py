"""Decision-specific, one-step information value on a finite admitted model.

This offline kernel sees one release at a time. It cannot grant access,
authenticate a source, transport an answer or promote a model to a fact.
"""

import re
from dataclasses import dataclass
from fractions import Fraction
from math import lcm

type Distribution = tuple[Fraction, ...]
type History = tuple[tuple[str, bool], ...]
_TOKEN = re.compile(r"[a-z][a-z0-9_]{0,31}")
_ZERO = Fraction()


@dataclass(frozen=True, slots=True, repr=False)
class Offer:
    """One paid binary question with a likelihood for each possible world.

    Lineage includes all contributing evidence families. Disjoint families
    must additionally be conditionally independent given the world. The
    caller must establish that assumption before offering multiple readings.
    """

    key: str
    lineage: tuple[str, ...]
    cost: Fraction
    positive: Distribution


@dataclass(frozen=True, slots=True, repr=False)
class Problem:
    """Admitted worlds mapped onto a dense set of mutually exclusive answers.

    The caller binds origin families, models, validity, scope, calibration
    and costs to one immutable authorized snapshot. Rebuild on every revision.
    The default prices summed multiclass Brier loss. A different objective
    needs explicit prices and budget in the units of its own terminal loss.
    """

    prior: Distribution
    targets: tuple[int, ...]
    offers: tuple[Offer, ...]
    budget: Fraction
    origins: tuple[str, ...]


@dataclass(frozen=True, slots=True, repr=False)
class Review:
    """Forecast and expected net gain of the selected plan, zero on stop.

    The default plan values one acquisition. Explicit finite-horizon callers
    must keep the objective and conditional continuation beside this review.

    Only the target distribution is returned. A posterior, even a point
    mass, is neither an identification certificate nor an execution permit.
    """

    probabilities: Distribution
    next_key: str | None
    net: Fraction
    spent: Fraction


def _bounded(value: Fraction) -> bool:
    return (
        type(value) is Fraction
        and max(value.numerator.bit_length(), value.denominator.bit_length())
        <= 128
    )


def validate_rates(values: Distribution, n: int) -> None:
    """Check n bounded rational probabilities without assuming normalization.

    Raises:
        ValueError: Width, probability or arithmetic budget is invalid.
    """
    if type(values) is not tuple or len(values) != n:
        raise ValueError("Invalid likelihood width")
    denominator = 1
    for value in values:
        if not _bounded(value) or not 0 <= value <= 1:
            raise ValueError("Expected bounded rational probability")
        denominator = lcm(denominator, value.denominator)
        if denominator.bit_length() > 512:
            raise ValueError("Excessive common denominator")


def validate_prior(prior: Distribution) -> None:
    """Require the bounded, normalized world support of an initial release."""
    if type(prior) is not tuple or not 1 <= len(prior) <= 4096:
        raise ValueError("Invalid world count")
    validate_rates(prior, len(prior))
    if sum(prior) != 1 or _ZERO in prior:
        raise ValueError("Expected positive normalized prior")


def _lineage(values: tuple[str, ...]) -> set[str]:
    if (
        type(values) is not tuple
        or not 1 <= len(values) <= 64
        or any(type(v) is not str or not _TOKEN.fullmatch(v) for v in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError("Invalid evidence families")
    return set(values)


def validate_menu(problem: Problem) -> dict[str, Offer]:
    """Bound the aggregate and validate all offers before calibration lookup.

    Raises:
        ValueError: Invalid world partition, price, budget, likelihood,
            lineage, uniqueness or capacity.
    """
    if (
        type(problem) is not Problem
        or type(problem.prior) is not tuple
        or not 1 <= len(problem.prior) <= 4096
        or type(problem.offers) is not tuple
        or len(problem.offers) > 128
        or len(problem.prior) * len(problem.offers) > 65536
        or not _bounded(problem.budget)
        or problem.budget < 0
    ):
        raise ValueError("Invalid model or resource limits")
    n = len(problem.prior)
    validate_prior(problem.prior)
    targets = problem.targets
    if (
        type(targets) is not tuple
        or len(targets) != n
        or any(type(t) is not int or not 0 <= t < n for t in targets)
        or len(set(targets)) != 1 + max(targets)
    ):
        raise ValueError("Invalid answer partition")
    original = _lineage(problem.origins)
    menu: dict[str, Offer] = {}
    for offer in problem.offers:
        if (
            type(offer) is not Offer
            or type(offer.key) is not str
            or not _TOKEN.fullmatch(offer.key)
            or offer.key in menu
            or not _bounded(offer.cost)
            or offer.cost <= 0
            or original.intersection(_lineage(offer.lineage))
        ):
            raise ValueError("Invalid, duplicate or circular question")
        validate_rates(offer.positive, n)
        menu[offer.key] = offer
    return menu


def _condition(
    weights: Distribution, offer: Offer, answer: bool
) -> Distribution:
    joint = tuple(
        p * (q if answer else 1 - q)
        for p, q in zip(weights, offer.positive, strict=True)
    )
    total = sum(joint, _ZERO)
    if not total:
        raise ValueError("Observation contradicts the admitted model")
    return tuple(value / total for value in joint)


def _group(targets: tuple[int, ...], weights: Distribution) -> Distribution:
    grouped = [_ZERO] * (1 + max(targets))
    for label, mass in zip(targets, weights, strict=True):
        grouped[label] += mass
    return tuple(grouped)


def _gain(current: Distribution, joint: Distribution) -> Fraction:
    # E ||P(T|A)-P(T)||² = sum_t Cov(1[T=t],A)² / Var(A) for binary A.
    yes = sum(joint, _ZERO)
    if yes == 0 or yes == 1:
        return _ZERO
    differences = (a - b * yes for a, b in zip(joint, current, strict=True))
    return sum((v * v for v in differences), _ZERO) / (yes * (1 - yes))


def _consume(
    item: tuple[str, bool],
    menu: dict[str, Offer],
    used: set[str],
    remaining: Fraction,
) -> Offer:
    if (
        type(item) is not tuple
        or len(item) != 2
        or type(item[0]) is not str
        or type(item[1]) is not bool
        or item[0] not in menu
    ):
        raise ValueError("Unavailable or malformed observation")
    offer = menu[item[0]]
    if offer.cost > remaining or used.intersection(offer.lineage):
        raise ValueError("Repeated evidence or exhausted budget")
    used.update(offer.lineage)
    return offer


@dataclass(frozen=True, slots=True, repr=False)
class Position:
    """Nominal state shared by both policies after the same admitted prefix."""

    weights: Distribution
    current: Distribution
    spent: Fraction
    available: tuple[Offer, ...]

    def positive_joint(self, problem: Problem, offer: Offer) -> Distribution:
        """Return P(target, yes) in target order on this validated state."""
        return _group(
            problem.targets,
            tuple(
                p * q for p, q in zip(self.weights, offer.positive, strict=True)
            ),
        )

    def net(self, problem: Problem, offer: Offer) -> Fraction:
        """Price the same nominal one-step contrast for both policies."""
        return (
            _gain(self.current, self.positive_joint(problem, offer))
            - offer.cost
        )

    def reply(
        self, targets: tuple[int, ...], offer: Offer, value: bool
    ) -> Distribution:
        """Compute the target forecast for a possible next answer."""
        return _group(targets, _condition(self.weights, offer, value))


def position(problem: Problem, history: History) -> Position:
    """Replay a validated prefix, retaining only independent affordable offers.

    Raises:
        ValueError: Malformed model, reused evidence, impossible answer
            or exceeded resource limit. No partial result is returned.
    """
    menu = validate_menu(problem)
    if type(history) is not tuple or len(history) > 16:
        raise ValueError("Invalid history")
    spent = _ZERO
    used: set[str] = set()
    weights = problem.prior
    for item in history:
        offer = _consume(item, menu, used, problem.budget - spent)
        weights = _condition(weights, offer, item[1])
        spent += offer.cost
    current = _group(problem.targets, weights)
    available = tuple(
        menu[key]
        for key in sorted(menu)
        if len(history) < 16
        and spent + menu[key].cost <= problem.budget
        and used.isdisjoint(menu[key].lineage)
    )
    return Position(weights, current, spent, available)


def evaluate(problem: Problem, history: History = ()) -> Review:
    """Replay admitted readings and reprice every remaining independent offer.

    Args:
        problem: Complete release including the initial evidence families.
        history: Ordered answers from this release only. A forced baseline
            may buy any feasible question. Refusals are never observations.

    Returns:
        The exact posterior and best one-step action. Stop on nonpositive
        net value or at sixteen readings. Break positive ties by offer key.

    Raises:
        ValueError: Invalid inputs, exceeded limits, reused evidence or a
            zero-likelihood answer. Never silently discard a contradiction.
    """
    state = position(problem, history)
    best = Review(state.current, None, _ZERO, state.spent)
    for offer in state.available:
        net = state.net(problem, offer)
        if net > best.net:
            best = Review(state.current, offer.key, net, state.spent)
    return best
