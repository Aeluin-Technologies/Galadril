"""Exact nominal acquisition with an absolute limit of two inspections."""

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

_ZERO = Fraction()
_ONE = Fraction(1)
_LIMIT = 65536


@dataclass(frozen=True, slots=True, repr=False)
class Plan:
    """Conditional plan with a price-adjusted advantage over stopping now.

    A null continuation means stop or an impossible first response. Only
    the review's first key is actionable after a fresh authorization. Counts
    concern future inspections under the nominal model, never a credit limit.
    """

    review: Review
    after_no: str | None
    after_yes: str | None
    expected_count: Fraction


def validate_loss(abstention: Fraction | None) -> None:
    """Select summed Brier with None, otherwise unit error with a reject option."""
    if abstention is not None:
        validate_rates((abstention,), 1)
        if abstention == 0:
            raise ValueError("Expected a positive abstention loss")


def _risk(joint: Distribution, penalty: Fraction) -> Fraction:
    # The unnormalized risk is zero even for an impossible response.
    mass = sum(joint, _ZERO)
    return min(mass - max(joint), mass * penalty)


def _net(
    problem: Problem, state: Position, offer: Offer, penalty: Fraction | None
) -> Fraction:
    if penalty is None:
        return state.net(problem, offer)
    yes = state.positive_joint(problem, offer)
    no = tuple(p - v for p, v in zip(state.current, yes, strict=True))
    return (
        _risk(state.current, penalty)
        - _risk(yes, penalty)
        - _risk(no, penalty)
        - offer.cost
    )


def _last(
    problem: Problem, state: Position, penalty: Fraction | None
) -> Review:
    best = Review(state.current, None, _ZERO, state.spent)
    for offer in state.available:
        gain = _net(problem, state, offer, penalty)
        if gain > best.net:
            best = Review(state.current, offer.key, gain, state.spent)
    return best


def immediate(
    problem: Problem, history: History, *, abstention: Fraction | None
) -> Review:
    """Price a single additional observation under the specified loss.

    The caller must attest conditional independence and use tariffs in the
    selected loss units. Reject invalid models and histories before scoring.
    """
    validate_loss(abstention)
    return _last(problem, position(problem, history), abstention)


def _candidate(
    problem: Problem, state: Position, offer: Offer, penalty: Fraction | None
) -> Plan:
    yes = sum(state.positive_joint(problem, offer), _ZERO)
    gain = _net(problem, state, offer, penalty)
    count = _ONE
    continuation: list[str | None] = []
    for value, mass in ((False, 1 - yes), (True, yes)):
        key = None
        if mass:
            child = position(problem, ((offer.key, value),))
            reply = _last(problem, child, penalty)
            key = reply.next_key
            gain += mass * reply.net
            if key is not None:
                count += mass
        continuation.append(key)
    no_key, yes_key = continuation
    return Plan(
        Review(state.current, offer.key, gain, state.spent),
        no_key,
        yes_key,
        count,
    )


def plan(
    problem: Problem, history: History, *, abstention: Fraction | None
) -> Plan:
    """Solve a two-inspection problem, counting any supplied prefix against two.

    Consider every feasible first action, including those with no standalone
    information. The two continuation choices minimize their conditional risks
    independently. Prefer stopping, then fewer expected inspections, then
    sorted keys. A zero-mass reply has no continuation and cannot be replayed.

    Args:
        problem: Nominal release with prices in the selected risk units.
        history: Realized responses within this plan, never a rolling horizon.
        abstention: None selects summed Brier. A positive fraction up to one
            selects the unit-error decision risk with this abstention price.

    Raises:
        ValueError: Invalid inputs, impossible prefix or excessive search.
            The 65,536 world by ordered-question-pair cap applies before
            hypothetical continuations. Never silently truncate a menu.
    """
    validate_loss(abstention)
    if type(history) is not tuple or len(history) > 2:
        raise ValueError("Exceeded two-inspection horizon")
    state = position(problem, history)
    if len(problem.prior) * len(problem.offers) ** 2 > _LIMIT:
        raise ValueError("Excessive two-inspection search")
    stop = Plan(
        Review(state.current, None, _ZERO, state.spent), None, None, _ZERO
    )
    if len(history) == 2:
        return stop
    if history:
        last = _last(problem, state, abstention)
        return Plan(
            last, None, None, _ONE if last.next_key is not None else _ZERO
        )
    best = stop
    for offer in state.available:
        candidate = _candidate(problem, state, offer, abstention)
        if (-candidate.review.net, candidate.expected_count) < (
            -best.review.net,
            best.expected_count,
        ):
            best = candidate
    return best
