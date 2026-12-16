"""Known alternatives, finite-sample nulls and failure paths for discovery."""

from math import exp, nextafter
from pathlib import Path
from random import Random
from statistics import fmean, median
from time import perf_counter

import pytest
from galadril_inference.models.discovery import (
    DistributionShift,
    GroupDisparity,
    RobustOutlier,
    SlopeBreak,
    ThresholdForecast,
)
from galadril_inference.partition.contracts import (
    Finding,
    Plan,
    Report,
    Snapshot,
)
from galadril_inference.partition.discovery import DiscoveryModel
from galadril_inference.partition.execution import execute


def _report(
    model: DiscoveryModel,
    values: list[float],
    *,
    temporal: bool = False,
    parameters: dict[str, object] | None = None,
    groups: int = 2,
) -> Report:
    plan = Plan.model_validate(
        {
            "features": ["reading", "tick"] if temporal else ["reading"],
            "version": "1.0.0",
            "axes": [{"field": "region", "kind": "category"}],
            "discovery": {
                "series": "screen",
                "parameters": parameters or {},
                "max_axes": 1,
                "max_depth": 1,
            },
        }
    )
    rows = Snapshot.model_validate(
        [
            {"reading": v, "tick": t, "region": str(t * groups // len(values))}
            for t, v in reversed(list(enumerate(values)))
        ]
    )
    report = execute(model, plan, rows)
    assert report.discovery is not None
    return report


def _scan(
    model: DiscoveryModel,
    values: list[float],
    *,
    temporal: bool = False,
    parameters: dict[str, object] | None = None,
    groups: int = 2,
) -> tuple[Finding, ...]:
    result = _report(
        model, values, temporal=temporal, parameters=parameters, groups=groups
    )
    assert result.discovery is not None
    return result.discovery.findings


@pytest.mark.parametrize("sign", [-1, 1])
def test_inexact_integer_measurements_and_thresholds_fail_closed(
    sign: int,
) -> None:
    inexact = sign * (2**53 + 1)
    with pytest.raises(ValueError, match="binary64"):
        _scan(RobustOutlier(), [0.0] * 7 + [inexact])
    with pytest.raises(ValueError, match="binary64"):
        _scan(GroupDisparity(), [1.0] * 16, parameters={"threshold": inexact})
    exact = sign * (2**53 + 2)
    (signal,) = _scan(RobustOutlier(), [0.0] * 7 + [exact])
    assert signal.evidence["peak"] == exact


def test_probability_near_one_cannot_establish_certainty() -> None:
    almost_one = nextafter(1.0, 0.0)
    for cutoff, expected in ((1.0, False), (almost_one, True)):
        results = _scan(
            ThresholdForecast(),
            [1.0] * 128,
            temporal=True,
            parameters={"horizon": 128, "cutoff": cutoff},
        )
        assert results
        for result in results:
            assert result.probability == almost_one
            assert result.active is expected


@pytest.mark.parametrize("offset", [-1e16, 0.0, 1e16])
def test_exact_linear_trend_is_invariant_to_offset(offset: float) -> None:
    (result,) = _scan(
        SlopeBreak(), [offset + 2 * t for t in range(8)], temporal=True
    )
    assert not result.active and result.value == 0
    assert result.evidence["before"] == result.evidence["after"] == 2


def test_modified_score_and_artifact(tmp_path: Path) -> None:
    model = RobustOutlier()
    model.download(str(tmp_path))
    model.load(str(tmp_path))
    with pytest.raises(ValueError):
        GroupDisparity().load(str(tmp_path))
    for scale in (0.25, 1.0, 12.0):
        (alarm,) = _scan(
            model, [scale * v + 10 for v in (1, 2, 3, 4, 5, 6, 7, 100)]
        )
        assert alarm.active and alarm.kind == "score" and alarm.p_value is None
        assert alarm.evidence["median"] == 4.5 * scale + 10
        assert alarm.value == pytest.approx(0.67448975 * 95.5 / 2)
    (flat,) = _scan(model, [5.0] * 8)
    assert not flat.active and flat.value == 0


def test_change_in_slope_with_unordered_input() -> None:
    measures = [float(t) if t < 10 else 20.0 - t for t in range(20)]
    findings = _scan(SlopeBreak(), measures, temporal=True)
    (change,) = [x for x in findings if x.active]
    assert change.kind == "score"
    assert (
        change.evidence["change"] == -2 and change.evidence["break_tick"] == 10
    )
    assert change.probability is None
    assert not any(
        x.active
        for x in _scan(
            SlopeBreak(), [3.0 * t + 2 for t in range(20)], temporal=True
        )
    )


@pytest.mark.parametrize("model", [DistributionShift(), GroupDisparity()])
def test_complement_and_adjustment(model: DiscoveryModel) -> None:
    signals = _scan(model, [0.0] * 64 + [1.0] * 64)
    assert len(signals) == 2 and all(signal.active for signal in signals)
    expected = (
        4 * exp(-32) if isinstance(model, DistributionShift) else 2 * exp(-64)
    )
    for result in signals:
        assert result.kind == "test" and result.probability is None
        assert result.p_value is not None
        assert result.p_value == pytest.approx(expected, abs=0)
        assert (
            result.adjusted_p is not None
            and result.adjusted_p == 2 * result.p_value
        )
        assert result.evidence["n"] == result.evidence["m"] == 64
    constant = _scan(model, [1.0] * 128)
    assert all(not result.active and result.p_value == 1 for result in constant)


def test_distribution_shift_detects_changed_spread_at_constant_mean() -> None:
    changes = _scan(DistributionShift(), [-1.0, 1.0] * 100 + [-5.0, 5.0] * 100)
    assert len(changes) == 2 and all(
        signal.value == 0.5 and signal.active for signal in changes
    )


@pytest.mark.parametrize("event", ["risk", "opportunity"])
def test_predicts_at_least_one_crossing(event: str) -> None:
    (result,) = _scan(
        ThresholdForecast(),
        [2.0] * 8,
        temporal=True,
        parameters={"threshold": 1, "horizon": 2, "event": event},
    )
    assert result.active and result.kind == "prediction"
    assert result.phenomenon == event
    assert result.probability == pytest.approx(54 / 55)
    assert result.p_value is None and result.adjusted_p is None
    (reverse,) = _scan(
        ThresholdForecast(),
        [2.0] * 8,
        temporal=True,
        parameters={"threshold": 1, "direction": "below"},
    )
    assert not reverse.active and reverse.probability == pytest.approx(0.1)


@pytest.mark.parametrize(
    "parameters",
    [
        {"horizon": False},
        {"horizon": 1.5},
        {"horizon": 129},
        {"direction": "rising"},
        {"unit": 0},
        {"cutoff": -1},
        {"event": "causal"},
    ],
)
def test_bad_parameters_are_rejected(parameters: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _scan(
            ThresholdForecast(), [0.0] * 8, temporal=True, parameters=parameters
        )


def test_overlapping_memberships_keep_the_complement_disjoint() -> None:
    plan = Plan.model_validate(
        {
            "features": ["x"],
            "version": "1.0.0",
            "axes": [
                {"field": "peers", "kind": "relation"},
                {"field": "tick", "kind": "time", "width": 2, "stride": 1},
            ],
            "discovery": {"series": "screen", "max_depth": 1, "max_axes": 2},
        }
    )
    rows = Snapshot.model_validate(
        [
            {
                "x": float(i == 0),
                "tick": i,
                "peers": ["north", "west", "west"]
                if i == 0
                else ["west"]
                if i == 1
                else ["east"],
            }
            for i in range(3)
            for _ in range(64)
        ]
    )
    report = execute(GroupDisparity(), plan, rows)
    assert report.discovery is not None
    assert report.discovery.family_size == 7
    assert len(report.discovery.findings) == 7
    assert sum(node.size for node in report.nodes[1:]) == 640
    for finding in report.discovery.findings:
        assert finding.evidence["n"] + finding.evidence["m"] == 192
        assert finding.p_value is not None
        assert finding.adjusted_p == min(1.0, 7 * finding.p_value)


def test_null_family_and_known_alternatives() -> None:
    rng = Random(34461)
    families = 64
    start = perf_counter()
    durations: list[float] = []
    for model in (DistributionShift(), GroupDisparity()):
        false_alarms = hits = 0
        for _ in range(families):
            sample = [rng.gauss(0, 1) for _ in range(256)]
            then = perf_counter()
            false_alarms += any(
                f.active for f in _scan(model, sample, groups=4)
            )
            durations.append(perf_counter() - then)
            shifted = [v + 6 if i < 64 else v for i, v in enumerate(sample)]
            then = perf_counter()
            hits += any(f.active for f in _scan(model, shifted, groups=4))
            durations.append(perf_counter() - then)
        print(
            model.meta().name,
            "families",
            families,
            "false_alarms",
            false_alarms,
            "hits",
            hits,
        )
        assert false_alarms <= 6 and hits >= 50
    print(
        "seconds",
        perf_counter() - start,
        "scans",
        len(durations),
        "mean_ms",
        fmean(durations) * 1000,
        "median_ms",
        median(durations) * 1000,
        "p99_ms",
        sorted(durations)[253] * 1000,
    )


@pytest.mark.parametrize("model", [GroupDisparity(), DistributionShift()])
def test_balanced_axis_screen_preserves_family(model: DiscoveryModel) -> None:
    plan = Plan.model_validate(
        {
            "features": ["x"],
            "version": "1.0.0",
            "axes": [
                {"field": name, "kind": "category"}
                for name in ("noise", "signal")
            ],
            "discovery": {"series": "screen", "max_axes": 1, "max_depth": 1},
        }
    )
    for name in ("noise", "signal"):
        rows = Snapshot.model_validate(
            [
                {
                    "x": float(i // 64 if name == "signal" else i % 2),
                    "noise": str(i % 2),
                    "signal": str(i // 64),
                }
                for i in range(128)
            ]
        )
        result = execute(model, plan, rows)
        assert result.discovery is not None
        assert (
            result.discovery.family_size == 4
            and len(result.discovery.findings) == 2
        )
        for finding in result.discovery.findings:
            assert finding.active and finding.p_value is not None
            assert finding.adjusted_p == 4 * finding.p_value
        assert all(
            node.axis_index == int(name == "signal")
            for node in result.nodes[1:]
        )


def test_prospective_brier_against_prior_baseline() -> None:
    rng = Random(34462)
    losses: list[float] = []
    for _ in range(256):
        rate = rng.random()
        observed = [float(rng.random() < rate) for _ in range(32)]
        model = ThresholdForecast()
        report = _report(model, observed, temporal=True)
        assert report.discovery is not None
        predictions = report.discovery.findings
        (full,) = [item for item in predictions if item.evidence["n"] == 32]
        probability = full.probability
        assert probability is not None
        assert probability == pytest.approx((sum(observed) + 1) / 34)
        target = float(rng.random() < rate)
        metrics = model.evaluate_findings(report, {full.key: bool(target)})
        assert metrics["brier"] == pytest.approx((target - probability) ** 2)
        losses.append(metrics["brier"])
    print("posterior_predictive_brier", fmean(losses), "prior_baseline", 0.25)
    assert fmean(losses) < 0.25


def test_evaluate_requires_explicit_matches() -> None:
    model = DistributionShift()
    report = _report(model, [0.0] * 64 + [1.0] * 64)
    assert report.discovery is not None
    first, second = report.discovery.findings
    labels = {first.key: True, second.key: False}
    assert model.evaluate_findings(report, labels) == {
        "true_positive": 1,
        "false_positive": 1,
        "true_negative": 0,
        "false_negative": 0,
        "precision": 0.5,
        "recall": 1,
    }
    for invalid in ({}, {"unseen": True}, {first.key: 1}):
        with pytest.raises(ValueError):
            model.evaluate_findings(report, invalid)
    with pytest.raises(ValueError):
        GroupDisparity().evaluate_findings(report, labels)


def test_degenerate_discrete_support() -> None:
    (peak,) = _scan(RobustOutlier(), [0.0] * 6 + [-20.0, 1.0])
    assert peak.active and peak.value == 1e6
    assert peak.evidence["peak"] == -20 and peak.evidence["flagged"] == 2
    assert peak.p_value is None and peak.probability is None


def test_declared_roles_check_even_an_unevaluable_slice() -> None:
    plan = Plan.model_validate(
        {
            "features": ["value"],
            "version": "1.0.0",
            "axes": [{"field": "group", "kind": "category"}],
            "discovery": {"series": "stream"},
        }
    )
    sample = Snapshot.model_validate([{"value": 0, "group": "here"}])
    with pytest.raises(ValueError, match="feature roles"):
        execute(ThresholdForecast(), plan, sample)
    report = execute(RobustOutlier(), plan, sample)
    assert report.discovery is not None
    assert report.discovery.feature_roles == {"measurement": "value"}
    assert report.discovery.parameters == {"cutoff": 3.5}
    assert report.discovery.findings == ()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-s"]))
