"""Numerical oracles for learning from observed decisions."""

from pathlib import Path
from statistics import median
from time import perf_counter_ns

import pytest
from amarth.decision import PairedPolicy, bind_method, calibration, evaluate
from amarth.decision_contract import (
    RANDOMIZATION,
    Arm,
    DecisionProtocol,
    Evaluation,
    Forecast,
    Observation,
    Revision,
)


def test_forecast_does_not_replace_frequency() -> None:
    report = calibration(0.9, (True, True, False, False) * 10)
    assert report.forecast == 0.9
    assert report.frequency == 0.5
    assert report.brier == pytest.approx((0.81 + 0.01) / 2)
    assert report.lower < 0.5 < report.upper < report.forecast
    assert report.miscalibrated


def test_frequency_uncertainty_and_label_symmetry() -> None:
    for size in (2, 4, 8, 16, 32):
        for hits in range(size + 1):
            flags = (True,) * hits + (False,) * (size - hits)
            forward = calibration(0.25, flags)
            reverse = calibration(0.75, tuple(not x for x in flags))
            assert 0 <= forward.lower <= forward.frequency <= forward.upper <= 1
            assert forward.brier == reverse.brier
            assert forward.upper == pytest.approx(1 - reverse.lower)
            assert forward.miscalibrated == reverse.miscalibrated


NODE = "a" * 32
DESIGN = DecisionProtocol(
    indicator="quality",
    population="study",
    nodes=(NODE,),
    objective="max",
    threshold=1,
    horizon_ms=1000,
    grace_ms=0,
    design="randomized",
    assumptions=RANDOMIZATION,
    cost_weight=1,
    method="paired_policy",
    method_version="1",
)
FORECASTS = (
    Forecast(
        node=NODE,
        depth=0,
        candidate="reference",
        mean=2,
        probability=None,
        cost=0,
        origin="validation",
    ),
    Forecast(
        node=NODE,
        depth=0,
        candidate="c1",
        mean=3,
        probability=0.9,
        cost=1,
        origin="validation",
    ),
)


def trial(reverse: bool = False) -> tuple[Observation, ...]:
    """Net gain +3 in A, -3 in B. The two constant policies tie."""
    arms: tuple[Arm, ...] = ("reference", "chosen")
    return tuple(
        Observation(
            unit=f"{context}_{arm}_{i}",
            node=NODE,
            context=context,
            arm=arm,
            at_ms=i + 1,
            value=2
            if arm == "reference"
            else (6 if ((context == "A") != reverse) else 0),
            propensity=0.5,
        )
        for context in ("A", "B")
        for arm in arms
        for i in range(8)
    )


def test_known_optimal_rule_and_policy_reversal() -> None:
    data = trial()
    train = evaluate(DESIGN, FORECASTS, "c1", 1, data, None)
    assert train.effect == 1 and train.se == 0
    assert train.voi == 1.5
    assert [p.value for p in train.policies] == [2, 2, 3.5]
    assert [p.regret for p in train.policies] == [1.5, 1.5, 0]
    assert train.proposal and train.review == "pending"
    assert [r.effect for r in train.proposal.rules] == [4, -2]
    assert train.mechanism_gain is None
    assert (
        evaluate(DESIGN, FORECASTS, "c1", 1, tuple(reversed(data)), None)
        == train
    )
    for reverse in (True, False):
        fresh = tuple(
            r.model_copy(
                update={"at_ms": r.at_ms + 1001, "unit": "new_" + r.unit}
            )
            for r in trial(reverse)
        )
        report = evaluate(DESIGN, FORECASTS, "c1", 1, fresh, train.proposal)
        assert not report.proposal and report.stage == "validation"
        assert report.review == ("degraded" if reverse else "improved")
        assert report.policies[-1].gain == (-1.5 if reverse else 1.5)
        assert report.mechanism_gain == (-3 if reverse else 3)
        assert report.brier_gain is not None and report.brier_gain > 0


