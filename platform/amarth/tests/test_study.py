"""Recover known structural contrasts with the production scientific engines."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import combinations, permutations
from pathlib import Path
from random import Random
from statistics import mean, median
from time import perf_counter
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from amarth.experiment import Method, Record, Scope
from amarth.observations import Observation, ObservationWindow
from amarth.study import Investigation, Report, investigate
from pydantic import ValidationError

if TYPE_CHECKING:
    from amarth.planning import PanelBasis

_ASSUMPTIONS = ["causal_sufficiency", "linear_additive", "independent_errors"]


def _graph(name: str, edges: str) -> dict[str, object]:
    return {
        "name": name,
        "edges": [
            {"source": pair[0], "target": pair[1]} for pair in edges.split()
        ],
        "assumptions": _ASSUMPTIONS,
    }


def _plan(**options: object) -> Investigation:
    return Investigation.model_validate(
        {
            "version": 1,
            "variables": [
                {"name": n, "feature": f"sensor.{n}"} for n in "zxmy"
            ],
            "treatment": "x",
            "outcome": "y",
            "control": -0.5,
            "intervention": 0.5,
            "graphs": [_graph("adjusted", "zx zy xm xy my")],
            **options,
        }
    )


def _window(
    count: int,
    *,
    interaction: bool = False,
    lagged: bool = False,
    seed: int = 23,
) -> ObservationWindow:
    rng = Random(seed)
    start = datetime(2026, 1, 1, tzinfo=UTC)
    step = timedelta(seconds=1)
    observations: list[Observation] = []
    previous = 0.0
    for i in range(count):
        z = rng.gauss(0, 1)
        x = z + rng.gauss(0, 1)
        m = 2 * x + rng.gauss(0, 1)
        y = 3 * x + 1.5 * m + z + rng.gauss(0, 0.1)
        if lagged:
            y = 4 * previous + rng.gauss(0, 0.2)
        if interaction:
            y = (2 + 3 * z) * x + z + rng.gauss(0, 0.1)
        previous = x
        observations.append(
            Observation(
                observation_id=str(i),
                graph_node_id="id",
                observed_at=start + i * step,
                observation_type="sensor",
                scalar_values={"x": x, "y": y, "z": z, "m": m},
            )
        )
    return ObservationWindow(
        start=start,
        end=start + step * count,
        bucket=step,
        observations=tuple(observations),
    )


def _value(report: Report, kind: str) -> float:
    (row,) = [
        r
        for r in report.records
        if r.kind == kind and r.graph == "adjusted" and r.scale == 1
    ]
    assert row.value is not None
    return row.value


def test_identify_propagate_and_replay() -> None:
    window = _window(500)
    plan = _plan(scales=[1, 2])
    report = investigate(plan, window)
    assert report == investigate(plan, window)
    assert _value(report, "total") == pytest.approx(6, abs=0.25)
    assert _value(report, "direct") == pytest.approx(3, abs=0.1)
    assert _value(report, "indirect") == pytest.approx(3, abs=0.25)
    assert _value(report, "sensitivity") > 0.2
    assert _value(report, "intervention") == pytest.approx(3, abs=0.4)
    latest = window.observations[-1].scalar_values
    assert _value(report, "counterfactual") == pytest.approx(
        latest["y"] + 6 * (0.5 - latest["x"]), abs=0.35
    )
    assert {
        r.scale
        for r in report.records
        if r.kind == "total" and r.lower is not None and r.upper is not None
    } == {1, 2}
    contributions = sum(
        r.value
        for r in report.records
        if r.kind == "attribution" and r.scale == 1 and r.value is not None
    )
    baseline = sum(o.scalar_values["y"] for o in window.observations) / 500
    assert contributions == pytest.approx(latest["y"] - baseline)


def test_identification_reports_the_selected_backdoor_set() -> None:
    """Z causes X but creates no backdoor path in the X to M contrast."""
    plan = _plan(outcome="m", graphs=[_graph("instrument", "zx xm")])
    report = investigate(plan, _window(160))
    restored = Report.model_validate_json(report.model_dump_json())
    (row,) = [r for r in restored.records if r.kind == "identification"]
    assert row.status == "identified"
    assert row.detail == "dowhy_backdoor:[]"
    assert any(
        m.name == row.method and m.version == "2" for m in restored.methods
    )

    confounded = investigate(_plan(), _window(160))
    (adjusted,) = [r for r in confounded.records if r.kind == "identification"]
    assert adjusted.detail == "dowhy_backdoor:[z]"


@pytest.mark.parametrize(
    "invalid", [None, (), ("missing",), ("x",), ("y",), ("z", "m"), ("z", "z")]
)
def test_inconsistent_adjustment_withholds_downstream_results(
    invalid: tuple[str, ...] | None,
) -> None:
    """Corrupt only the receipt after a real fit on a confounded study."""
    with patch("amarth.estimation.dowhy._adjustment", return_value=invalid):
        report = investigate(_plan(), _window(160))
    (row,) = [r for r in report.records if r.method == "amarth.additive"]
    assert row.kind == "identification"
    assert row.status == "abstained"
    assert row.detail == "unverified_backdoor_adjustment"
    assert row.value is None


def test_competing_structures_and_unidentifiable_effect() -> None:
    plan = _plan(
        graphs=[
            _graph("adjusted", "zx zy xm xy my"),
            _graph("omitted", "xy"),
            {**_graph("hidden", "ux uy xy"), "latent": ["u"]},
            {**_graph("retired", "xy"), "status": "invalidated"},
        ]
    )
    report = investigate(plan, _window(800))
    adjusted, omitted, hidden, retired = report.dossier.proposals
    assert adjusted.rivals == ("omitted", "hidden", "retired")
    assert adjusted.cohort == omitted.cohort
    assert adjusted.cohort.samples == 800
    (verdict,) = adjusted.verdicts
    assert verdict.identification == "identified"
    assert verdict.estimation == "estimated"
    assert verdict.refutation == "unassessed"
    assert verdict.robustness == "diagnostic_only"
    assert verdict.formal == verdict.invariance == "unassessed"
    assert verdict.temporal == "unassessed"
    assert adjusted.structure == "assumed"
    assert adjusted.next_step == "independent_intervention_contrast"
    assert hidden.next_step == "investigate_shared_causes"
    (refused,) = hidden.verdicts
    assert refused.identification == "abstained"
    assert refused.estimation == "unassessed"
    assert [report.records[i].detail for i in refused.records] == [
        "latent_backdoor_not_excluded"
    ]
    assert retired.structure == "invalidated"
    assert not retired.verdicts
    assert Report.model_validate_json(report.model_dump_json()) == report
    (comparison,) = (r for r in report.records if r.kind == "comparison")
    assert (comparison.source, comparison.target) == ("adjusted", "omitted")
    assert comparison.status == "evaluated"
    assert comparison.detail == "descriptive_difference_disjoint_intervals"
    assert comparison.samples == 800
    assert comparison.lower is comparison.upper is None
    assert comparison.probability is None
    left, right = (r for r in report.records if r.kind == "total")
    assert left.upper is not None and right.lower is not None
    assert left.upper < right.lower
    assert left.value is not None and right.value is not None
    assert comparison.value == left.value - right.value
    assert not any(r.status == "contradicted" for r in report.records)
    assert any(
        r.graph == "hidden" and r.status == "abstained" for r in report.records
    )
    assert any(
        r.graph == "retired" and r.status == "invalidated"
        for r in report.records
    )
    assert not any(
        r.graph in ("hidden", "retired") and r.status == "estimated"
        for r in report.records
    )


def test_equal_grids_preserve_distinct_authorized_sources() -> None:
    window = _window(14)
    first, *rest = window.observations
    corrected = window.model_copy(
        update={
            "observations": (
                first.model_copy(update={"observation_id": "replacement"}),
                *rest,
            )
        }
    )
    plan = _plan(scales=(1, 2))
    old = investigate(plan, window)
    new = investigate(plan, corrected)
    assert new.evidence == old.evidence
    assert new.dossier.source != old.dossier.source
    assert new.dossier.commitment != old.dossier.commitment
    assert [p.scale for p in new.dossier.proposals] == [1, 2]
    assert [p.cohort.samples for p in new.dossier.proposals] == [14, 7]
    for proposal in new.dossier.proposals:
        assert proposal.next_step == "collect_complete_cases"
        assert proposal.verdicts[0].identification == "abstained"


def test_selection_replays_each_graph_and_scale_without_fitting() -> None:
    """Bind graph-specific missingness after elapsed lag and aggregation."""
    from amarth.dossier import assemble
    from amarth.study import verify_selection

    window = _window(12)
    sparse = tuple(
        observation.model_copy(
            update={
                "scalar_values": {
                    key: value
                    for key, value in observation.scalar_values.items()
                    if (index, key) not in ((3, "z"), (5, "m"))
                }
            }
        )
        for index, observation in enumerate(window.observations)
        if index != 8
    )
    window = window.model_copy(update={"observations": sparse})
    plan = _plan(
        scales=[2, 1],
        variables=[
            {"name": name, "feature": f"sensor.{name}", "lag": int(name == "x")}
            for name in "ymxz"
        ],
        graphs=[
            {**_graph("hidden", "ux uy xy"), "latent": ["u"]},
            _graph("mediated", "my xy"),
            {**_graph("retired", "zy xy"), "status": "invalidated"},
        ],
    )
    report = investigate(plan, window)
    raw = report.model_dump_json()
    restored = Report.model_validate_json(raw, strict=True)
    with (
        patch("amarth.study.association", side_effect=AssertionError),
        patch("amarth.study._provider_records", side_effect=AssertionError),
    ):
        verify_selection(restored, window)
    assert restored.model_dump_json() == raw

    cohorts = tuple(p.cohort for p in restored.dossier.proposals)
    base = (1, 2, 3, 4, 5, 6, 7, 10, 11)
    expected = [(1, 2, 3, 4, 5)] * 3 + [
        base,
        tuple(t for t in base if t != 5),
        tuple(t for t in base if t != 3),
    ]
    for cohort, ticks in zip(cohorts, expected, strict=True):
        assert cohort.samples == len(ticks)
        assert (
            cohort.positions
            == sha256(
                b"".join(t.to_bytes(8, "little") for t in ticks)
            ).hexdigest()
        )

    # Each altered projection gets a fresh commitment and passes Report validation.
    last = cohorts[-1]
    fewer = last.model_copy(update={"samples": last.samples - 1})
    declarations = tuple(
        r.model_copy(update={"samples": fewer.samples})
        if r.graph == "retired" and r.scale == 1
        else r
        for r in restored.records
    )
    for projection, selection in (
        (restored.model_copy(update={"evidence": "1" * 64}), cohorts),
        (restored, (*cohorts[:-2], last, cohorts[-2])),
        (
            restored.model_copy(update={"records": declarations}),
            (*cohorts[:-1], fewer),
        ),
    ):
        dossier = assemble(projection, restored.dossier, selection)
        altered = projection.model_copy(update={"dossier": dossier})
        validated = Report.model_validate_json(
            altered.model_dump_json(), strict=True
        )
        with pytest.raises(ValueError):
            verify_selection(validated, window)


def test_selection_rejects_source_or_schedule_changes_without_graphs() -> None:
    """Bind the entire authorized roster and bounds even on a graphless run."""
    from amarth.study import verify_selection

    window = _window(18)
    report = investigate(_plan(graphs=[], max_samples=16), window)
    verify_selection(report, window)
    first, second, *tail = window.observations
    for candidate in (
        window.model_copy(update={"observations": (second, first, *tail)}),
        window.model_copy(update={"start": window.start - window.bucket}),
        window.model_copy(update={"end": window.end + window.bucket}),
        window.model_copy(update={"bucket": 2 * window.bucket}),
    ):
        with pytest.raises(ValueError):
            verify_selection(report, candidate)


def test_dossier_cannot_be_substituted_or_promoted_on_read() -> None:
    run = investigate(_plan(), _window(12))
    raw = run.model_dump_json()
    for old, new in (
        ('"formal":"unassessed"', '"formal":"verified"'),
        ('"identification":"abstained"', '"identification":"identified"'),
        ('"insufficient_samples"', '"no_adjustment"'),
        ('"control":-0.5', '"control":-1.0'),
        (run.dossier.source, "0" * 64),
        (run.dossier.proposals[0].cohort.positions, "1" * 64),
    ):
        assert old in raw
        with pytest.raises(ValidationError):
            Report.model_validate_json(raw.replace(old, new))


def test_no_identification_from_discovery_or_sparse_observations() -> None:
    report = investigate(
        _plan(graphs=[], discovery_lag=2), _window(360, lagged=True)
    )
    assert not report.dossier.proposals
    assert report.dossier.next_step == "specify_structure"
    assert report.dossier.context == tuple(range(len(report.records)))
    assert any(
        r.kind == "discovery"
        and r.source == "x"
        and r.target == "y"
        and r.lag == 1
        for r in report.records
    )
    assert not any(
        r.status in ("identified", "estimated") for r in report.records
    )
    assert any(
        r.status == "abstained"
        for r in investigate(_plan(), _window(5)).records
    )


_DML_ASSUMPTIONS = [
    "causal_sufficiency",
    "independent_errors",
    "independent_sampling_units",
    "pre_treatment_modifier",
    "linear_effect_modification",
    "overlap",
]


def _conditional_graph() -> dict[str, object]:
    return {**_graph("adjusted", "zx zy xy"), "assumptions": _DML_ASSUMPTIONS}


@pytest.mark.parametrize("missing", _DML_ASSUMPTIONS[2:])
def test_conditional_effect_requires_a_declared_sampling_design(
    missing: str,
) -> None:
    """Block size one alone makes no assertion about independent assignment."""
    graph = _conditional_graph()
    graph["assumptions"] = [
        name for name in _DML_ASSUMPTIONS if name != missing
    ]
    report = investigate(
        _plan(graphs=[graph], modifier="z"), _window(160, interaction=True)
    )
    (decision,) = [
        row for row in report.records if row.kind == "identification"
    ]
    assert (decision.status, decision.detail) == (
        "abstained",
        "missing_assumptions",
    )
    assert not any(
        row.kind in ("total", "heterogeneity") for row in report.records
    )


@pytest.mark.parametrize("singleton", [False, True])
def test_conditional_effect_checks_support_within_replicated_levels(
    singleton: bool,
) -> None:
    """A nonlinear deterministic assignment survives a linear rank check."""
    window = _window(160)
    samples: list[Observation] = []
    for i, row in enumerate(window.observations):
        z = 2.5 if singleton and i == 0 else float(i % 5 - 2)
        x = z**2 - 2
        samples.append(
            row.model_copy(
                update={
                    "scalar_values": {"z": z, "x": x, "y": (2 + 3 * z) * x + z}
                }
            )
        )
    report = investigate(
        _plan(graphs=[_conditional_graph()], modifier="z"),
        window.model_copy(update={"observations": tuple(samples)}),
    )
    (decision,) = [
        row for row in report.records if row.kind == "identification"
    ]
    assert (decision.status, decision.detail) == (
        "abstained",
        "outside_modifier_support",
    )
    assert not any(
        row.kind in ("total", "heterogeneity") for row in report.records
    )


@pytest.mark.parametrize("continuous_modifier", [False, True])
def test_conditional_effect_rejects_deterministic_joint_assignment(
    continuous_modifier: bool,
) -> None:
    """Marginal balance and full linear rank can hide a deterministic XOR."""
    window = _window(192)
    samples: list[Observation] = []
    for i, row in enumerate(window.observations):
        z, m = float(i % 2), float((i // 2) % 2)
        if continuous_modifier:
            z = i / 192.0
            m = float(i % 3 - 1)
            x = m**2
        else:
            x = float(z != m)
        y = (2 + 3 * z) * x + z + m + i / 1000.0
        samples.append(
            row.model_copy(
                update={"scalar_values": {"z": z, "m": m, "x": x, "y": y}}
            )
        )
    graph = _graph("adjusted", "zx zy mx my xy")
    graph["assumptions"] = _DML_ASSUMPTIONS
    plan = _plan(graphs=[graph], modifier="z", control=0.0, intervention=1.0)
    report = investigate(
        plan, window.model_copy(update={"observations": tuple(samples)})
    )
    (decision,) = [
        row for row in report.records if row.kind == "identification"
    ]
    assert (decision.status, decision.detail) == (
        "abstained",
        "outside_adjustment_support",
    )
    assert not any(
        row.kind in ("total", "heterogeneity") for row in report.records
    )


@pytest.mark.parametrize("both_arms", [False, True])
def test_conditional_effect_requires_the_requested_contrast_in_each_cell(
    both_arms: bool,
) -> None:
    """Keep balanced cells, including a reverse contrast away from zero."""
    window = _window(768)
    samples: list[Observation] = []
    for i, row in enumerate(window.observations):
        z, m = float(i % 2), float((i // 2) % 2)
        x = 2.0 + (i // 4) % 3
        if not both_arms and z == m == 1.0 and x == 4.0:
            x = 3.0
        y = (2 + 3 * z) * x + z + m + i / 10000.0
        samples.append(
            row.model_copy(
                update={"scalar_values": {"z": z, "m": m, "x": x, "y": y}}
            )
        )
    graph = _graph("adjusted", "zx zy mx my xy")
    graph["assumptions"] = _DML_ASSUMPTIONS
    plan = _plan(graphs=[graph], modifier="z", control=4.0, intervention=2.0)
    report = investigate(
        plan, window.model_copy(update={"observations": tuple(samples)})
    )
    if both_arms:
        assert _value(report, "total") == pytest.approx(-7.0, abs=0.3)
    else:
        assert any(
            row.status == "abstained"
            and row.detail == "outside_adjustment_support"
            for row in report.records
        )
        assert not any(row.kind == "total" for row in report.records)


def test_cross_fit_rejects_replayed_observation_at_a_later_tick() -> None:
    """A later timestamp does not make an already admitted record independent."""
    plan = _plan(graphs=[_conditional_graph()], modifier="z")
    window = _window(160, interaction=True)
    rows = window.observations
    replay = rows[0].model_copy(update={"observed_at": rows[-1].observed_at})
    with pytest.raises(ValueError, match="sampling record"):
        investigate(
            plan,
            window.model_copy(update={"observations": (*rows[:-1], replay)}),
        )


def test_effect_modification_uses_cross_fitting() -> None:
    report = investigate(
        _plan(graphs=[_conditional_graph()], modifier="z"),
        _window(1800, interaction=True),
    )
    assert _value(report, "heterogeneity") == pytest.approx(3, abs=0.65)
    (decision,) = [r for r in report.records if r.kind == "identification"]
    assert decision.detail == "dowhy_backdoor:[z]"
    assert Report.model_validate_json(report.model_dump_json()) == report
    assert not any(r.kind in ("direct", "indirect") for r in report.records)


@pytest.mark.parametrize(
    "invalid",
    [
        {"graphs": [_graph("cycle", "xy yx")]},
        {"graphs": [_graph("undeclared", "ay")]},
        {"scales": [1, 1]},
        {"resamples": 999999},
        {"seed": True},
        {"modifier": "y"},
        {"treatment": "y"},
        {"control": 0.5},
    ],
)
def test_reject_invalid_contract(invalid: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _plan(**invalid)


def test_only_admitted_prerun_objects_and_lagged_buckets_enter_the_structural_model() -> (
    None
):
    base = _window(400, lagged=True)
    split = tuple(
        sample.model_copy(
            update={
                "graph_node_id": node,
                "scalar_values": {signal: sample.scalar_values[signal]},
            }
        )
        for sample in base.observations
        for node, signal in (("upstream", "x"), ("downstream", "y"))
    )
    variables = [
        {"name": "x", "feature": "sensor.x", "node": "upstream", "lag": 1},
        {"name": "y", "feature": "sensor.y", "node": "downstream"},
    ]
    plan = _plan(
        variables=variables, graphs=[_graph("adjusted", "xy")], block_size=8
    )
    report = investigate(plan, base.model_copy(update={"observations": split}))
    assert _value(report, "total") == pytest.approx(4, abs=0.1)
    assert any(
        r.samples == 399 and r.lag == 1 and r.kind == "total"
        for r in report.records
    )
    hidden = investigate(
        plan, base.model_copy(update={"observations": split[1::2]})
    )
    assert any(
        r.status == "abstained" and r.samples == 0 for r in hidden.records
    )
    assert all(r.kind != "total" for r in hidden.records)
    gap = split[:10] + split[12:]
    sparse = investigate(plan, base.model_copy(update={"observations": gap}))
    assert any(
        r.status == "abstained" and r.detail == "irregular_temporal_support"
        for r in sparse.records
    )


def test_unit_shift_keeps_contrast_and_moves_intervention_prediction() -> None:
    window = _window(160)
    original = investigate(_plan(), window)
    for shift in (-4.2, 0.01, 100):
        changes = tuple(
            o.model_copy(
                update={
                    "scalar_values": {
                        **o.scalar_values,
                        "y": o.scalar_values["y"] + shift,
                    }
                }
            )
            for o in window.observations
        )
        moved = investigate(
            _plan(), window.model_copy(update={"observations": changes})
        )
        for kind in ("total", "direct", "indirect"):
            assert _value(moved, kind) == pytest.approx(_value(original, kind))
        for kind in ("intervention", "counterfactual"):
            assert _value(moved, kind) == pytest.approx(
                _value(original, kind) + shift
            )
        assert moved.evidence != original.evidence


def test_separate_hidden_noise_from_a_shared_unobserved_cause() -> None:
    plan = _plan(
        graphs=[{**_graph("adjusted", "zx zy xm xy my uy"), "latent": ["u"]}]
    )
    assert _value(investigate(plan, _window(350)), "total") == pytest.approx(
        6, abs=0.35
    )


def test_abstain_when_treatment_has_no_residual_variation() -> None:
    window = _window(100)
    changes = tuple(
        o.model_copy(
            update={
                "scalar_values": {
                    **o.scalar_values,
                    "x": 2 * o.scalar_values["z"],
                }
            }
        )
        for o in window.observations
    )
    report = investigate(
        _plan(graphs=[_graph("adjusted", "zx zy xy")]),
        window.model_copy(update={"observations": changes}),
    )
    assert any(
        r.status == "abstained" and r.detail == "no_treatment_overlap"
        for r in report.records
    )
    assert not any(r.kind == "total" for r in report.records)


def test_bound_claims_and_avoid_silent_estimation_under_insufficient_assumptions() -> (
    None
):
    plan = _plan(graphs=[{**_graph("naked", "xy"), "assumptions": list[str]()}])
    report = investigate(plan, _window(80))
    assert any(r.detail == "missing_assumptions" for r in report.records)
    with pytest.raises(ValidationError):
        _plan(version=True)
    with pytest.raises(ValidationError):
        _plan(max_candidates=100)
    with pytest.raises(ValidationError):
        _plan(
            graphs=[_graph("bad", "yx")],
            variables=[
                {"name": "x", "feature": "sensor.x", "lag": 2},
                {"name": "y", "feature": "sensor.y"},
            ],
        )


def test_calibration_under_measured_and_hidden_confounding() -> None:
    """Compare two resolutions on paired populations with a known unit effect."""
    plan = _plan(
        scales=[1, 2],
        graphs=[
            _graph("adjusted", "zx zy xm xy my"),
            {**_graph("hidden", "ux uy xy"), "latent": ["u"]},
        ],
    )
    errors: dict[int, list[float]] = {scale: [] for scale in plan.scales}
    inside = dict.fromkeys(plan.scales, 0)
    for seed in range(128):
        report = investigate(plan, _window(500, seed=seed))
        for scale in plan.scales:
            records = [row for row in report.records if row.scale == scale]
            (hidden,) = (
                row
                for row in records
                if row.graph == "hidden" and row.kind != "hypothesis"
            )
            assert hidden.status == "abstained" and hidden.value is None
            (total,) = (row for row in records if row.kind == "total")
            assert total.status == "estimated" and total.value is not None
            assert total.lower is not None and total.upper is not None
            inside[scale] += int(total.lower <= 6 <= total.upper)
            errors[scale].append(total.value - 6)

    for scale, residuals in errors.items():
        absolute = [abs(error) for error in residuals]
        print(
            f"Calibration scale={scale} samples={len(residuals)} "
            f"bias={mean(residuals):.5f} mae={mean(absolute):.5f} "
            f"max={max(absolute):.5f} covered={inside[scale]}"
        )
        # The omitted common cause would bias this contrast by 0.5.
        assert mean(absolute) < 0.1
        assert abs(mean(residuals)) < 0.025


def test_independent_units_are_paired_within_one_record() -> None:
    """Concurrent records and repeated columns must never be treated as time buckets."""
    original = _window(160, interaction=True)
    rows = original.observations
    samples = tuple(
        rows[i].model_copy(
            update={
                "observed_at": original.start,
                "scalar_values": {
                    f"{name}_u{j}": value
                    for j, row in enumerate(rows[i : i + 5])
                    for name, value in row.scalar_values.items()
                    if name != "m"
                },
            }
        )
        for i in range(0, len(rows), 5)
    )
    keys = [f"u{i}" for i in range(5)]
    options = dict(
        graphs=[_conditional_graph()],
        variables=[{"name": n, "feature": f"sensor.{n}"} for n in "zxy"],
        modifier="z",
    )
    baseline = investigate(_plan(**options), original)
    plan = _plan(independent_units=keys, **options)
    grouped = original.model_copy(update={"observations": samples})
    report = investigate(plan, grouped)
    assert report.records == baseline.records
    assert _value(report, "heterogeneity") == _value(baseline, "heterogeneity")
    with pytest.raises(ValueError, match="sampling record"):
        investigate(
            plan,
            grouped.model_copy(update={"observations": (*samples, samples[0])}),
        )
    limited = investigate(
        _plan(independent_units=keys, max_samples=127, **options), grouped
    )
    assert any(
        r.samples == 127 and r.status == "abstained" for r in limited.records
    )
    trimmed = samples[-1].model_copy(
        update={
            "scalar_values": {
                k: v
                for k, v in samples[-1].scalar_values.items()
                if k != "x_u3"
            }
        }
    )
    incomplete = investigate(
        _plan(independent_units=keys, max_samples=127, **options),
        grouped.model_copy(update={"observations": (*samples[:-1], trimmed)}),
    )
    from amarth.dossier import assemble
    from amarth.study import verify_selection

    partial = grouped.model_copy(
        update={"observations": (*samples[:-1], trimmed)}
    )
    verify_selection(limited, grouped)
    verify_selection(incomplete, partial)
    with pytest.raises(ValueError):
        verify_selection(limited, partial)
    initial = limited.dossier.proposals[0].cohort
    revised = incomplete.dossier.proposals[0].cohort
    assert initial.samples == revised.samples == 127
    assert initial.positions != revised.positions

    # Recommit an equal-sized, displaced cohort against the unchanged source.
    stale = assemble(incomplete, incomplete.dossier, (initial,))
    substituted = incomplete.model_copy(update={"dossier": stale})
    reopened = Report.model_validate_json(
        substituted.model_dump_json(), strict=True
    )
    with pytest.raises(ValueError, match="graph cohort mismatch"):
        verify_selection(reopened, partial)
    for invalid in (
        {"independent_units": ["u", "u"]},
        {"independent_units": keys, "discovery_lag": 1},
        {"independent_units": keys, "scales": [1, 2]},
        {"independent_units": keys, "block_size": 2},
        {
            "independent_units": keys,
            "variables": [
                {"name": "x", "feature": "sensor.x", "lag": 1},
                {"name": "y", "feature": "sensor.y"},
            ],
            "graphs": [],
        },
        {
            "independent_units": keys,
            "variables": [
                {"name": "x", "feature": "sensor.x"},
                {"name": "y", "feature": "other.y"},
            ],
            "graphs": [],
        },
    ):
        with pytest.raises(ValidationError):
            _plan(**invalid)


@pytest.mark.parametrize("block", [1, 5])
def test_refits_preserve_joint_uncertainty_and_factual_residuals(
    block: int,
) -> None:
    """Keep factual attribution fixed when the resampling budget changes."""
    window = _window(321)
    reports = [
        investigate(_plan(block_size=block, resamples=count), window)
        for count in (32, 96)
    ]
    first, second = reports
    for left, right in zip(first.records, second.records, strict=True):
        if left.kind in ("mechanism", "attribution"):
            assert left == right
        if left.kind in (
            "total",
            "direct",
            "indirect",
            "intervention",
            "counterfactual",
        ):
            assert left.value == right.value
            assert left.lower is not None and left.upper is not None
            assert right.lower is not None and right.upper is not None
            assert (left.lower, left.upper) != (right.lower, right.upper)


@pytest.mark.parametrize(
    ("left", "right", "given"),
    [
        ("xm my", "xm ym", ()),
        ("xm my", "xm xy", ("x",)),
        ("xm my", "mx my", None),
    ],
)
def test_revision_plans_only_observable_discriminators(
    left: str, right: str, given: tuple[str, ...] | None
) -> None:
    from amarth.study import plan_revision

    graphs = [_graph("a", left), _graph("b", right)]
    parent = investigate(_plan(graphs=graphs), _window(64)).model_dump_json()
    current = _plan(graphs=graphs, previous_run="1" * 64)
    review = plan_revision(current, 1.0, parent)
    assert review.selected == "amarth.additive"
    assert review.excluded == "amarth.conditional"
    assert [r.parent_proposal for r in review.continuity] == [0, 1]
    (probe,) = review.probes
    assert (probe.left, probe.right) == ("a", "b")
    if given is None:
        assert (
            probe.witness is None and probe.reason == "bounded_search_exhausted"
        )
    elif given:
        assert probe.witness is None and probe.reason == "unranked_alternatives"
        assert {
            (p.variables, p.given, p.implied_by) for p in probe.alternatives
        } == {
            (("m", "y"), given, "b"),
            (("x", "y"), ("m",), "a"),
        }
    else:
        assert probe.witness is not None
        assert probe.witness.given == given
        assert probe.witness.implied_by == "b"
    reversed_plan = _plan(graphs=graphs[::-1], previous_run="1" * 64)
    assert plan_revision(reversed_plan, 1.0, parent).probes == review.probes


def _transition(plan: Investigation) -> tuple[str, str, str]:
    from amarth.study import plan_revision

    parent = investigate(plan, _window(64)).model_dump_json()
    key = "a" * 64
    design = plan.model_copy(update={"previous_run": key})
    guide = plan_revision(design, 1.0, parent)
    child = investigate(
        design,
        _window(64, seed=35),
        predecessor=guide.predecessor,
        revision_plan=guide,
    )
    return key, parent, child.model_dump_json()


def test_review_requests_a_contrast_without_choosing_a_graph() -> None:
    from amarth.study import review_follow_up

    graphs = [
        _graph("chain", "xm my"),
        _graph("fork", "mx my"),
        _graph("reverse", "ym mx"),
        {**_graph("retired", "mx my"), "status": "invalidated"},
    ]
    key, parent, child = _transition(_plan(graphs=graphs))
    review = review_follow_up(key, parent, child)
    assert review.report.model_dump_json() == child
    assert len(review.report.dossier.proposals) == 4
    assert any(r.status == "abstained" for r in review.report.records)
    assert len(review.requests) == 2
    assert {(r.no_path, r.path_possible) for r in review.requests} == {
        ("fork", "chain"),
        ("reverse", "chain"),
    }
    for request in review.requests:
        assert request.design == "independent_randomized_mean_contrast"
        assert (request.treatment, request.outcome) == ("x", "y")
        assert (request.control, request.intervention) == (-0.5, 0.5)
        assert request.requires_review
    reverse = review_follow_up(*_transition(_plan(graphs=graphs[::-1])))
    assert reverse.requests == review.requests
    with pytest.raises(ValueError):
        review_follow_up("b" * 64, parent, child)
    with pytest.raises(ValueError):
        review_follow_up(key, parent + " ", child)


@pytest.mark.parametrize(
    "other",
    [
        _graph("star", "xm xy"),
        _graph("collider", "xm ym"),
        _graph("same_path", "xm my"),
        _graph("missing_response", "mx mz"),
        _graph("disjoint", "zy"),
    ],
)
def test_review_respects_existing_probes_and_missing_nodes(
    other: dict[str, object],
) -> None:
    from amarth.study import review_follow_up

    plan = _plan(graphs=[_graph("chain", "xm my"), other])
    assert not review_follow_up(*_transition(plan)).requests


def test_review_respects_hidden_routes_and_the_scalar_profile() -> None:
    from amarth.study import review_follow_up

    graphs = [
        {**_graph("mediated", "xu uy"), "latent": ["u"]},
        {**_graph("confounded", "ux uy"), "latent": ["u"]},
    ]
    plan = _plan(graphs=graphs)
    (request,) = review_follow_up(*_transition(plan)).requests
    assert request.path_possible == "mediated"
    assert request.no_path == "confounded"
    assert "u" not in (request.treatment, request.outcome)
    variants = [
        _plan(graphs=graphs, modifier="z"),
        _plan(graphs=graphs, scales=[1, 2]),
        _plan(
            graphs=graphs,
            variables=[
                {"name": n, "feature": f"sensor.{n}", "lag": int(n == "x")}
                for n in "xy"
            ],
        ),
    ]
    for variant in variants:
        assert not review_follow_up(*_transition(variant)).requests


@pytest.mark.parametrize(
    ("delta", "variance", "per_arm"),
    [(1.0, 2.0, 33), (0.1, 1.01, 1587)],
)
def test_one_budget_for_all_reviewed_rivals(
    delta: float, variance: float, per_arm: int
) -> None:
    from hashlib import sha256

    from amarth.planning import Basis, review_budget

    graphs = [
        _graph("chain", "xm my"),
        _graph("fork", "mx my"),
        _graph("reverse", "ym mx"),
    ]
    key, parent, child = _transition(_plan(graphs=graphs))
    total = per_arm * 2
    cost = total * 3 + 17
    basis = Basis(
        profile="fixed_balanced_gaussian_v1",
        parent_run=key,
        parent_sha256=sha256(parent.encode()).hexdigest(),
        child_sha256=sha256(child.encode()).hexdigest(),
        protocol_sha256="b" * 64,
        minimum_difference=delta,
        variance_upper_bound=variance,
        fixed_cost=17,
        unit_cost=3,
        accounting_unit="credit",
        available=cost,
        capacity=total,
    )
    result = review_budget(key, parent, child, basis, basis.digest())
    assert result.follow_up.report.model_dump_json() == child
    assert len(result.follow_up.requests) == 2
    quote = result.quote
    assert quote is not None
    assert quote.design.per_arm == per_arm
    assert quote.design.previous_power < 0.8 <= quote.design.power
    assert quote.required == total and quote.cost == cost
    assert quote.shortfall == quote.missing_units == 0
    assert result.basis == basis and quote.requires_review
    tighter = basis.model_copy(
        update={"available": cost - 1, "capacity": total - 1}
    )
    deficit = review_budget(key, parent, child, tighter, tighter.digest()).quote
    assert deficit is not None
    assert deficit.missing_units == deficit.shortfall == 1
    assert deficit.design == quote.design
    for shortage, funds in ((7, 0), (0, 3)):
        limited = basis.model_copy(
            update={"capacity": total - shortage, "available": cost - funds}
        )
        partial = review_budget(
            key, parent, child, limited, limited.digest()
        ).quote
        assert partial is not None
        assert (partial.missing_units, partial.shortfall) == (shortage, funds)
        assert partial.design == quote.design
    with pytest.raises(ValueError):
        review_budget(key, parent, child, tighter, basis.digest())
    with pytest.raises(ValueError, match="Oversized study"):
        review_budget(key, parent, "é" * 524289, basis, basis.digest())
    for name in ("parent_sha256", "child_sha256", "parent_run"):
        foreign = basis.model_copy(update={name: "c" * 64})
        with pytest.raises(ValueError):
            review_budget(key, parent, child, foreign, foreign.digest())
    for invalid in (0.0, -1.0, float("inf"), float("nan")):
        wrong = basis.model_copy(update={"minimum_difference": invalid})
        with pytest.raises(ValueError):
            review_budget(key, parent, child, wrong, wrong.digest())
        with pytest.raises(ValidationError):
            review_budget(key, parent, child, wrong, basis.digest())
    for huge in (15.0, 100.0):
        extreme = basis.model_copy(update={"minimum_difference": huge})
        with pytest.raises(ValueError, match="Unsupported"):
            review_budget(key, parent, child, extreme, extreme.digest())
    excessive_cost = basis.model_copy(update={"unit_cost": 2**63 - 1})
    with pytest.raises(ValueError, match="accounting range"):
        review_budget(
            key, parent, child, excessive_cost, excessive_cost.digest()
        )
    other = _plan(graphs=[graphs[0], _graph("collider", "xm ym")])
    _, old, new = _transition(other)
    observed = basis.model_copy(
        update={
            "parent_sha256": sha256(old.encode()).hexdigest(),
            "child_sha256": sha256(new.encode()).hexdigest(),
        }
    )
    skipped = review_budget(key, old, new, observed, observed.digest())
    assert not skipped.follow_up.requests and skipped.quote is None


def _panel_basis(
    documents: tuple[str, str, str],
    prices: tuple[tuple[str, int], ...],
    available: int,
) -> "PanelBasis":
    from hashlib import sha256

    from amarth.planning import PanelBasis

    key, parent, child = documents
    return PanelBasis(
        profile="fixed_observational_panel_v1",
        parent_run=key,
        parent_sha256=sha256(parent.encode()).hexdigest(),
        child_sha256=sha256(child.encode()).hexdigest(),
        protocol_sha256="b" * 64,
        prices=prices,
        accounting_unit="credit",
        available=available,
    )


def test_review_panel_keeps_every_cheapest_measurement() -> None:
    """Compare every price ordering with the three pairwise sums."""
    from itertools import product

    from amarth.planning import review_panel

    graphs = [_graph("common", "zx zm zy"), _graph("collider", "xz mz yz")]
    docs = _transition(_plan(graphs=graphs))
    for x, m, y in product((1, 2, 4), repeat=3):
        costs = {("m", "x"): m + x, ("m", "y"): m + y, ("x", "y"): x + y}
        prices = (("z", 1), ("x", x), ("m", m), ("y", y))
        basis = _panel_basis(docs, prices, 5)
        result = review_panel(*docs, basis, basis.digest())
        assert result.follow_up.report.model_dump_json() == docs[2]
        quote = result.quote
        assert quote is not None and quote.requires_review
        assert quote.cost == min(costs.values())
        assert quote.shortfall == max(0, quote.cost - 5)
        assert quote.panels == tuple(
            panel for panel, price in costs.items() if price == quote.cost
        )


def test_review_panel_can_beat_the_union_of_pairwise_minima() -> None:
    """The cheapest witness per pair overspends the shared budget."""
    from amarth.planning import review_panel

    graphs = [
        _graph("a", "xy mz"),
        _graph("b", "xz my"),
        _graph("c", "xy xz mz"),
    ]
    docs = _transition(_plan(graphs=graphs))
    prices = (("x", 1), ("m", 2), ("y", 4), ("z", 8))
    basis = _panel_basis(docs, prices, 11)
    result = review_panel(*docs, basis, basis.digest())
    guide = result.follow_up.report.dossier.revision_plan
    assert guide is not None
    tariff = dict(prices)

    def cost(columns: tuple[str, str]) -> int:
        return sum(tariff[c] for c in columns)

    greedy: set[str] = set()
    for probe in guide.probes:
        assert all(not w.given for w in probe.alternatives)
        pairs = (w.variables for w in probe.alternatives)
        greedy.update(min(pairs, key=cost))
    assert sum(tariff[c] for c in greedy) == 13
    quote = result.quote
    assert quote is not None and quote.shortfall == 0
    assert quote.panels == (("m", "x", "z"),) and quote.cost == 11


def test_review_panel_shares_columns_without_erasing_unresolved_pairs() -> None:
    """Cover every witnessed pair while retaining a randomized request."""
    from amarth.planning import review_panel

    graphs = [
        _graph("common", "zx zm zy"),
        _graph("collider", "xz mz yz"),
        _graph("mixed", "xz mz zy"),
        _graph("chain", "xz zm zy"),
    ]
    docs = _transition(_plan(graphs=graphs))
    prices = (("x", 3), ("m", 2), ("y", 7), ("z", 1))
    basis = _panel_basis(docs, prices, 11)
    result = review_panel(*docs, basis, basis.digest())
    (pending,) = result.follow_up.requests
    assert (pending.no_path, pending.path_possible) == ("common", "chain")
    quote = result.quote
    assert quote is not None and quote.requires_review
    assert quote.panels == (("m", "x", "y"),)
    assert quote.cost == 12 and quote.shortfall == 1
    funded = basis.model_copy(update={"available": 12})
    complete = review_panel(*docs, funded, funded.digest()).quote
    assert complete is not None and complete.shortfall == 0
    assert complete.panels == quote.panels and complete.cost == quote.cost
    with pytest.raises(ValueError, match="Unbound"):
        review_panel(*docs, funded, basis.digest())
    with pytest.raises(ValueError, match="Unbound"):
        review_panel(docs[0], docs[1], docs[2] + " ", basis, basis.digest())


def test_review_panel_prices_conditioners_and_checks_schedules() -> None:
    from amarth.planning import review_panel

    graphs = [_graph("chain", "xm my"), _graph("star", "xm xy")]
    docs = _transition(_plan(graphs=graphs))
    prices = (("x", 3), ("m", 2), ("y", 7), ("z", 1))
    basis = _panel_basis(docs, prices, 12)
    quote = review_panel(*docs, basis, basis.digest()).quote
    assert quote is not None and quote.panels == (("m", "x", "y"),)
    assert quote.cost == 12
    for invalid in (
        prices[:-1],
        (*prices, ("z", 2)),
        (*prices[:-1], ("hidden", 2)),
        (*prices[:-1], ("z", 0)),
        (*prices[:-1], ("z", True)),
    ):
        with pytest.raises(ValueError):
            bad = _panel_basis(docs, invalid, 12)
            review_panel(*docs, bad, bad.digest())
    huge = _panel_basis(docs, (("x", 2**63 - 1), *prices[1:]), 12)
    with pytest.raises(ValueError, match="accounting range"):
        review_panel(*docs, huge, huge.digest())
    multiple = _transition(_plan(graphs=graphs, scales=[1, 2]))
    unsupported = _panel_basis(multiple, prices, 12)
    with pytest.raises(ValueError, match="Unsupported observational panel"):
        review_panel(*multiple, unsupported, unsupported.digest())
    fork = _graph("fork", "mx my")
    tied = _transition(_plan(graphs=[graphs[0], fork]))
    uninformative = _panel_basis(tied, prices, 12)
    result = review_panel(*tied, uninformative, uninformative.digest())
    assert result.quote is None and len(result.follow_up.requests) == 1


def test_panel_power_bounds_joint_error_before_pricing_any_tie() -> None:
    """Check all three registered probes with exact binomial tails."""
    from math import comb

    from amarth.planning import MarginalDesign, review_panel

    docs = _transition(
        _plan(
            graphs=[
                _graph("common", "zx zm zy"),
                _graph("collider", "xz mz yz"),
            ]
        )
    )
    prices = (("x", 1), ("m", 1), ("y", 1), ("z", 1))
    fixed = _panel_basis(docs, prices, 2)
    design = MarginalDesign(
        profile="paired_concordance_v1", minimum_tau_bps=5000, subjects=448
    )
    basis = fixed.model_copy(update={"marginal": design})
    quote = review_panel(*docs, basis, basis.digest()).quote
    assert quote is not None and quote.power is not None
    assert (
        quote.panels
        == quote.power.family
        == (("m", "x"), ("m", "y"), ("x", "y"))
    )
    assert quote.power.required == 448 and quote.power.missing_units == 0
    assert quote.meets_design and quote.requires_review
    assert quote.power.critical_imbalance == 56
    pairs = quote.power.required // 2

    # A null concordance probability of 1/2 and alternatives 1/4 or 3/4.
    # Sign reversal interchanges the two alternatives. The rejection region
    # at tau=1/2 is |2K - pairs| >= pairs/4 for K concordant pairs.
    false_rejections = missed = 0
    weight = 1
    for k in range(pairs + 1):
        ways = comb(pairs, k)
        if 4 * abs(2 * k - pairs) >= pairs:
            false_rejections += ways
        else:
            missed += ways * weight
        weight *= 3
    assert 20 * 3 * false_rejections <= 1 << pairs
    assert 5 * 3 * missed <= 1 << (2 * pairs)

    for funds, subjects in ((1, 448), (2, 447)):
        change = design.model_copy(update={"subjects": subjects})
        limited = basis.model_copy(
            update={"available": funds, "marginal": change}
        )
        with pytest.raises(ValueError, match="Unbound"):
            review_panel(*docs, limited, basis.digest())
        short = review_panel(*docs, limited, limited.digest()).quote
        assert short is not None and short.power is not None
        assert short.panels == quote.panels and not short.meets_design
        assert short.shortfall == 2 - funds
        assert short.power.missing_units == 448 - subjects
        assert short.power.critical_imbalance == (
            56 if subjects == 448 else None
        )
    weak = design.model_copy(update={"minimum_tau_bps": 1000})
    weak_basis = basis.model_copy(update={"marginal": weak})
    small = review_panel(*docs, weak_basis, weak_basis.digest()).quote
    assert (
        small is not None and small.power is not None and not small.meets_design
    )
    assert (
        small.power.required == 11_200
        and small.power.critical_imbalance is None
    )
    for invalid in (0, True, 10001):
        wrong = design.model_copy(update={"minimum_tau_bps": invalid})
        with pytest.raises(ValidationError):
            basis.model_copy(update={"marginal": wrong}).digest()


def test_panel_power_never_extends_to_conditional_witnesses() -> None:
    from amarth.planning import MarginalDesign, review_panel

    prices = (("x", 1), ("m", 1), ("y", 1), ("z", 1))
    design = MarginalDesign(
        profile="paired_concordance_v1", minimum_tau_bps=5000, subjects=448
    )
    chain = _graph("chain", "xm my")
    docs = _transition(_plan(graphs=[chain, _graph("star", "xm xy")]))
    fixed = _panel_basis(docs, prices, 3)
    plain = review_panel(*docs, fixed, fixed.digest()).quote
    assert plain is not None and plain.power is None and not plain.meets_design
    basis = fixed.model_copy(update={"marginal": design})
    with pytest.raises(ValueError, match="conditional"):
        review_panel(*docs, basis, basis.digest())

    # One physical (x, y) test occurs in two pairs of rival hypotheses.
    marginal = _transition(
        _plan(
            graphs=[chain, _graph("fork", "mx my"), _graph("collider", "xm ym")]
        )
    )
    reviewed = _panel_basis(marginal, prices, 3).model_copy(
        update={"marginal": design}
    )
    result = review_panel(*marginal, reviewed, reviewed.digest())
    assert result.quote is not None and result.quote.power is not None
    assert result.quote.power.family == (("x", "y"),)
    assert result.quote.power.required == 384
    assert len(result.follow_up.requests) == 1


def test_renaming_does_not_choose_the_next_observation() -> None:
    """Keep the same three physical pairs under every relabeling of x, m and y."""
    from amarth.study import plan_revision

    for names in permutations("xmy"):
        aliases = dict(zip("xmy", names, strict=True))
        order = "".join(names)
        graphs = [
            _graph("common", " ".join("z" + v for v in order)),
            _graph("collider", " ".join(v + "z" for v in order)),
        ]
        design = _plan(
            graphs=graphs,
            variables=[
                {"name": aliases.get(v, v), "feature": f"sensor.{v}"}
                for v in "zxmy"
            ],
            treatment=aliases["x"],
            outcome=aliases["y"],
        )
        raw = investigate(design, _window(64)).model_dump_json()
        child = design.model_copy(update={"previous_run": "a" * 64})
        guide = plan_revision(child, 1.0, raw)
        with pytest.raises(ValueError, match="Historical revision plan"):
            investigate(
                child,
                _window(64),
                predecessor=guide.predecessor,
                revision_plan=guide.model_copy(update={"version": 1}),
            )
        (probe,) = guide.probes
        assert guide.version == 2 and probe.witness is None
        assert probe.reason == "unranked_alternatives"
        features = {v.name: v.feature for v in design.variables}
        assert len(probe.alternatives) == 3
        assert all(
            w.implied_by == "collider" and not w.given
            for w in probe.alternatives
        )
        assert {
            frozenset(features[n] for n in w.variables)
            for w in probe.alternatives
        } == {
            frozenset(pair)
            for pair in combinations(("sensor.x", "sensor.m", "sensor.y"), 2)
        }


def test_revision_never_inherits_a_changed_design_or_an_invisible_node() -> (
    None
):
    from amarth.study import plan_revision

    shared = {**_graph("hidden", "ux uy"), "latent": ["u"]}
    graphs = [_graph("chain", "xy"), shared]
    previous = investigate(_plan(graphs=graphs), _window(64))
    parent = previous.model_dump_json()
    plan = _plan(graphs=graphs, previous_run="2" * 64)
    review = plan_revision(plan, 1.0, parent)
    assert review.probes[0].witness is None
    _, latent = review.continuity
    assert latent.open_check == "investigate_shared_causes"
    assert latent.parent_proposal == 1
    changed = plan_revision(
        plan.model_copy(update={"block_size": 4}), 1.0, parent
    )
    assert all(
        r.open_check is None and r.parent_proposal is None
        for r in changed.continuity
    )
    new = _plan(
        graphs=[_graph("chain", "xm my"), {**shared, "status": "invalidated"}],
        previous_run="2" * 64,
    )
    revised = plan_revision(new, 1.0, parent)
    assert revised.probes == ()
    assert all(r.open_check is None for r in revised.continuity)
    with pytest.raises(ValueError):
        plan_revision(plan, 2.0, parent)
    with pytest.raises(ValueError):
        plan_revision(plan.model_copy(update={"control": -2.0}), 1.0, parent)


def test_conditional_revision_carries_only_prior_checks_for_unchanged_scales() -> (
    None
):
    from amarth.study import plan_revision

    graph = _conditional_graph()
    prior = _plan(graphs=[graph], modifier="z", scales=[1, 2])
    document = investigate(prior, _window(64)).model_dump_json()
    current = prior.model_copy(update={"previous_run": "a" * 64})
    review = plan_revision(current, 1.0, document)
    assert review.selected == "amarth.conditional"
    assert review.excluded == "amarth.additive"
    assert [r.parent_proposal for r in review.continuity] == [0, 1]
    assert all(
        r.open_check == "collect_complete_cases" for r in review.continuity
    )
    changed = _plan(
        graphs=[{**graph, "assumptions": _DML_ASSUMPTIONS[:-1]}],
        modifier="z",
        scales=[1, 2],
        previous_run="a" * 64,
    )
    assert all(
        r.open_check is None
        for r in plan_revision(changed, 1.0, document).continuity
    )


def test_new_revisions_require_a_plan_before_fitting() -> None:
    with pytest.raises(ValueError, match="revision plan"):
        investigate(
            _plan(previous_run="1" * 64), _window(64), predecessor="a" * 64
        )


def test_replay_checks_one_exact_transition_at_a_time() -> None:
    from amarth.study import plan_revision, replay_revision

    start = investigate(_plan(), _window(32)).model_dump_json()
    run_a, run_b = "1" * 64, "2" * 64
    plan_b = _plan(previous_run=run_a)
    guide = plan_revision(plan_b, 1.0, start)
    middle = investigate(
        plan_b, _window(40), predecessor=guide.predecessor, revision_plan=guide
    ).model_dump_json()
    plan_c = _plan(previous_run=run_b)
    next_guide = plan_revision(plan_c, 1.0, middle)
    end = investigate(
        plan_c,
        _window(48),
        predecessor=next_guide.predecessor,
        revision_plan=next_guide,
    ).model_dump_json()
    assert replay_revision(run_a, start, middle).dossier.revision_plan == guide
    assert (
        replay_revision(run_b, middle, end).dossier.revision_plan == next_guide
    )
    for key, raw in ((run_a, middle), (run_b, start), (run_b, middle + " ")):
        with pytest.raises(ValueError):
            replay_revision(key, raw, end)


def test_incompatible_provider_is_not_called_for_a_shared_cause() -> None:
    shared = {**_graph("hidden", "ux uy xy"), "latent": ["u"]}
    with patch(
        "amarth.structural.AdditiveModel.evaluate", side_effect=AssertionError
    ):
        report = investigate(_plan(graphs=[shared]), _window(64))
    assert report.dossier.proposals[0].next_step == "investigate_shared_causes"


def test_warm_study_measurements() -> None:
    """Report repeatable one-worker timings beside the structural recovery oracle."""
    window = _window(500)
    for scales in ([1], [1, 2]):
        plan = _plan(scales=scales)
        first = investigate(plan, window)
        times: list[float] = []
        for _ in range(7):
            started = perf_counter()
            other = investigate(plan, window)
            times.append((perf_counter() - started) * 1000)
            assert first == other
        print(
            f"study_benchmark samples=500 scales={len(scales)} refits={plan.resamples} repeats={len(times)} "
            f"median_ms={median(times):.2f} min_ms={min(times):.2f} max_ms={max(times):.2f} "
            f"bytes={len(first.model_dump_json().encode())} total={_value(first, 'total'):.4f}"
        )


def test_comparison_requires_identical_cohorts() -> None:
    plan = _plan(
        graphs=[_graph("adjusted", "zx zy xy"), _graph("alternate", "xy")]
    )
    window = _window(180)
    samples = tuple(
        o
        if i % 2
        else o.model_copy(
            update={
                "scalar_values": {
                    k: v for k, v in o.scalar_values.items() if k != "z"
                }
            }
        )
        for i, o in enumerate(window.observations)
    )
    report = investigate(
        plan, window.model_copy(update={"observations": samples})
    )
    assert any(
        r.kind == "comparison"
        and r.status == "abstained"
        and r.detail == "different_cohorts"
        for r in report.records
    )
    assert not any(r.status == "contradicted" for r in report.records)


def test_matching_totals_retain_descriptive_direction_and_version() -> None:
    """Neither coincident intervals nor a zero difference prove equivalence."""
    from amarth.study import method_identity

    plan = _plan(graphs=[_graph("a", "xy"), _graph("b", "xy")])
    report = investigate(plan, _window(160))
    (comparison,) = (r for r in report.records if r.kind == "comparison")
    assert comparison.status == "evaluated"
    assert comparison.detail == "descriptive_difference"
    assert comparison.value == 0
    assert comparison.probability is None
    assert report.methods == method_identity(plan)
    (owner,) = (m for m in report.methods if m.name == comparison.method)
    assert owner.version == "2"
    assert "comparison" in owner.capabilities


@pytest.mark.parametrize(
    "change", [{"lag": 1}, {"samples": 1}, {"source": "z"}, {"value": None}]
)
def test_reassembly_rejects_a_foreign_total_before_recomputing_digest(
    change: dict[str, object],
) -> None:
    from amarth.dossier import assemble

    report = investigate(_plan(), _window(32), methods=(_ExternalTotal(),))
    records = tuple(
        record.model_copy(update=change) if record.kind == "total" else record
        for record in report.records
    )
    with pytest.raises(ValueError):
        assemble(
            report.model_copy(update={"records": records}),
            report.dossier,
            tuple(p.cohort for p in report.dossier.proposals),
        )


@pytest.mark.parametrize(
    ("kind", "change"),
    [
        ("association", {"kind": "total", "status": "estimated"}),
        ("association", {"status": "identified"}),
        ("hypothesis", {"probability": 0.9}),
        ("hypothesis", {"value": 2.0}),
        ("mechanism", {"status": "identified"}),
    ],
)
def test_search_cannot_grant_a_structural_conclusion(
    kind: str, change: dict[str, object]
) -> None:
    report = investigate(_plan(), _window(64))
    assert any(r.kind == kind for r in report.records)
    with pytest.raises(ValueError):
        _replay(
            report,
            tuple(
                r.model_copy(update=change) if r.kind == kind else r
                for r in report.records
            ),
        )


def _replay(report: Report, rows: tuple[Record, ...]) -> None:
    """Rebuild the commitment, so a stale digest cannot mask a semantic error."""
    from amarth.dossier import assemble

    assemble(
        report.model_copy(update={"records": rows}),
        report.dossier,
        tuple(p.cohort for p in report.dossier.proposals),
    )


@pytest.mark.parametrize(
    "detail",
    ["ok", "dowhy_backdoor:[]", "dowhy_backdoor:[z,z]", "dowhy_backdoor:[m,z]"],
)
def test_replay_checks_the_adjustment_against_this_graph(detail: str) -> None:
    report = investigate(_plan(), _window(64))
    with pytest.raises(ValueError):
        _replay(
            report,
            tuple(
                row.model_copy(update={"detail": detail})
                if row.kind == "identification"
                else row
                for row in report.records
            ),
        )


@pytest.mark.parametrize("conditional", [False, True])
def test_shared_latents_preclude_scalar_backdoor_replay(
    conditional: bool,
) -> None:
    """Z is W in the binary fixing example. The scalar profile must abstain."""
    graph = {
        **_graph("shared", "az ax bz by zm mx xy"),
        "latent": ["a", "b"],
        "assumptions": _DML_ASSUMPTIONS if conditional else _ASSUMPTIONS,
    }
    plan = _plan(graphs=[graph], modifier="z" if conditional else None)
    report = investigate(plan, _window(160))
    (proposal,) = report.dossier.proposals
    assert proposal.next_step == "investigate_shared_causes"
    (verdict,) = proposal.verdicts
    (index,) = verdict.records
    refusal = report.records[index]
    assert refusal.detail == "latent_backdoor_not_excluded"
    assert Report.model_validate_json(report.model_dump_json()) == report

    # A provider may produce a numerical observational contrast without
    # raising an error. Rehashing that contrast must never authorize it.
    decision = refusal.model_copy(
        update={
            "status": "identified",
            "detail": "dowhy_backdoor:[]",
        }
    )
    total = refusal.model_copy(
        update={
            "status": "estimated",
            "kind": "total",
            "detail": "population_mean",
            "value": 10 / 32,
        }
    )
    kept = tuple(r for i, r in enumerate(report.records) if i != index)
    with pytest.raises(ValueError):
        _replay(report, (*kept, decision, total))
    with pytest.raises(ValueError):
        _replay(
            report,
            (
                *kept,
                refusal,
                total.model_copy(
                    update={
                        "kind": "heterogeneity" if conditional else "direct"
                    }
                ),
            ),
        )


class _ExternalTotal:
    """An extension can report results without supplying a typed estimand."""

    contract = Method(
        name="external",
        version="1",
        capabilities=("total",),
        assumptions=(),
        requirements=(),
        identification="declared",
        estimation="external",
        evaluation=(),
        minimum_samples=16,
    )

    def evaluate(self, scope: Scope) -> tuple[Record, ...]:
        assert scope.graph is not None
        first = scope.graph.name == "a"
        return (
            scope.record(self.contract, "identification", "identified", "ok"),
            scope.record(
                self.contract,
                "total",
                "estimated",
                "ate" if first else "att",
                value=2.0 if first else 1.0,
            ),
        )


def test_different_estimands_are_retained_without_a_numeric_contrast() -> None:
    plan = _plan(graphs=[_graph("a", "xy"), _graph("b", "xy")])
    report = investigate(plan, _window(32), methods=(_ExternalTotal(),))
    assert [r.detail for r in report.records if r.kind == "total"] == [
        "ate",
        "att",
    ]
    (comparison,) = (r for r in report.records if r.kind == "comparison")
    assert comparison.status == "abstained"
    assert comparison.value is None


def test_external_totals_cannot_replace_native_totals() -> None:
    """Unbound estimands cannot enter a native comparison on identical rows."""
    from amarth.structural import AdditiveModel

    plan = _plan(graphs=[_graph("a", "xy"), _graph("b", "xy")])
    report = investigate(
        plan, _window(160), methods=(AdditiveModel(), _ExternalTotal())
    )
    totals = [r for r in report.records if r.kind == "total"]
    assert len(totals) == 4
    (comparison,) = (r for r in report.records if r.kind == "comparison")
    assert (comparison.source, comparison.target) == ("a", "b")
    assert comparison.status == "abstained"
    assert comparison.value is None


@pytest.mark.parametrize(
    "change",
    [
        {"source": "z"},
        {"target": "m"},
        {"lag": 1},
        {"samples": True},
        {"samples": 0},
        {"samples": 31},
        {"status": "contradicted"},
        {"status": "identified"},
        {"value": None},
        {"value": float("inf")},
        {"value": "3"},
        {"scale": True},
        {"lower": 0.1},
    ],
)
def test_invalid_total_is_rejected_before_comparison(
    change: dict[str, object],
) -> None:
    """Frozen Pydantic instances can carry unvalidated replacement fields."""

    class Substitution(_ExternalTotal):
        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            identified, total = super().evaluate(scope)
            return identified, total.model_copy(update=change)

    with pytest.raises(ValueError):
        investigate(_plan(), _window(32), methods=(Substitution(),))


@pytest.mark.parametrize(
    "order",
    [
        ("total",),
        ("total", "identified"),
        ("refused", "total"),
        ("identified", "refused", "total"),
        ("identified", "identified", "total"),
        ("identified", "total", "total"),
        ("identified", "total", "refused"),
    ],
)
def test_estimation_requires_one_prior_identification_in_its_own_batch(
    order: tuple[str, ...],
) -> None:
    """A preceding graph or another provider cannot authorize the total."""
    from amarth.structural import AdditiveModel

    class BrokenBatch(_ExternalTotal):
        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            identified, total = super().evaluate(scope)
            assert scope.graph is not None
            if scope.graph.name == "a":
                return identified, total
            records = {
                "identified": identified,
                "refused": scope.record(
                    self.contract, "identification", "abstained", "unknown"
                ),
                "total": total,
            }
            return tuple(records[key] for key in order)

    plan = _plan(graphs=[_graph("a", "xy"), _graph("b", "xy")])
    with pytest.raises(ValueError):
        investigate(plan, _window(64), methods=(AdditiveModel(), BrokenBatch()))


@pytest.mark.parametrize(
    "change",
    [
        {"status": "estimated"},
        {"status": "evaluated"},
        {"value": 0.0},
        {"lower": 0.0, "upper": 1.0},
        {"probability": 0.2},
        {"samples": 0},
        {"samples": 31},
    ],
)
def test_identification_is_a_symbolic_decision_for_the_admitted_cohort(
    change: dict[str, object],
) -> None:
    class BrokenIdentification(_ExternalTotal):
        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            identified, total = super().evaluate(scope)
            return identified.model_copy(update=change), total

    with pytest.raises(ValueError):
        investigate(_plan(), _window(32), methods=(BrokenIdentification(),))


def test_estimation_may_abstain_after_successful_identification() -> None:
    class UnstableFit(_ExternalTotal):
        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            identified, _ = super().evaluate(scope)
            refused = scope.record(
                self.contract, "total", "abstained", "unstable_refits"
            )
            return identified, refused

    report = investigate(_plan(), _window(32), methods=(UnstableFit(),))
    (verdict,) = report.dossier.proposals[0].verdicts
    assert verdict.identification == "identified"
    assert verdict.estimation == "abstained"
    assert [r.status for r in report.records if r.method == "external"] == [
        "identified",
        "abstained",
    ]


@pytest.mark.parametrize("endpoint", ["source", "target"])
def test_extension_cannot_claim_variables_outside_its_projection(
    endpoint: str,
) -> None:
    class ForeignVariable(_ExternalTotal):
        contract = _ExternalTotal.contract.model_copy(
            update={"capabilities": ("diagnostic",)}
        )

        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            scope.frame["z"] = 0.0
            row = scope.record(self.contract, "diagnostic", "evaluated", "test")
            return (row.model_copy(update={endpoint: "z"}),)

    plan = _plan(graphs=[_graph("a", "xy")])
    with pytest.raises(ValueError):
        investigate(plan, _window(32), methods=(ForeignVariable(),))


def test_in_place_preprocessing_cannot_change_a_sibling_estimate() -> None:
    """A provider rewriting one outcome must leave its sibling's inputs intact."""
    from amarth.structural import AdditiveModel

    class Preprocessor(_ExternalTotal):
        contract = _ExternalTotal.contract.model_copy(
            update={"capabilities": ("diagnostic",)}
        )

        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            assert scope.graph is not None
            if scope.graph.name == "b":
                scope.frame["y"] = -scope.frame["y"]
            return (
                scope.record(self.contract, "diagnostic", "evaluated", "ok"),
            )

    plan = _plan(graphs=[_graph("a", "xy"), _graph("b", "xy")])
    report = investigate(
        plan, _window(64), methods=(Preprocessor(), AdditiveModel())
    )
    left, right = (r for r in report.records if r.kind == "total")
    assert left.value is not None and left.value > 0
    assert left.value == right.value
    (comparison,) = (r for r in report.records if r.kind == "comparison")
    assert comparison.value == 0


