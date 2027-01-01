"""Calibrate conditional acquisitions on disjoint source components."""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction

from amarth.knowledge.acquisition import Offer, Problem, evaluate
from amarth.knowledge.diagnosis import Interval, diagnose

_PRICE = Fraction(1, 100)
_CELLS = (
    ("lag", "unique"),
    ("lag", "open"),
    ("flow", "same"),
    ("flow", "opposite"),
    ("flow", "open"),
)


@dataclass(frozen=True, slots=True, repr=False)
class Sample:
    """One anonymous training link, including unavailable measurements."""

    block: int
    truth: int
    current: int
    pcmci: int
    old: int


@dataclass(frozen=True, slots=True)
class Policy:
    """Exact response table in proposal correctness coordinates."""

    view: str
    stratum: str
    p: Fraction
    q0: Fraction
    q1: Fraction
    epsilon: Fraction
    low0: Fraction
    high0: Fraction
    low1: Fraction
    high1: Fraction
    no: Fraction
    yes: Fraction
    nominal: bool
    guard: bool

    def encode(self) -> str:
        """Freeze rational estimates, both responses and the two purchase bits."""
        return (
            "\t".join(
                map(
                    str,
                    (
                        self.view,
                        self.stratum,
                        self.p,
                        self.q0,
                        self.q1,
                        self.epsilon,
                        self.low0,
                        self.high0,
                        self.low1,
                        self.high1,
                        self.no,
                        self.yes,
                        int(self.nominal),
                        int(self.guard),
                    ),
                )
            )
            + "\n"
        )


def views(current: int, pcmci: int) -> tuple[tuple[str, str, int], ...]:
    """Describe each usable initial proposal without history or reference."""
    if current < 0 or pcmci == -2:
        return ()
    if pcmci == -1:
        return (("lag", "open", 1), ("flow", "open", current))
    label = "same" if current == pcmci else "opposite"
    return (("lag", "unique", pcmci), ("flow", label, current))


def split(samples: tuple[Sample, ...]) -> set[int]:
    """Assign the prior side before selecting complete measurements."""
    sizes = Counter(s.block for s in samples)
    if set(sizes) != set(range(len(sizes))):
        raise ValueError("Noncontiguous component roster")
    prior: set[int] = set()
    balance = 0
    for block in sorted(sizes, key=lambda b: (-sizes[b], b)):
        if balance <= 0:
            prior.add(block)
            balance += sizes[block]
        else:
            balance -= sizes[block]
    return prior


@dataclass(frozen=True, slots=True)
class _Range:
    center: Fraction
    low: Fraction
    high: Fraction


def _estimate(rows: list[tuple[int, bool]]) -> _Range:
    if not rows:
        return _Range(Fraction(1, 2), Fraction(0), Fraction(1))
    hits = Counter(b for b, success in rows if success)
    sizes = Counter(b for b, _ in rows)
    top, bottom = 2 * hits.total() + 1, 2 * len(rows) + 2
    estimates = [Fraction(top, bottom)]
    estimates.extend(
        Fraction(top - 2 * hits[b], bottom - 2 * n) for b, n in sizes.items()
    )
    return _Range(estimates[0], min(estimates), max(estimates))


def _policy(
    view: str, label: str, prior: _Range, false: _Range, true: _Range
) -> Policy:
    p, q0, q1 = prior.center, false.center, true.center
    epsilon = max((p - prior.low) / p, (prior.high - p) / (1 - p))
    offer = Offer("archive", ("older",), _PRICE, (q0, q1))
    interval = Interval(
        offer.key, (false.low, true.low), (false.high, true.high)
    )
    problem = Problem((1 - p, p), (0, 1), (offer,), _PRICE, ("present",))
    nominal = evaluate(problem)
    guarded = diagnose(problem, (), (interval,), epsilon, None)
    if not guarded.supported:
        raise ValueError("Unsupported initial distribution")
    return Policy(
        view,
        label,
        p,
        q0,
        q1,
        epsilon,
        false.low,
        false.high,
        true.low,
        true.high,
        evaluate(problem, ((offer.key, False),)).probabilities[1],
        evaluate(problem, ((offer.key, True),)).probabilities[1],
        nominal.next_key is not None,
        guarded.review.next_key is not None,
    )


def fit(samples: tuple[Sample, ...]) -> tuple[Policy, ...]:
    """Learn only on Bavaria. Empty full cells retain complete uncertainty."""
    prior = split(samples)
    policies: list[Policy] = []
    for view, label in _CELLS:
        base: list[tuple[int, bool]] = []
        conditional: tuple[list[tuple[int, bool]], list[tuple[int, bool]]] = (
            [],
            [],
        )
        for s in samples:
            if s.old < 0:
                continue
            for name, stratum, proposal in views(s.current, s.pcmci):
                if (name, stratum) != (view, label):
                    continue
                correct = s.truth == proposal
                if s.block in prior:
                    base.append((s.block, correct))
                else:
                    conditional[int(correct)].append(
                        (s.block, proposal == s.old)
                    )
        policies.append(
            _policy(
                view,
                label,
                _estimate(base),
                _estimate(conditional[0]),
                _estimate(conditional[1]),
            )
        )
    return tuple(policies)
