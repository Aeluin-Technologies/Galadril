"""Audit one frozen binary question under uncertainty about the observation law.

This offline diagnostic neither executes a question nor changes a forecast.
The host owns the snapshot, provenance and applicability of the rate bounds.
"""

from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction

from amarth.knowledge.acquisition import (
    Distribution,
    Problem,
    evaluate,
    validate_rates,
)

_ZERO = Fraction()
_HALF = Fraction(1, 2)


class Purpose(StrEnum):
    """What remains defensible under the declared sensitivity assumptions."""

    CHECK_ASSUMPTIONS = "check_assumptions"
    PROBABILITY = "probability_only"
    DECISION = "decision_and_probability"


@dataclass(frozen=True, slots=True)
class Gain:
    """Improvement over stopping, with forecasts fixed at the nominal model.

    Minimum and maximum vary the response law at fixed prior weights.
    Worst world additionally allows arbitrary redistribution across the
    declared worlds, never introduction of new targets or hypotheses.
    """

    nominal: Fraction
    minimum: Fraction
    maximum: Fraction
    worst_world: Fraction

    @property
    def epsilon(self) -> Fraction | None:
        """First nonpositive floor, or None if strictly positive through one."""
        if self.minimum <= 0:
            return _ZERO
        if self.worst_world > 0:
            return None
        return self.minimum / (self.minimum - self.worst_world)

    def floor(self, contamination: Fraction) -> Fraction:
        """Return the attained minimum for the specified mixture fraction.

        Raises:
            ValueError: The mixture fraction is not an exact probability.
        """
        if type(contamination) is not Fraction or not 0 <= contamination <= 1:
            raise ValueError("Invalid contamination fraction")
        return self.minimum + contamination * (self.worst_world - self.minimum)


@dataclass(frozen=True, slots=True, repr=False)
class Sensitivity:
    """Keep the original question separate from the two sensitivity endpoints."""

    key: str
    brier_net: Gain
    decision: Gain

    def purpose(self, contamination: Fraction) -> Purpose:
        """Describe positive guarantees only. Never return an execution permit."""
        if self.brier_net.floor(contamination) <= 0:
            return Purpose.CHECK_ASSUMPTIONS
        if self.decision.floor(contamination) <= 0:
            return Purpose.PROBABILITY
        return Purpose.DECISION


def brier_losses(p: Distribution) -> Distribution:
    """Summed Brier risk against each target treated as the truth."""
    offset = 1 + sum((x * x for x in p), _ZERO)
    return tuple(offset - 2 * x for x in p)


def diagnostic_losses(p: Distribution, outside: int | None) -> Distribution:
    """Charge half a unit for abstention, never issue the omitted class."""
    best = max(range(len(p)), key=p.__getitem__)
    if best == outside or p[best] <= _HALF:
        return (_HALF,) * len(p)
    return tuple(Fraction(int(i != best)) for i in range(len(p)))


@dataclass(frozen=True, slots=True, repr=False)
class Losses:
    """Per-target stopping and reply losses for either objective."""

    before: Distribution
    no: Distribution
    yes: Distribution
    fee: Fraction

    def change(self, target: int, rate: Fraction) -> Fraction:
        """Expected loss reduction in a world with this yes probability."""
        return (
            self.before[target]
            - self.no[target]
            - self.fee
            + rate * (self.no[target] - self.yes[target])
        )

    def worst(self, target: int, lower: Fraction, upper: Fraction) -> Fraction:
        """The slope sign determines the exact minimizing endpoint."""
        return self.change(
            target, lower if self.no[target] >= self.yes[target] else upper
        )


@dataclass(frozen=True, slots=True)
class _Experiment:
    model: Problem
    lower: Distribution
    upper: Distribution

    def bounds(self, loss: Losses) -> Gain:
        """Take each coordinate's worst endpoint, then mix world weights."""
        rates = self.model.offers[0].positive
        nominal = minimum = maximum = _ZERO
        worst: Fraction | None = None
        for i, t in enumerate(self.model.targets):
            a = loss.change(t, self.lower[i])
            b = loss.change(t, self.upper[i])
            mass = self.model.prior[i]
            nominal += mass * loss.change(t, rates[i])
            minimum += mass * min(a, b)
            maximum += mass * max(a, b)
            worst = min(a, b) if worst is None else min(worst, a, b)
        if worst is None or not worst <= minimum <= nominal <= maximum:
            raise ArithmeticError("Inconsistent sensitivity bounds")
        return Gain(nominal, minimum, maximum, worst)


def assess(
    model: Problem,
    lower: Distribution,
    upper: Distribution,
    *,
    outside: int | None = None,
) -> Sensitivity | None:
    """Assess one already selected first acquisition, without reading its answer.

    Args:
        model: The approved prior, target partition and only the frozen offer.
            Pass an empty menu if the nominal policy stopped. Never reselect.
        lower: Minimum yes probability in each world, in prior order.
        upper: Maximum yes probability in each world. The joint uncertainty
            set is the Cartesian product of the closed intervals.
        outside: Optional target for unmodeled cases. It can never be named
            in the diagnostic verdict, even when its probability exceeds half.

    Returns:
        Exact conditional bounds on priced Brier and unpriced diagnostic
        improvement, or None on nominal stop. Abstention costs half an error.
        All answers and the stopping prediction use the same nominal prior.
        Recompute after any change of assumptions or evidence scope.

    Raises:
        ValueError: Invalid model, verdict class, menu or likelihood support.
        ArithmeticError: Direct risk and nominal information value disagree.
    """
    prior = evaluate(model)
    if outside is not None and (
        type(outside) is not int or outside not in model.targets
    ):
        raise ValueError("Unknown outside target")
    if len(model.offers) > 1:
        raise ValueError("Freeze one choice before sensitivity analysis")
    n = len(model.prior) if model.offers else 0
    validate_rates(lower, n)
    validate_rates(upper, n)
    if not model.offers:
        return None
    offer = model.offers[0]
    if any(
        not a <= q <= b
        for a, q, b in zip(lower, offer.positive, upper, strict=True)
    ):
        raise ValueError("Nominal likelihood outside its declared support")
    if prior.next_key is None:
        return None
    # Positive value and strictly positive fee imply both replies have mass.
    no = evaluate(model, ((offer.key, False),)).probabilities
    yes = evaluate(model, ((offer.key, True),)).probabilities
    trial = _Experiment(model, lower, upper)
    brier = trial.bounds(
        Losses(
            brier_losses(prior.probabilities),
            brier_losses(no),
            brier_losses(yes),
            offer.cost,
        )
    )
    if brier.nominal != prior.net:
        raise ArithmeticError("Forecast gain differs from the original quote")
    decision = trial.bounds(
        Losses(
            diagnostic_losses(prior.probabilities, outside),
            diagnostic_losses(no, outside),
            diagnostic_losses(yes, outside),
            _ZERO,
        ),
    )
    return Sensitivity(offer.key, brier, decision)
