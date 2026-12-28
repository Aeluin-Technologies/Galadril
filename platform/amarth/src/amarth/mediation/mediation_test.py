"""Development controls for cancellation in a randomized binary study."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import product, repeat
from math import isclose

import pandas as pd
from amarth.experiment import Investigation, Record, Report, Scope
from amarth.mediation import binary
from amarth.mediation.binary import decompose, estimate_frame, verify
from amarth.observations import Observation, ObservationWindow
from amarth.structural import AdditiveModel
from amarth.study import investigate

# Fixed sample frequencies in (X, M) order. With P(M=1|X) = 1/4 or
# 3/4, both observed arm risks are 0.55. Reassigning treated units to
# the control mediator distribution instead yields 0.75*0.1+0.25*0.7.
_CELLS = ((30, 15), (10, 7), (10, 1), (30, 21))


def _rows(multiplier: int) -> list[tuple[int, int, int]]:
    rows: list[tuple[int, int, int]] = []
    for index, (total, events) in enumerate(_CELLS):
        x, m = divmod(index, 2)
        rows.extend(repeat((x, m, 1), multiplier * events))
        rows.extend(repeat((x, m, 0), multiplier * (total - events)))
    return rows


def _study(multiplier: int) -> Scope:
    plan = Investigation.model_validate(
        {
            "version": 1,
            "variables": [{"name": n, "feature": f"trial.{n}"} for n in "xmy"],
            "treatment": "x",
            "outcome": "y",
            "control": 0.0,
            "intervention": 1.0,
            "graphs": [
                {
                    "name": "binary",
                    "edges": [
                        {"source": a, "target": b}
                        for a, b in ("xm", "xy", "my")
                    ],
                    "assumptions": [
                        "randomized_treatment",
                        "consistency",
                        "no_interference",
                        "iid_sampling",
                        "complete_recording",
                        "mediator_exchangeability_given_treatment",
                        "no_treatment_induced_mediator_outcome_confounder",
                        "positive_mediator_support",
                    ],
                }
            ],
            "max_samples": multiplier * 80,
            "independent_units": ["unit"],
        }
    )
    frame = pd.DataFrame(
        _rows(multiplier), columns=["x", "m", "y"], dtype=float
    )
    return Scope(plan, 1, frame, plan.graphs[0])


def _check_effects(records: tuple[Record, ...]) -> None:
    for kind, expected in (
        ("total", 0.0),
        ("direct", -0.30),
        ("indirect", 0.30),
    ):
        (effect,) = [row for row in records if row.kind == kind]
        assert effect.value is not None
        print(kind, effect.value, expected, flush=True)
        assert isclose(effect.value, expected, abs_tol=1e-10)
        assert effect.lower is not None and effect.upper is not None
        assert effect.lower <= expected <= effect.upper


def _observations() -> ObservationWindow:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    step = timedelta(seconds=1)
    return ObservationWindow(
        start=start,
        end=start + step,
        bucket=step,
        observations=tuple(
            Observation(
                observation_id=str(i),
                graph_node_id="trial",
                observation_type="trial",
                observed_at=start,
                scalar_values={
                    "x_unit": float(x),
                    "m_unit": float(m),
                    "y_unit": float(y),
                },
            )
            for i, (x, m, y) in enumerate(_rows(1))
        ),
    )


def _response(x: int, m: int, v: int) -> int:
    return int(v < ((5, 7), (1, 7))[x][m])


def _witness() -> None:
    """Compare two latent laws with identical factual units and different policies."""
    law_a: list[tuple[int, int, int]] = []
    law_b: list[tuple[int, int, int]] = []
    for x, u, v in product(range(2), range(4), range(10)):
        m = int(u < 1 + 2 * x)
        law_a.append((x, m, _response(x, m, v)))
        law_b.append((x, m, _response(x, int(u < 1 + 2 * x), v)))
    assert law_a == law_b
    assert sorted(law_a) == sorted(
        (i // 2, i % 2, int(v < n))
        for i, (size, n) in enumerate(_CELLS)
        for v in range(size)
    )
    pairs = tuple(product(range(4), range(4), range(10)))
    # Law A uses an independent control-arm mediator draw. In B, U
    # directly affects Y and replacing the observed M has no effect.
    assert sum(_response(1, int(draw < 1), v) for draw, _, v in pairs) == 40
    assert sum(_response(1, int(u < 3), v) for _, u, v in pairs) == 88


def _check_refusals() -> None:
    scope = _study(1)
    assert scope.graph is not None
    graph = scope.graph
    latent = graph.model_dump()
    latent["latent"] = ["u"]
    latent["edges"] = [
        *graph.edges,
        {"source": "u", "target": "m"},
        {"source": "u", "target": "y"},
    ]
    for change in (
        latent,
        {"status": "invalidated"},
        *(
            {"assumptions": tuple(a for a in graph.assumptions if a != omit)}
            for omit in graph.assumptions
        ),
    ):
        plan = Investigation.model_validate(
            {
                **scope.plan.model_dump(),
                "graphs": [{**graph.model_dump(), **change}],
            }
        )
        (row,) = estimate_frame(replace(scope, graph=plan.graphs[0], plan=plan))
        assert row.status == "abstained" and row.value is None

    for frame in (
        scope.frame.iloc[:-1],
        scope.frame.assign(m=scope.frame["x"]),
        scope.frame.assign(m=0.5),
        scope.frame.assign(y=float("nan")),
    ):
        (row,) = estimate_frame(replace(scope, frame=frame))
        assert row.status == "abstained" and row.value is None

    window = _observations()
    assert "BinaryMediation" not in vars(binary)
    assert not hasattr(estimate_frame, "contract")
    for records in (
        window.observations[:-1],
        (*window.observations[:-1], window.observations[0]),
        (*window.observations, window.observations[0]),
    ):
        try:
            decompose(
                scope.plan, window.model_copy(update={"observations": records})
            )
        except ValueError as error:
            assert str(error) in {
                "Missing or repeated sampling record",
                "Unexpected enrollment count",
            }
        else:
            raise AssertionError("Expected complete unique sample")


def _check_estimation() -> None:
    scope = _study(100)
    # Diagnostic under deliberate interaction misspecification. The
    # study router would require an explicit linearity assumption.
    baseline = AdditiveModel().evaluate(scope)
    for kind, expected in (
        ("total", 0.0),
        ("direct", -0.20),
        ("indirect", 0.20),
    ):
        (old,) = [r.value for r in baseline if r.kind == kind]
        assert old is not None and isclose(old, expected, abs_tol=1e-10)
    records = estimate_frame(scope)
    _check_effects(records)
    assert records[-1].detail == "opposing_interventional_contrasts"
    assert (
        estimate_frame(replace(scope, frame=scope.frame.iloc[::-1])) == records
    )
    inverted = estimate_frame(
        replace(
            scope,
            frame=scope.frame.assign(
                y=[1 - value for _, _, value in _rows(100)]
            ),
        )
    )
    assert inverted[-1] == records[-1]
    for original, reverse in zip(records[1:4], inverted[1:4], strict=True):
        assert original.value is not None and reverse.value is not None
        assert isclose(original.value, -reverse.value, abs_tol=1e-10)
    for frame in (
        scope.frame.assign(y=0),
        scope.frame.assign(y=scope.frame["x"]),
    ):
        result = estimate_frame(replace(scope, frame=frame))
        assert result[-1].detail == "inconclusive_offset"

    small = _study(1)
    report = decompose(small.plan, _observations())
    assert Report.model_validate_json(report.model_dump_json()) == report
    _check_effects(report.records)
    assert report.records[-1].detail == "inconclusive_offset"


def _check_replay() -> None:
    scope = _study(1)
    window = _observations()
    report = decompose(scope.plan, window)
    assert (
        verify(scope.plan, window, report.model_dump_json().encode()) == report
    )

    class Substituted:
        contract = report.methods[-1]

        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            return tuple(
                r.model_copy(update={"value": 0.0}) if r.kind == "direct" else r
                for r in estimate_frame(scope)
            )

    # A self-consistent extension report can still assert a forged direct
    # effect or reuse an observation. Neither archive passes source replay.
    for original in (
        window,
        window.model_copy(
            update={
                "observations": (
                    *window.observations[:-1],
                    window.observations[0],
                )
            }
        ),
    ):
        substitute = investigate(scope.plan, original, methods=(Substituted(),))
        assert any(
            row.kind == "direct" and row.value == 0.0
            for row in substitute.records
        )
        archive = substitute.model_dump_json().encode()
        assert Report.model_validate_json(archive) == substitute
        try:
            verify(scope.plan, original, archive)
        except ValueError as error:
            assert str(error) == (
                "Mediation replay mismatch"
                if original is window
                else "Missing or repeated sampling record"
            )
        else:
            raise AssertionError("Trusted a self-consistent substitution")


if __name__ == "__main__":
    _witness()
    _check_refusals()
    _check_estimation()
    _check_replay()
