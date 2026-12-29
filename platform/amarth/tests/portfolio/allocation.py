"""Compare the prospective policy to a finite independent capability table."""

import json
from collections import Counter
from hashlib import sha256
from itertools import product
from pathlib import Path

from amarth.discovery.constraint import StaticDesign
from amarth.discovery.regimes import RegimeDesign
from amarth.discovery.temporal import Design
from amarth.planning.portfolio.selection import (
    Evidence,
    Goal,
    Method,
    Mission,
    Profile,
    review_methods,
)

PROTOCOL = sha256(
    Path(__file__).with_name("PROTOCOL.md").read_bytes()
).hexdigest()
METHODS: tuple[Method, ...] = ("pc", "ges", "fci", "pcmci+", "lpcmci", "rpcmci")
_PRODUCTS: tuple[Evidence, ...] = (
    "cpdag",
    "pag",
    "bic",
    "separators",
    "lagged",
    "dynamic_pag",
    "regime_lag_one",
)
_TARIFFS = ((1, 3, 2, 1, 3, 2), (3, 1, 2, 3, 1, 2), (2, 2, 2, 2, 2, 2))
_PRIORITIES: tuple[tuple[tuple[int, ...], tuple[int, ...]], ...] = (
    ((2, 5, 3, 1, 2, 4, 8), ()),
    ((1, 1, 1, 1, 1, 1, 1), (3,)),
    ((7, 2, 1, 4, 8, 2, 3), (1, 2)),
)
# For each requested product, which bits of the six-method mask supply it?
_SOURCES = (3, 4, 2, 9, 24, 16, 32)
type Allocation = tuple[frozenset[str], int, int]


def static(sufficient: bool) -> StaticDesign:
    """Declare one of the two reviewed static profiles."""
    return StaticDesign(
        method="fci",
        columns=("x", "y", "z"),
        independent_sampling_units=True,
        acyclic=True,
        faithful=True,
        linear_gaussian=True,
        selection_free=True,
        causal_sufficiency=sufficient,
    )


def _stationary(sufficient: bool) -> Design:
    return Design(
        method="lpcmci",
        columns=("x", "y"),
        step=1,
        stationary=True,
        faithful=True,
        causal_markov=True,
        acyclic_within_tick=True,
        adequate_history=True,
        valid_serial_ci=True,
        selection_free=True,
        linear_gaussian=True,
        causal_sufficiency=sufficient,
    )


def _profiles() -> tuple[tuple[Profile, int], ...]:
    regime = RegimeDesign(
        columns=("x", "y"),
        step=1,
        persistent_two_regimes=True,
        stationary_within_regime=True,
        causal_sufficiency=True,
        faithful=True,
        causal_markov=True,
        lag_one_only=True,
        linear_gaussian=True,
        selection_free=True,
        valid_serial_ci=True,
    )
    return (
        (static(True), 7),
        (static(False), 4),
        (_stationary(True), 24),
        (_stationary(False), 16),
        (regime, 32),
    )


def _reference(mission: Mission, permitted: int) -> set[Allocation]:
    if not 256 <= mission.samples <= (512 if permitted == 32 else 4096):
        return set()
    menu: set[Allocation] = set()
    for flags in range(1, 64):
        if flags & ~permitted or flags.bit_count() > mission.max_calls:
            continue
        selected = [
            (name, price)
            for i, (name, price) in enumerate(mission.prices)
            if flags & (1 << i)
        ]
        cost = sum(price for _, price in selected)
        if cost > mission.available:
            continue
        terms = tuple(zip(mission.goals, _SOURCES, strict=True))
        if any(goal.required and not flags & source for goal, source in terms):
            continue
        value = sum(goal.value for goal, source in terms if flags & source)
        menu.add((frozenset(name for name, _ in selected), cost, value))
    if not menu:
        return set()
    top = max(x[2] for x in menu)
    cheapest = min(x[1] for x in menu if x[2] == top)
    return {entry for entry in menu if entry[1:] == (cheapest, top)}


def _verify(mission: Mission, permitted: int) -> str:
    expected = _reference(mission, permitted)
    result = review_methods(mission, mission.digest())
    actual = {(frozenset(p.methods), p.cost, p.value) for p in result.options}
    if actual != expected or len(result.options) != len(expected):
        raise AssertionError((mission.digest(), actual, expected))
    if (result.selected is not None) != (len(expected) == 1):
        raise AssertionError("Arbitrary choice or lost unique decision")
    within = 256 <= mission.samples <= (512 if permitted == 32 else 4096)
    if (result.reason == "sample_count") == within:
        raise AssertionError("Wrong sample refusal")
    if within:
        banned = {
            name for i, name in enumerate(METHODS) if not permitted & (1 << i)
        }
        if set(result.inadmissible) != banned:
            raise AssertionError("Budget changed scientific eligibility")
    return result.reason


def _negative_controls(mission: Mission) -> None:
    stale = mission.model_copy(update={"protocol_sha256": "d" * 64})
    try:
        review_methods(stale, mission.digest())
    except ValueError as error:
        if "Unbound" not in str(error):
            raise
    else:
        raise AssertionError("Unbound mission accepted")

    dependent = static(True).model_copy(
        update={"independent_sampling_units": False}
    )
    invalid = mission.model_copy(update={"design": dependent})
    try:
        invalid.digest()
    except ValueError:
        return
    raise AssertionError("Dependent rows accepted as independent")


def check_allocations() -> int:
    """Run all tariff and priority combinations and retain refusal counts."""
    counts: Counter[str] = Counter()
    cases = product(
        _profiles(),
        (24, 256, 512, 513, 4096, 4097),
        _PRIORITIES,
        _TARIFFS,
        range(7),
        range(4),
    )
    for (profile, mask), size, priorities, tariff, funds, calls in cases:
        scores, mandatory = priorities
        goals = tuple(
            Goal(evidence=name, value=scores[i], required=i in mandatory)
            for i, name in enumerate(_PRODUCTS)
        )
        mission = Mission(
            profile="discovery_portfolio_v1",
            protocol_sha256=PROTOCOL,
            projection_sha256="b" * 64,
            design=profile,
            samples=size,
            goals=goals,
            prices=tuple(zip(METHODS, tariff, strict=True)),
            available=funds,
            max_calls=calls,
        )
        if not counts:
            _negative_controls(mission)
        counts[_verify(mission, mask)] += 1
    print("portfolio.allocation", PROTOCOL, json.dumps(counts, sort_keys=True))
    return counts.total()