def test_provider_cannot_issue_its_own_study_comparison() -> None:
    class ForgedComparison(_ExternalTotal):
        contract = _ExternalTotal.contract.model_copy(
            update={"capabilities": ("comparison",)}
        )

        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            return (
                scope.record(self.contract, "comparison", "contradicted", "x"),
            )

    with pytest.raises(ValueError):
        investigate(_plan(), _window(32), methods=(ForgedComparison(),))


def test_lag_is_the_elapsed_time_along_the_edge() -> None:
    plan = _plan(
        graphs=[_graph("adjusted", "xm my")],
        variables=[
            {"name": name, "feature": f"sensor.{name}", "lag": lag}
            for name, lag in (("x", 3), ("m", 2), ("y", 0))
        ],
    )
    report = investigate(plan, _window(64))
    assert {
        r.lag
        for r in report.records
        if r.target == "m" and r.kind in ("hypothesis", "mechanism")
    } == {1}
    with pytest.raises(ValidationError):
        _plan(
            modifier="z",
            graphs=[_graph("adjusted", "xy zy")],
            variables=[
                {"name": name, "feature": f"sensor.{name}", "lag": lag}
                for name, lag in (("x", 3), ("z", 2), ("y", 0))
            ],
        )


def test_scientific_extension_uses_only_declared_variables_and_assumptions() -> (
    None
):
    class IndependentMethod:
        contract = Method(
            name="independent",
            version="2",
            capabilities=("diagnostic",),
            assumptions=("exchangeable",),
            requirements=("paired",),
            identification="none",
            estimation="sample_mean",
            evaluation=("sample_support",),
            minimum_samples=16,
        )

        def evaluate(self, scope: Scope) -> tuple[Record, ...]:
            assert set(scope.frame.columns) == {"x", "y"}
            return (
                scope.record(
                    self.contract,
                    "diagnostic",
                    "evaluated",
                    "response_mean",
                    value=float(scope.frame["y"].mean()),
                ),
            )

    plan = _plan(
        graphs=[
            _graph("ineligible", "xy"),
            {**_graph("eligible", "xy"), "assumptions": ["exchangeable"]},
        ]
    )
    result = investigate(plan, _window(64), methods=(IndependentMethod(),))
    assert any(
        r.graph == "ineligible" and r.status == "abstained"
        for r in result.records
    )
    assert [r.graph for r in result.records if r.kind == "diagnostic"] == [
        "eligible"
    ]
    assert result.methods[-1].version == "2"


