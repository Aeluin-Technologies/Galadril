"""Outcome-independent family accounting and signed replay for adaptive scans."""

from collections.abc import Mapping

import pytest
from galadril_inference.common.types import ModelMeta
from galadril_inference.partition import (
    Axis,
    Capabilities,
    Plan,
    Report,
    Snapshot,
    Work,
    execute,
)
from galadril_inference.partition.discovery import (
    Comparison,
    Detector,
    DiscoveryModel,
    Signal,
)


class _Probe(DiscoveryModel):
    """Spy on the scheduler with deliberately outcome-dependent axis selection."""

    def meta(self) -> ModelMeta:
        return ModelMeta("test", "1")

    def capabilities(self) -> Capabilities:
        return Capabilities(overlap=True)

    def download(self, target_path: str) -> None:
        pass

    def load(self, artifact_path: str) -> None:
        pass

    def cleanup(self) -> None:
        pass

    def detector(
        self, parameters: Mapping[str, float | bool | str]
    ) -> Detector:
        return Detector(
            method="fixed",
            evaluation="conditional",
            assumptions="Test probe",
            min_rows=1,
            kind="test",
            phenomenon="contrast",
        )

    def rank_axis(
        self,
        axis: Axis,
        work: Work,
        groups: tuple[tuple[int, ...], ...],
        parameters: Mapping[str, float | bool | str],
    ) -> float:
        return float((axis.field == "a") == bool(work.rows[0]["x"]))

    def compare(self, comparison: Comparison) -> Signal:
        sample = {r["id"] for r in comparison.work.rows}
        rest = {r["id"] for r in comparison.reference}
        assert sample.isdisjoint(rest)
        assert len(sample) + len(rest) == (
            8 if comparison.work.depth == 1 else 4
        )
        return Signal(
            value=3.0,
            threshold=2.0,
            active=True,
            priority=1.0,
            evidence={"n": float(len(sample))},
            p_value=0.001 if comparison.work.rows[0]["x"] else 0.01,
        )


def _plan(**options: object) -> Plan:
    return Plan.model_validate(
        {
            "features": ["id", "x"],
            "version": "1",
            "axes": [{"field": f, "kind": "category"} for f in ("a", "b")],
            "discovery": {"series": "stream", "max_axes": 1},
            **options,
        }
    )


