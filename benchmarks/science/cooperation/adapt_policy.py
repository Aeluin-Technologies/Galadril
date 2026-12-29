"""Outcome-blind, audit-weighted forecasts for a paired study only.

All experts use the same twelve current confirmations, scored once per
expert. Their mixture defines a marginal prediction rule, without claiming
a joint posterior across records or updating any persistent identity.
"""

from dataclasses import dataclass
from math import exp, fsum, log
from math import pow as power

type Vector = tuple[float, ...]
_TEMPERATURES = (0.0, 0.25, 0.5, 1.0, 2.0)
BASE = (
    "first",
    "limited",
    "history",
    "challenge",
    "critical",
    "current",
    "draws",
    "conditional",
    "exact",
    "calibrated",
    "adaptive",
    "without_li",
    "without_history",
)


@dataclass(frozen=True, slots=True)
class Channel:
    """Ordered audit and trial probabilities from one admissible source."""

    flat: Vector
    limited: Vector
    draws: Vector
    conditional: Vector
    exact: Vector

    def __post_init__(self) -> None:
        for values in (
            self.flat,
            self.limited,
            self.draws,
            self.conditional,
            self.exact,
        ):
            if (
                type(values) is not tuple
                or len(values) != 24
                or any(type(p) is not float or not 0 <= p <= 1 for p in values)
            ):
                raise ValueError("Invalid source probability vector")


@dataclass(frozen=True, slots=True)
class Weight:
    """Mixture mass on the historical source, aligned feature set, LI and neutral forecast."""

    historical: float
    aligned: float
    collective: float
    neutral: float


@dataclass(frozen=True, slots=True)
class Choice:
    """Only trial rows remain after scoring independent audit subjects."""

    forecasts: dict[str, Vector]
    weights: dict[str, Weight]


def _scale(p: float, t: float) -> float:
    """Calibrate log odds. Zero slope gives the fair assignment law."""
    if t == 0:
        return 0.5
    if t == 1 or p in (0, 1):
        return p
    a = power(p, t)
    return a / (a + power(1 - p, t))


@dataclass(frozen=True, slots=True)
class _Expert:
    source: int
    model: str
    slope: float
    predictions: Vector
    log_weight: float


def _evidence(values: Vector, audits: tuple[int, ...]) -> float:
    """Use one predictive score per confirmation with finite endpoint penalties."""
    return fsum(
        log((0.5 + 8192 * (p if y else 1 - p)) / 8193)
        for p, y in zip(values[:12], audits, strict=True)
    )


def _combine(experts: list[_Expert], history: int) -> tuple[Vector, Weight]:
    high = max(e.log_weight for e in experts)
    odds = tuple(exp(e.log_weight - high) for e in experts)
    total = fsum(odds)
    terms = tuple(zip(experts, odds, strict=True))
    forecast = tuple(
        fsum(w * e.predictions[i] for e, w in terms) / total for i in range(12)
    )
    return forecast, Weight(
        fsum(w for e, w in terms if e.source == history) / total,
        fsum(w for e, w in terms if e.model != "limited") / total,
        fsum(w for e, w in terms if e.model == "exact") / total,
        fsum(w for e, w in terms if e.slope == 0) / total,
    )


def choose(
    sources: tuple[Channel, Channel],
    history: int,
    challenge: int,
    tied: bool,
    audits: tuple[int, ...],
) -> Choice:
    """Freeze the thirteen identity forecasts before receiving any trial response.

    The history arms use prior odds 4 to 1 unless historical counts tie.
    Current-only arms start from equal odds. Fixed source and fixed model
    references share all admissible inputs. The outcome model receives
    only the held-out probabilities.

    Raises:
        ValueError: Invalid source selection, audit label or forecast.
    """
    if (
        type(sources) is not tuple
        or len(sources) != 2
        or not all(type(s) is Channel for s in sources)
        or type(tied) is not bool
        or any(
            type(x) is not int or x not in (0, 1) for x in (history, challenge)
        )
        or type(audits) is not tuple
        or len(audits) != 12
        or any(type(x) is not int or x not in (0, 1) for x in audits)
    ):
        raise ValueError("Invalid audit or source")

    past = sources[history]
    forecasts = {
        "first": sources[0].flat[12:],
        "limited": past.limited[12:],
        "history": past.flat[12:],
        "challenge": sources[challenge].flat[12:],
        "draws": past.draws[12:],
        "conditional": past.conditional[12:],
        "exact": past.exact[12:],
    }
    weights: dict[str, Weight] = {}
    experts: list[_Expert] = []
    for i, channel in enumerate(sources):
        for model, raw in (
            ("flat", channel.flat),
            ("limited", channel.limited),
            ("exact", channel.exact),
        ):
            for slope in _TEMPERATURES:
                scores = tuple(_scale(v, slope) for v in raw)
                experts.append(
                    _Expert(
                        i, model, slope, scores[12:], _evidence(scores, audits)
                    )
                )

    def route(name: str, pool: list[_Expert], *, borrow: bool) -> None:
        adjusted = [
            _Expert(
                e.source,
                e.model,
                e.slope,
                e.predictions,
                e.log_weight
                + (
                    log(4.0)
                    if borrow and not tied and e.source == history
                    else 0.0
                ),
            )
            for e in pool
        ]
        forecasts[name], weights[name] = _combine(adjusted, history)

    flat = [e for e in experts if e.model == "flat" and e.slope == 1]
    route("critical", flat, borrow=True)
    route("current", flat, borrow=False)
    route(
        "calibrated",
        [e for e in experts if e.model == "exact" and e.source == history],
        borrow=False,
    )
    route("adaptive", experts, borrow=True)
    route("without_li", [e for e in experts if e.model != "exact"], borrow=True)
    route("without_history", experts, borrow=False)
    if set(forecasts) != set(BASE) or any(
        not 0 <= v <= 1 for values in forecasts.values() for v in values
    ):
        raise ValueError("Unexpected policy output")
    return Choice({key: forecasts[key] for key in BASE}, weights)