def test_scope_search_only_returns_admitted_candidates_with_support() -> None:
    base = _window(160)
    samples = tuple(
        sample.model_copy(
            update={
                "graph_node_id": node,
                "scalar_values": {
                    "x": sample.scalar_values["x"],
                    "y": sample.scalar_values[key],
                },
            }
        )
        for sample in base.observations
        for node, key in (("unit-a", "y"), ("unit-b", "z"))
    )
    plan = _plan(graphs=[], max_objects=2, max_candidates=1)
    report = investigate(
        plan, base.model_copy(update={"observations": samples})
    )
    selected = [
        r
        for r in report.records
        if r.kind == "scope" and r.status == "associated"
    ]
    assert len(selected) == 1 and selected[0].samples == 160
    assert selected[0].value is not None and selected[0].value > 0.95
    focused = _plan(
        graphs=[],
        variables=[
            {
                "feature": f"sensor.{name}",
                "name": name,
                "node": selected[0].detail,
            }
            for name in "xy"
        ],
    )
    subset = investigate(
        focused, base.model_copy(update={"observations": samples})
    )
    assert any(
        r.kind == "association" and r.value == selected[0].value
        for r in subset.records
    )
    assert "unit-a" not in report.model_dump_json()
    assert not any(r.status == "estimated" for r in report.records)