def _rows(x: int) -> Snapshot:
    return Snapshot.model_validate(
        [{"id": i, "x": x, "a": i % 2, "b": (i // 2) % 2} for i in range(8)]
    )


def test_all_axis_orders_are_counted_before_selection() -> None:
    selected = execute(_Probe(), _plan(), _rows(1))
    other = execute(_Probe(), _plan(), _rows(0))
    assert selected.discovery and other.discovery
    assert selected.discovery.family_size == other.discovery.family_size == 12
    assert len(selected.discovery.findings) == 6
    assert len(other.discovery.findings) == 2
    assert selected.nodes[1].axis_index == 0 and other.nodes[1].axis_index == 1
    assert all(
        f.active and f.adjusted_p == pytest.approx(0.012)
        for f in selected.discovery.findings
    )
    assert all(
        not f.active and f.adjusted_p == pytest.approx(0.12)
        for f in other.discovery.findings
    )
    assert Report.model_validate_json(selected.model_dump_json()) == selected


def test_cut_replay_preserves_identity_and_refuses_new_data() -> None:
    report = execute(_Probe(), _plan(), _rows(0))
    plan = _plan(overrides={report.nodes[1].key: "split"})
    refined = execute(_Probe(), plan, _rows(0), prior=report)
    assert report.discovery and refined.discovery
    assert len(refined.discovery.findings) == 4
    assert refined.discovery.findings[:2] == report.discovery.findings
    assert refined == execute(_Probe(), plan, _rows(0))
    with pytest.raises(ValueError, match="Incompatible prior"):
        execute(_Probe(), plan, _rows(1), prior=report)


def test_outcome_and_rank_do_not_change_finding_keys() -> None:
    plan = _plan(discovery={"series": "stream", "max_axes": 2, "max_depth": 1})
    events = [execute(_Probe(), plan, _rows(x)).discovery for x in (0, 1)]
    first, second = events
    assert first and second
    assert {f.key for f in first.findings} == {f.key for f in second.findings}
    scoped = execute(
        _Probe(), _plan(discovery={"series": "other", "max_depth": 1}), _rows(1)
    )
    assert scoped.discovery
    assert not {f.key for f in first.findings}.intersection(
        f.key for f in scoped.discovery.findings
    )


def test_model_cannot_relabel_a_score_as_significance() -> None:
    class Invalid(_Probe):
        def detector(
            self, parameters: Mapping[str, float | bool | str]
        ) -> Detector:
            return (
                super()
                .detector(parameters)
                .model_copy(update={"kind": "score"})
            )

    with pytest.raises(ValueError):
        execute(Invalid(), _plan(), _rows(1))


@pytest.mark.parametrize(
    "opts",
    [
        {"alpha": 1},
        {"alpha": False},
        {"max_axes": 0},
        {"max_depth": 13},
        {"series": "a.b"},
        {"parameters": {"x": float("inf")}},
        {"parameters": {"x": {}}},
    ],
)
def test_bad_scan_request(opts: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _plan(discovery={"series": "sample", **opts})


def test_budget_does_not_reduce_the_correction_family() -> None:
    full = execute(_Probe(), _plan(), _rows(1))
    short = execute(_Probe(), _plan(budget=2), _rows(1))
    assert full.discovery and short.discovery
    assert len(short.nodes) == 1 and short.nodes[0].decision == "budget"
    assert short.discovery.family_size == full.discovery.family_size
    assert short.discovery.truncated and not short.discovery.findings
    limited = execute(_Probe(), _plan(), _rows(1), node_bytes=1024)
    assert limited.discovery and limited.discovery.truncated
    assert len(limited.nodes) == 1 and not limited.discovery.findings


def test_reject_unbound_or_tampered_finding_metrics() -> None:
    report = execute(_Probe(), _plan(), _rows(1))
    assert report.discovery
    first, *others = report.discovery.findings
    for changes in ({"node": "0" * 32}, {"adjusted_p": 0.0}, {"value": 4.0}):
        bad = report.discovery.model_copy(
            update={"findings": (first.model_copy(update=changes), *others)}
        )
        with pytest.raises(ValueError):
            Report.model_validate_json(
                report.model_copy(update={"discovery": bad}).model_dump_json()
            )
    with pytest.raises(ValueError):
        Report.model_validate_json(
            report.model_copy(
                update={"aggregate": {"active": 0.0}}
            ).model_dump_json()
        )


def test_reject_inconsistent_discovery_tree() -> None:
    """A support count, parent edge or node identity cannot be rebound."""
    report = execute(_Probe(), _plan(), _rows(1))
    root, child, *others = report.nodes
    for changes, reason in (
        ({"size": child.size + 1}, "support"),
        ({"key": root.key}, "support"),
        ({"parent": None}, "root"),
        ({"axis_index": 10}, "parent"),
        ({"depth": child.depth + 1}, "parent"),
        ({"parent": others[-1].key}, "parent"),
    ):
        nodes = (root, child.model_copy(update=changes), *others)
        with pytest.raises(ValueError, match=f"Invalid .*{reason}"):
            Report.model_validate_json(
                report.model_copy(update={"nodes": nodes}).model_dump_json()
            )
    assert report.discovery
    first, second, *rest = report.discovery.findings
    findings = (first.model_copy(update={"node": second.node}), second, *rest)
    discovery = report.discovery.model_copy(update={"findings": findings})
    with pytest.raises(ValueError, match="Duplicate comparison"):
        Report.model_validate_json(
            report.model_copy(update={"discovery": discovery}).model_dump_json()
        )


def test_budget_uses_next_ranked_complete_split() -> None:
    rows = Snapshot.model_validate(
        [{"id": i, "x": 1, "a": i, "b": i % 2} for i in range(8)]
    )
    plan = _plan(
        budget=3, discovery={"series": "stream", "max_axes": 1, "max_depth": 1}
    )
    result = execute(_Probe(), plan, rows)
    assert result.discovery and result.discovery.family_size == 10
    assert result.discovery.truncated
    assert [n.axis_index for n in result.nodes] == [None, 1, 1]
    assert len(result.discovery.findings) == 2


def test_test_forbids_grouping_by_its_own_response() -> None:
    with pytest.raises(ValueError, match="exclude response"):
        execute(
            _Probe(), _plan(axes=[{"kind": "category", "field": "x"}]), _rows(1)
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