def test_causal_abstention_preserves_distinct_prediction_errors() -> None:
    first, *others = trial()
    for change in (
        {"propensity": 0},
        {"propensity": None},
        {"propensity": 0.3},
        {"late": True},
        {"value": None},
    ):
        rows = (first.model_copy(update=change), *others)
        report = evaluate(DESIGN, FORECASTS, "c1", 1, rows, None)
        assert report.status == "abstained" and report.reasons
        assert report.predictions and not report.policies
        assert report.effect is None and not report.proposal
    assert evaluate(DESIGN, FORECASTS, "c1", 0.5, trial(), None).effect is None
    ordinary = DESIGN.model_copy(update={"design": "observational"})
    assert evaluate(ordinary, FORECASTS, "c1", 1, trial(), None).effect is None


def test_duplicate_units_and_ambiguous_methods_fail_closed() -> None:
    rows = trial()
    with pytest.raises(ValueError):
        evaluate(DESIGN, FORECASTS, "c1", 1, (*rows, rows[0]), None)
    with pytest.raises(ValueError):
        bind_method(DESIGN, (bind_method(DESIGN),))
    with pytest.raises(ValueError):
        bind_method(DESIGN.model_copy(update={"method_version": "future"}))


def test_two_scales_are_never_silently_substituted() -> None:
    secondary = "b" * 32
    design = DESIGN.model_copy(
        update={"nodes": (NODE, secondary), "objective": "min"}
    )
    forecasts = FORECASTS + tuple(
        f.model_copy(update={"node": secondary, "depth": 1}) for f in FORECASTS
    )
    incomplete = evaluate(design, forecasts, "c1", 1, trial(), None)
    assert "missing_scope" in incomplete.reasons
    rows = trial() + tuple(
        r.model_copy(update={"node": secondary, "unit": "local_" + r.unit})
        for r in trial()
    )
    train = evaluate(design, forecasts, "c1", 1, rows, None)
    assert {p.depth for p in train.predictions} == {0, 1}
    assert [p.value for p in train.policies] == [-4, -2, -1.5]
    assert train.voi == 0.5 and train.proposal
    shifted = tuple(
        r.model_copy(
            update={
                "unit": "new_" + r.unit,
                "at_ms": r.at_ms + 1001,
                "context": "Z" if r.context == "A" else "B",
            }
        )
        for r in rows
    )
    report = evaluate(design, forecasts, "c1", 1, shifted, train.proposal)
    assert report.review == "abstained" and "context_shift" in report.reasons
    assert report.experiment and "context_shift" in report.experiment.gaps
    assert not report.policies and not report.proposal


def test_conditional_effect_standard_error_is_not_forecast_error() -> None:
    # Each arm has two independent observations, sample variance two.
    rows = tuple(
        row.model_copy(update={"value": float(2 * (row.at_ms - 1))})
        for row in trial()
        if row.at_ms <= 2 and row.context == "A"
    )
    result = evaluate(DESIGN, FORECASTS, "c1", 1, rows, None)
    assert result.se == pytest.approx(2**0.5)
    assert result.experiment and result.experiment.minimum_per_arm == 2
    assert result.effect == 0
    assert result.policies[-1].gain == 1
    assert result.predictions[0].mae == 2
    assert result.proposal
    future = tuple(
        r.model_copy(update={"unit": "v_" + r.unit, "at_ms": r.at_ms + 1001})
        for r in rows
    )
    score = evaluate(DESIGN, FORECASTS, "c1", 1, future, result.proposal)
    assert score.review == "inconclusive"
    assert score.mae_gain == 0.5