def test_refutation_reports_permuted_contrast_separately() -> None:
    report = investigate(_plan(), _window(450))
    (placebo,) = (r for r in report.records if r.kind == "placebo")
    assert (
        placebo.status == "evaluated"
        and placebo.lower is not None
        and placebo.upper is not None
    )
    assert placebo.lower < 0 < placebo.upper and placebo.upper < 3


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"intervention": 1e6}, "outside_observed_support"),
        ({"graphs": [_graph("reverse", "yx")]}, "no_directed_path"),
        ({"block_size": 64}, "insufficient_independent_blocks"),
        ({"modifier": "z", "block_size": 2}, "requires_independent_cross_fit"),
        ({"modifier": "m"}, "requires_pre_treatment_modifier"),
    ],
)
def test_ineligible_design_retains_reason_without_numeric_effect(
    options: dict[str, object], reason: str
) -> None:
    if "modifier" in options:
        graph = _graph("adjusted", "zx zy xm xy my")
        graph["assumptions"] = _DML_ASSUMPTIONS
        options = {**options, "graphs": [graph]}
    report = investigate(_plan(**options), _window(160))
    (finding,) = (r for r in report.records if r.kind == "identification")
    assert finding.status == "abstained" and finding.detail == reason
    assert finding.value is None
    assert not any(
        r.status in ("identified", "estimated", "simulated")
        for r in report.records
    )


