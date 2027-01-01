"""Experimental decision-first review with uncertainty on the entire history."""

from dataclasses import dataclass
from fractions import Fraction

from amarth.knowledge.acquisition import (
    Distribution,
    History,
    Offer,
    Position,
    Problem,
    Review,
    position,
    validate_rates,
)
from amarth.knowledge.conditional import lower_gain
from amarth.knowledge.sensitivity import (
    Losses,
    brier_losses,
    diagnostic_losses,
)


@dataclass(frozen=True, slots=True, repr=False)
class Interval:
    """Attested bounds in the same world order as the named offer."""

    key: str
    lower: Distribution
    upper: Distribution

    def validate(self, offer: Offer) -> None:
        """Reject a misbound or impossible calibration before any reading."""
        if type(self.key) is not str or self.key != offer.key:
            raise ValueError("Calibration does not match question")
        n = len(offer.positive)
        validate_rates(self.lower, n)
        validate_rates(self.upper, n)
        if any(
            not a <= q <= b
            for a, q, b in zip(
                self.lower, offer.positive, self.upper, strict=True
            )
        ):
            raise ValueError("Nominal likelihood outside instrument bounds")


@dataclass(frozen=True, slots=True, repr=False)
class Quote:
    """Separate nominal value from the two conditional worst-case gains."""

    offer: Offer
    nominal_net: Fraction
    brier_net: Fraction
    decision: Fraction


@dataclass(frozen=True, slots=True, repr=False)
class Assessment:
    """Review of calibrated, feasible questions with positive nominal value.

    A zero lower probability for the prefix stops further acquisitions.
    The terminal nominal forecast and its implied decision remain the ones
    used for scoring. Substituting a fresh abstention breaks the guarantee.
    No assessment authorizes disclosure.
    """

    review: Review
    quotes: tuple[Quote, ...]
    supported: bool


@dataclass(frozen=True, slots=True, repr=False)
class _History:
    prior: Distribution
    contamination: Fraction
    low: Distribution
    high: Distribution

    def bound(self, gains: Distribution) -> Fraction | None:
        return lower_gain(
            self.prior, self.contamination, self.low, self.high, gains
        )


def _likelihood(
    problem: Problem,
    history: History,
    intervals: dict[str, Interval],
    contamination: Fraction,
) -> _History:
    low = high = (Fraction(1),) * len(problem.prior)
    for key, positive in history:
        interval = intervals.get(key)
        if interval is None:
            raise ValueError("Missing historical calibration")
        low = tuple(
            mass * (a if positive else 1 - b)
            for mass, a, b in zip(
                low, interval.lower, interval.upper, strict=True
            )
        )
        high = tuple(
            mass * (b if positive else 1 - a)
            for mass, a, b in zip(
                high, interval.lower, interval.upper, strict=True
            )
        )
    return _History(problem.prior, contamination, low, high)


def _quote(
    problem: Problem,
    state: Position,
    observed: _History,
    outside: int | None,
    offer: Offer,
    interval: Interval,
    nominal: Fraction,
) -> Quote:
    # A strictly positive nominal value implies both answers have mass.
    no = state.reply(problem.targets, offer, False)
    yes = state.reply(problem.targets, offer, True)

    def floor(loss: Losses) -> Fraction:
        gains = tuple(
            loss.worst(t, a, b)
            for t, a, b in zip(
                problem.targets, interval.lower, interval.upper, strict=True
            )
        )
        value = observed.bound(gains)
        if value is None:
            raise ArithmeticError("Lost support for admitted history")
        return value

    brier = floor(
        Losses(
            brier_losses(state.current),
            brier_losses(no),
            brier_losses(yes),
            offer.cost,
        )
    )
    if brier > nominal:
        raise ArithmeticError(
            "Nominal instrument law missing from uncertainty set"
        )
    decision = floor(
        Losses(
            diagnostic_losses(state.current, outside),
            diagnostic_losses(no, outside),
            diagnostic_losses(yes, outside),
            Fraction(),
        )
    )
    return Quote(offer, nominal, brier, decision)


def diagnose(
    problem: Problem,
    history: History,
    intervals: tuple[Interval, ...],
    contamination: Fraction,
    outside: int | None,
) -> Assessment:
    """Require two strict gains over stopping, conditional on this transcript.

    The caller owns authorization, complete ancestry and applicability.
    Missing bounds never imply a point calibration. The ordering is by
    decision floor, priced Brier floor, lower cost and finally canonical key.
    No expected improvement is an assertion about an individual outcome.

    Raises:
        ValueError: Invalid history, model, prior uncertainty or calibration.
        ArithmeticError: Inconsistent optimization result.
    """
    state = position(problem, history)
    validate_rates((contamination,), 1)
    if outside is not None and (
        type(outside) is not int or outside not in problem.targets
    ):
        raise ValueError("Unknown omitted class")
    offers = {item.key: item for item in problem.offers}
    calibrated: dict[str, Interval] = {}
    if type(intervals) is not tuple or len(intervals) > len(offers):
        raise ValueError("Invalid uncertainty set")
    for item in intervals:
        if (
            type(item) is not Interval
            or type(item.key) is not str
            or item.key not in offers
            or item.key in calibrated
        ):
            raise ValueError("Invalid or duplicate calibration")
        item.validate(offers[item.key])
        calibrated[item.key] = item
    observed = _likelihood(problem, history, calibrated, contamination)
    stop = Review(state.current, None, Fraction(), state.spent)
    if observed.bound((Fraction(),) * len(problem.prior)) is None:
        return Assessment(stop, (), False)
    quotes: list[Quote] = []
    for offer in state.available:
        bound = calibrated.get(offer.key)
        if bound is None:
            continue
        nominal = state.net(problem, offer)
        if nominal > 0:
            quotes.append(
                _quote(problem, state, observed, outside, offer, bound, nominal)
            )
    best = min(
        (q for q in quotes if q.brier_net > 0 and q.decision > 0),
        key=lambda q: (-q.decision, -q.brier_net, q.offer.cost, q.offer.key),
        default=None,
    )
    selected = (
        stop
        if best is None
        else Review(
            state.current, best.offer.key, best.nominal_net, state.spent
        )
    )
    return Assessment(selected, tuple(quotes), True)