def test_forward_evaluation_measurement() -> None:
    """Time one warm training and evaluation sequence with 128 distinct units."""
    data = trial() + tuple(
        row.model_copy(update={"unit": "b_" + row.unit}) for row in trial()
    )
    future = tuple(
        row.model_copy(
            update={"at_ms": row.at_ms + 1001, "unit": "v_" + row.unit}
        )
        for row in data
    )
    expected = evaluate(DESIGN, FORECASTS, "c1", 1, data, None)
    assert expected.proposal
    score = evaluate(DESIGN, FORECASTS, "c1", 1, future, expected.proposal)
    durations: list[float] = []
    for _ in range(31):
        start = perf_counter_ns()
        learning = evaluate(DESIGN, FORECASTS, "c1", 1, data, None)
        validation = evaluate(
            DESIGN, FORECASTS, "c1", 1, future, learning.proposal
        )
        durations.append((perf_counter_ns() - start) / 1e6)
        assert learning == expected and validation == score
    print(
        "decision_learning_ms",
        "median",
        median(durations),
        "p95",
        sorted(durations)[29],
        "max",
        max(durations),
        "repetitions",
        len(durations),
    )


class _BalancedTrial:
    """Example deployed adapter requiring equal assignment probabilities."""

    contract = PairedPolicy.contract.model_copy(
        update={
            "name": "balanced_trial",
            "requirements": (
                *PairedPolicy.contract.requirements,
                "balanced_assignment",
            ),
        }
    )

    def __init__(self) -> None:
        self.substitute: Evaluation | None = None

    def supports(self, protocol: DecisionProtocol) -> bool:
        return protocol.design == "randomized"

    def evaluate(
        self,
        protocol: DecisionProtocol,
        forecasts: tuple[Forecast, ...],
        candidate: str,
        fraction: float,
        samples: tuple[Observation, ...],
        revision: Revision | None,
    ) -> Evaluation:
        if self.substitute is not None:
            return self.substitute
        if any(s.propensity != 0.5 for s in samples):
            return Evaluation(
                method=self.contract,
                stage="validation" if revision else "learning",
                status="abstained",
                reasons=("unbalanced_assignment",),
                count=len(samples),
                missing=sum(s.value is None for s in samples),
                late=sum(s.late for s in samples),
                predictions=(),
                failures=(),
                revisions=("experiment",),
                review="abstained",
            )
        return (
            PairedPolicy()
            .evaluate(
                protocol, forecasts, candidate, fraction, samples, revision
            )
            .model_copy(update={"method": self.contract})
        )


def test_deployed_adapter_controls_scope_but_not_version_or_holdout_boundary() -> (
    None
):
    method = _BalancedTrial()
    design = DESIGN.model_copy(update={"method": method.contract.name})
    with pytest.raises(ValueError):
        bind_method(design)
    with pytest.raises(ValueError):
        bind_method(
            design.model_copy(update={"design": "observational"}), (method,)
        )
    biased = tuple(s.model_copy(update={"propensity": 0.2}) for s in trial())
    refusal = evaluate(design, FORECASTS, "c1", 1, biased, None, (method,))
    assert refusal.reasons == ("unbalanced_assignment",)
    result = evaluate(design, FORECASTS, "c1", 1, trial(), None, (method,))
    assert result.proposal and result.proposal.method == method.contract.name
    fresh = tuple(
        s.model_copy(update={"unit": "new_" + s.unit, "at_ms": s.at_ms + 1001})
        for s in trial()
    )
    method.substitute = result.model_copy(update={"stage": "validation"})
    with pytest.raises(ValueError, match="Invalid method output"):
        evaluate(design, FORECASTS, "c1", 1, fresh, result.proposal, (method,))
    method.substitute = result.model_copy(
        update={"method": PairedPolicy.contract}
    )
    with pytest.raises(ValueError, match="Invalid method output"):
        evaluate(design, FORECASTS, "c1", 1, trial(), None, (method,))


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [
                __file__,
                "--import-mode=importlib",
                "--capture=no",
                f"--rootdir={Path(__file__).parent}",
            ]
        )
    )