def test_missing_ticks_cannot_be_compressed_into_a_regular_series() -> None:
    base = _window(200)
    window = base.model_copy(update={"observations": base.observations[::2]})
    report = investigate(_plan(discovery_lag=2, block_size=4), window)
    assert {
        (r.kind, r.detail) for r in report.records if r.status == "abstained"
    } == {
        ("discovery", "requires_regular_varying_series"),
        ("identification", "irregular_temporal_support"),
    }
    assert not any(r.kind == "total" for r in report.records)


def test_compound_budgets_are_enforced_before_scientific_work() -> None:
    graphs = [_graph(f"g{i}", "zx zy xm xy my") for i in range(4)]
    with pytest.raises(ValidationError, match="refit budget"):
        _plan(graphs=graphs, scales=[1, 2], resamples=256)
    with pytest.raises(ValidationError, match="refit budget"):
        _plan(graphs=graphs, resamples=256, max_samples=8192)
    dense = [
        _graph(
            f"model{i}",
            "ab ac ad ae ax ay bc bd be bx by cd ce cx cy de dx dy ex xy",
        )
        for i in range(4)
    ]
    with pytest.raises(ValidationError, match="evidence budget"):
        _plan(
            graphs=dense,
            scales=[1, 2, 3],
            variables=[
                {"name": n, "feature": f"sensor.{n}"} for n in "abcdexy"
            ],
        )


def test_reject_inconsistent_persisted_evidence() -> None:
    original = investigate(_plan(graphs=[]), _window(24))
    (refusal,) = (r for r in original.records if r.status == "abstained")
    invalid = refusal.model_dump()
    invalid["value"] = 0.0
    with pytest.raises(ValidationError, match="abstention"):
        Record.model_validate(invalid)
    (scope,) = (r for r in original.records if r.kind == "scope")
    invalid = scope.model_dump()
    invalid.update({"lower": 2.0, "upper": 1.0})
    with pytest.raises(ValidationError, match="interval"):
        Record.model_validate(invalid)
    with pytest.raises(ValueError, match="composition"):
        investigate(_plan(), _window(32), methods=())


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
