"""Conservation, adaptation and deterministic replay for real estimators."""

import random

import pytest
from galadril_inference.models.statistics import (
    PooledMean,
    RobustLocation,
    WindowSmoother,
)
from galadril_inference.partition.contracts import (
    Capabilities,
    Estimate,
    Plan,
    Snapshot,
    Work,
)
from galadril_inference.partition.execution import Memo, execute


def test_overlapping_membership_does_not_duplicate_total() -> None:
    plan = Plan.model_validate(
        {
            "axes": [{"kind": "time", "field": "t", "width": 10, "stride": 5}],
            "features": ["x"],
            "version": "1.0.0",
        }
    )
    rows = Snapshot.model_validate([{"t": 0, "x": 1}, {"t": 6, "x": 3}])
    result = execute(RobustLocation(), plan, rows)
    assert [part.size for part in result.nodes] == [2, 1, 2, 1]
    assert result.aggregate["location"] == 2


def test_incremental_replay_and_conservation() -> None:
    rng = random.Random(138)
    plan = Plan.model_validate(
        {
            "axes": [{"kind": "category", "field": "group"}],
            "features": ["x"],
            "version": "1.0.0",
            "workers": 3,
            "batch": 2,
        }
    )
    for size in range(2, 65):
        samples = [rng.randrange(100) for _ in range(size)]
        rows = [{"group": str(i % 6), "x": x} for i, x in enumerate(samples)]
        memo = Memo()
        first = execute(
            PooledMean(), plan, Snapshot.model_validate(rows), memo=memo
        )
        leaves = first.nodes[1:]
        assert sum(part.size for part in leaves) == size
        assert sum(
            part.size * part.estimate.number("mean") for part in leaves
        ) == pytest.approx(sum(samples))
        assert (
            execute(
                PooledMean(), plan, Snapshot.model_validate(rows), memo=memo
            )
            == first
        )
        assert memo.hits == len(first.nodes)


def _plan(**options: object) -> Plan:
    return Plan.model_validate(
        {
            "axes": [
                {"kind": "hierarchy", "field": "area"},
                {"kind": "category", "field": "group"},
            ],
            "features": ["x"],
            "version": "1.0.0",
            **options,
        }
    )


def test_adaptation_resources_and_manual_replay() -> None:
    data = Snapshot.model_validate(
        [
            {"x": x, "area": "a" if x < 5 else "b", "group": str(x)}
            for x in [0, 0, 6, 12]
        ]
    )
    policy = {"heterogeneity": 1}
    model = RobustLocation()
    report = execute(model, _plan(policy=policy), data)
    root, left, right, *leaves = report.nodes
    assert (root.decision, left.decision, right.decision) == (
        "split",
        "keep",
        "split",
    )
    assert [n.size for n in leaves] == [1, 1]
    bounded = execute(model, _plan(policy=policy, budget=4), data)
    assert bounded.nodes[-1].decision == "budget"
    merged = execute(model, _plan(policy={"min_samples": 2}), data)
    assert [(node.label, node.decision) for node in merged.nodes] == [
        ("", "split"),
        ("a", "split"),
        ("b", "merge"),
        ("0", "leaf"),
    ]
    manual = execute(
        model,
        _plan(policy=policy, overrides={left.key: "split", right.key: "merge"}),
        data,
    )
    assert [n.decision for n in manual.nodes] == [
        "split",
        "split",
        "merge",
        "leaf",
    ]
    with pytest.raises(ValueError, match="Unreachable"):
        execute(
            model, _plan(overrides={root.key: "keep", left.key: "split"}), data
        )


def test_changes_only_invalidate_dependent_estimates() -> None:
    plan = _plan()
    rows = [
        {"area": "a", "group": "1", "x": 1},
        {"area": "b", "group": "2", "x": 2},
    ]
    original = Snapshot.model_validate(rows)
    changed = Snapshot.model_validate([rows[0], {**rows[1], "x": 8}])
    memo = Memo()
    model = RobustLocation()
    execute(model, plan, original, memo=memo, scope="one")
    partial = execute(model, plan, changed, memo=memo, scope="one")
    assert memo.hits == 2
    assert partial == execute(model, plan, changed)
    execute(model, plan, changed, memo=memo, scope="two")
    assert memo.hits == 0
    pooled = PooledMean()
    execute(pooled, plan, original, memo=memo)
    execute(pooled, plan, changed, memo=memo)
    assert memo.hits == 0


