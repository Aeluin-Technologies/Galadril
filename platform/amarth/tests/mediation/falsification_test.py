"""Exact policy enumeration independent of the binary standardization code."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from fractions import Fraction
from itertools import product

from amarth.experiment import Investigation, Record
from amarth.mediation.binary import decompose, verify
from amarth.observations import Observation, ObservationWindow

type Row = tuple[int, int, int]
type Mediator = Callable[[int, int], int]
type Outcome = Callable[[int, int, int, int], int]


def _observed(mediator: Mediator, outcome: Outcome) -> tuple[Row, ...]:
    return tuple(
        (x, mediator(x, u), outcome(x, mediator(x, u), u, v))
        for x, u, v in product(range(2), range(8), range(8))
    )


def _risk(
    mediator: Mediator, outcome: Outcome, treatment: int, source: int
) -> Fraction:
    # The policy uses its own independent draw. The outcome still receives
    # the individual's original disturbance even when M is overwritten.
    events = sum(
        outcome(treatment, mediator(source, draw), u, v)
        for draw, u, v in product(range(8), repeat=3)
    )
    return Fraction(events, 8**3)


def _window(rows: tuple[Row, ...]) -> ObservationWindow:
    when = datetime(2026, 1, 1, tzinfo=UTC)
    return ObservationWindow(
        start=when,
        end=when + timedelta(days=1),
        bucket=timedelta(days=1),
        observations=tuple(
            Observation(
                observation_id=f"enrollment-{i}",
                graph_node_id="trial",
                observed_at=when,
                observation_type="panel",
                scalar_values={"arm_a": x, "response_a": y, "state_a": m},
            )
            for i, (x, m, y) in enumerate(rows)
        ),
    )


def _trial(
    rows: tuple[Row, ...],
    *,
    hidden: bool = False,
    declare_exchangeability: bool = True,
) -> dict[str, Record]:
    assumptions = [
        "randomized_treatment",
        "consistency",
        "no_interference",
        "iid_sampling",
        "complete_recording",
        "positive_mediator_support",
        "no_treatment_induced_mediator_outcome_confounder",
    ]
    if declare_exchangeability:
        assumptions.append("mediator_exchangeability_given_treatment")
    edges = [("arm", "response"), ("arm", "state"), ("state", "response")]
    if hidden:
        edges.extend([("shared", "state"), ("shared", "response")])
    plan = Investigation.model_validate(
        {
            "version": 1,
            "control": 0.0,
            "intervention": 1.0,
            "treatment": "arm",
            "outcome": "response",
            "variables": [
                {"name": name, "feature": f"panel.{name}"}
                for name in ("response", "arm", "state")
            ],
            "max_samples": len(rows),
            "independent_units": ["a"],
            "graphs": [
                {
                    "name": "trial",
                    "assumptions": assumptions,
                    "latent": ["shared"] if hidden else [],
                    "edges": [
                        {"source": source, "target": target}
                        for source, target in edges
                    ],
                }
            ],
        }
    )
    window = _window(rows)
    issued = decompose(plan, window)
    replayed = verify(plan, window, issued.model_dump_json().encode())
    findings = [
        r for r in replayed.records if r.method == "amarth.binary_mediation"
    ]
    by_kind = {r.kind: r for r in findings}
    assert len(by_kind) == len(findings)
    assert all(r.samples == len(rows) for r in findings)
    return by_kind


def _refusal(records: dict[str, Record], reason: str) -> None:
    assert set(records) == {"identification"}
    result = records["identification"]
    assert result.status == "abstained" and result.detail == reason


def _shift(x: int, u: int) -> int:
    return int(u < (7 if x else 1))


def _interaction(x: int, m: int, _u: int, v: int) -> int:
    return int(v < (5 if x == m else 1))


def _hidden(x: int, _m: int, u: int, v: int) -> int:
    return int(v < (5 if x == _shift(x, u) else 1))


def _confounding() -> None:
    rows = _observed(_shift, _interaction)
    assert rows == _observed(_shift, _hidden)
    baseline, mixed, total, reverse = (
        _risk(_shift, _interaction, x, b)
        for x, b in ((0, 0), (1, 0), (1, 1), (0, 1))
    )
    assert baseline == total == Fraction(9, 16)
    assert reverse == mixed == Fraction(3, 16)
    assert reverse - baseline == -(total - mixed)
    assert all(
        _risk(_shift, _hidden, x, b) == baseline
        for x, b in product(range(2), repeat=2)
    )

    # Replicating the exact table probes the decision logic only. Copies
    # do not provide additional independent evidence about either model.
    panel = rows * 32
    report = _trial(panel)
    assert report["offset"].detail == "opposing_interventional_contrasts"
    for kind, expected in (
        ("total", total - baseline),
        ("direct", mixed - baseline),
        ("indirect", total - mixed),
    ):
        effect = report[kind]
        assert effect.value == float(expected)
        assert effect.lower is not None and effect.upper is not None
        assert effect.lower <= float(expected) <= effect.upper
    _refusal(_trial(panel, hidden=True), "unsupported_mediation_design")
    _refusal(
        _trial(panel, declare_exchangeability=False), "missing_assumptions"
    )


def _unsupported() -> None:
    def sparse(x: int, u: int) -> int:
        return int(x == 0 and u < 4)

    def low(x: int, m: int, _u: int, v: int) -> int:
        return 0 if x and m else int(v < 4)

    def high(x: int, m: int, _u: int, v: int) -> int:
        return 1 if x and m else int(v < 4)

    rows = _observed(sparse, low)
    assert rows == _observed(sparse, high)
    assert _risk(sparse, low, 1, 0) == Fraction(1, 4)
    assert _risk(sparse, high, 1, 0) == Fraction(3, 4)
    _refusal(_trial(rows), "outside_mediator_support")

    dense = _observed(_shift, _interaction)
    for cell in product(range(2), repeat=2):
        without = tuple(row for row in dense if row[:2] != cell)
        _refusal(_trial(without), "outside_mediator_support")

    rare = tuple(row for row in dense * 32 if row[:2] != (1, 0)) + ((1, 0, 0),)
    result = _trial(rare)
    assert result["identification"].status == "identified"
    assert result["offset"].detail == "inconclusive_offset"
    for kind in ("indirect", "direct"):
        component = result[kind]
        assert component.lower is not None and component.upper is not None
        assert component.lower < 0 < component.upper


if __name__ == "__main__":
    _confounding()
    _unsupported()