def test_multivalued_relations_are_set_memberships_and_grid_is_nested() -> None:
    plan = _plan(
        axes=[
            {"kind": "relation", "field": "links"},
            {"kind": "grid", "field": "y", "longitude": "z", "width": 5},
        ]
    )
    rows = Snapshot.model_validate(
        [
            {"x": 10, "links": ["a", "a", "b"], "y": -1, "z": 0},
            {"x": 20, "links": ["b"], "y": 1, "z": 4},
        ]
    )
    result = execute(RobustLocation(), plan, rows)
    assert [(n.label, n.size) for n in result.nodes] == [
        ("", 2),
        ("a", 1),
        ("b", 2),
        ("-1,0", 1),
        ("-1,0", 1),
        ("0,0", 1),
    ]
    with pytest.raises(ValueError, match="disjoint"):
        execute(PooledMean(), plan, rows)


def test_window_boundaries_against_exhaustive_oracle() -> None:
    ticks = range(-13, 15)
    rows = Snapshot.model_validate([{"x": v, "t": v} for v in ticks])
    for width in range(1, 10):
        for step in range(1, width + 1):
            plan = _plan(
                axes=[
                    {
                        "kind": "time",
                        "field": "t",
                        "width": width,
                        "stride": step,
                    }
                ]
            )
            counts = {
                start: sum(start <= v < start + width for v in ticks)
                for start in range(-30, 20)
                if start % step == 0
            }
            report = execute(RobustLocation(), plan, rows)
            assert {
                int(node.label): node.size for node in report.nodes[1:]
            } == {k: v for k, v in counts.items() if v}


@pytest.mark.parametrize(
    "options",
    [
        {"workers": 0},
        {"budget": 513},
        {"features": []},
        {"batch": True},
        {"unknown": 1},
        {"policy": {"loss": float("inf")}},
        {"axes": [{"field": "t", "kind": "time", "width": 2, "stride": 3}]},
    ],
)
def test_invalid_plans_fail_closed(options: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _plan(**options)


def test_sequential_windows_are_scoped_to_each_parent() -> None:
    plan = _plan(
        axes=[
            {"kind": "category", "field": "area"},
            {"kind": "time", "field": "t", "width": 5},
        ],
        workers=4,
        batch=2,
    )
    model = WindowSmoother()
    data = Snapshot.model_validate(
        [
            {"area": "a", "t": 6, "x": 6},
            {"area": "a", "t": 0, "x": 2},
            {"area": "b", "t": 0, "x": 30},
            {"area": "b", "t": 5, "x": 10},
        ]
    )
    report = execute(model, plan, data)
    assert [
        n.estimate.values["level"] for n in report.nodes if n.depth == 2
    ] == [2, 4, 30, 20]
    assert [
        n.estimate.values["direction"] for n in report.nodes if n.depth == 2
    ] == ["initial", "up", "initial", "down"]
    with pytest.raises(ValueError):
        execute(model, _plan(), data)


def test_output_capacity_retains_whole_sibling_sets() -> None:
    data = Snapshot.model_validate(
        [{"x": index, "area": str(index), "group": "g"} for index in range(8)]
    )
    result = execute(RobustLocation(), _plan(), data, node_bytes=1024)
    assert [(node.size, node.decision) for node in result.nodes] == [
        (8, "budget")
    ]
    assert result.aggregate == {"location": 3.5}


def test_shared_context_and_failed_batch_are_atomic() -> None:
    class Shared(RobustLocation):
        incomplete = False

        def capabilities(self) -> Capabilities:
            return Capabilities(context="shared", max_batch=2, reusable=True)

        def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
            assert 0 < len(batch) <= 2
            for item in batch:
                if item.depth:
                    assert item.context and item.context.values == {
                        "location": 3.5
                    }
                else:
                    assert item.context is None
            if self.incomplete and batch[0].depth:
                return ()
            return super().estimate(batch)

    model = Shared()
    memo = Memo()
    plan = _plan(batch=8)
    rows = [
        {"x": index, "area": str(index // 4), "group": str(index)}
        for index in range(8)
    ]
    data = Snapshot.model_validate(rows)
    report = execute(model, plan, data, memo=memo)
    assert len(report.nodes) == 11
    model.incomplete = True
    with pytest.raises(ValueError):
        execute(model, plan, data, memo=memo, scope="other")
    assert execute(model, plan, data, memo=memo) == report
    assert memo.hits == 11


def test_estimate_types_round_trip_without_scalar_coercion() -> None:
    result = Estimate(
        values={"label": "1", "flag": True, "vector": (1.0, 2.0), "score": 1.0}
    )
    assert Estimate.model_validate_json(result.model_dump_json()) == result
    assert result.values["label"] == "1"
    with pytest.raises(ValueError):
        result.number("flag")
    with pytest.raises(ValueError):
        Estimate.model_validate({"values": {"vector": [1, float("nan")]}})


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
