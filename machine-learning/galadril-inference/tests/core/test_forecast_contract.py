"""Contract checks independent of a numerical backend or weight provider."""

import random

import pytest
from galadril_inference.models.statistics import (
    MedianInterval,
    PooledMean,
    RobustLocation,
    WindowSmoother,
)
from galadril_inference.partition import (
    Capabilities,
    Estimate,
    Forecast,
    Memo,
    Node,
    Plan,
    Policy,
    Quantile,
    Report,
    Snapshot,
    Structure,
    Values,
    Work,
    execute,
)


def _plan(**options: object) -> Plan:
    return Plan.model_validate(
        {
            "features": ["v"],
            "axes": [{"kind": "hierarchy", "field": f} for f in ("a", "b")],
            "version": "1.0.0",
            **options,
        }
    )


def test_crossed_marginals_match_independent_contingency_tables() -> None:
    rng = random.Random(437)
    for count in range(1, 36):
        rows = [
            {"a": rng.randrange(3), "b": rng.randrange(4), "v": i}
            for i in range(count)
        ]
        data = Snapshot.model_validate(rows)
        report = execute(RobustLocation(), _plan(crossed=True), data)
        labels = {n.key: n.label for n in report.nodes}
        marginals = {
            (n.axis_index, n.label): n.size
            for n in report.nodes
            if n.depth == 1
        }
        cells = {
            (labels[n.parent], n.label): n.size
            for n in report.nodes
            if n.depth == 2 and n.parent
        }
        for index, field in enumerate(("a", "b")):
            for label in {row[field] for row in rows}:
                assert marginals[index, str(label)] == sum(
                    row[field] == label for row in rows
                )
        assert sum(cells.values()) == count
        assert (
            report.aggregate
            == execute(RobustLocation(), _plan(), data).aggregate
        )
        assert len({n.key for n in report.nodes}) == len(report.nodes)
        with pytest.raises(ValueError):
            execute(PooledMean(), _plan(crossed=True), data)


def test_distribution_shape_scoring_and_structures() -> None:
    distribution = Forecast(
        origin=1,
        step=5,
        point=(1.0, 3.0),
        quantiles=(
            Quantile(probability=0.25, values=(0.0, 2.0)),
            Quantile(probability=0.75, values=(2.0, 4.0)),
        ),
    )
    assert distribution.ticks == (6, 11)
    assert distribution.evaluate((1.0, 5.0)) == {
        "mae": 1.0,
        "pinball": 0.5,
        "coverage": 0.5,
        "nominal_coverage": 0.5,
    }
    output = Estimate(
        values={
            "future": distribution,
            "details": Structure(
                fields={"vector": (1.0, 2.0), "kind": "signal"}
            ),
        }
    )
    assert Estimate.model_validate_json(output.model_dump_json()) == output
    for invalid in [(), (1.0,), (1.0, float("nan"))]:
        with pytest.raises(ValueError):
            distribution.evaluate(invalid)
    for invalid_curve in [(1.0,), (0.0, 1.0), (1.0, float("inf"))]:
        with pytest.raises(ValueError):
            Forecast(
                origin=0,
                step=1,
                point=(0.0, 1.0),
                quantiles=(
                    distribution.quantiles[0],
                    Quantile(probability=0.75, values=invalid_curve),
                ),
            )


class _Last(RobustLocation):
    def capabilities(self) -> Capabilities:
        return Capabilities(
            forecast=True,
            max_horizon=4,
            max_nodes=2,
            reusable=True,
            refinement="one_level",
            evaluation="mae",
        )

    def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
        output: list[Estimate] = []
        for item in batch:
            assert item.forecast
            tick = item.rows[-1][item.forecast.tick]
            assert type(tick) is int
            output.append(
                Estimate(
                    values={
                        "next": Forecast(
                            origin=tick,
                            step=item.forecast.step,
                            point=(2.0,) * item.forecast.horizon,
                        )
                    }
                )
            )
        return tuple(output)

    def refine(self, node: Node, policy: Policy) -> str:
        return "keep" if node.depth else "split"


def test_horizon_and_tick_invalidate_cache_and_bound_work() -> None:
    memo = Memo()
    for tick, horizon, hits in [(1, 2, 0), (1, 2, 2), (1, 1, 0), (2, 1, 0)]:
        data = Snapshot.model_validate(
            [{"v": 2, "t": tick, "a": "a", "b": "b"}]
        )
        plan = _plan(forecast={"tick": "t", "horizon": horizon, "step": 1})
        report = execute(_Last(), plan, data, memo=memo)
        assert memo.hits == hits
        assert report.nodes[-1].decision == "keep"
        assert report.methods and report.methods.evaluation == "mae"
        assert len(report.nodes) == 2


def test_confidence_requires_explicit_assumptions_and_support() -> None:
    data = Snapshot.model_validate(
        [{"v": i, "a": str(i % 2), "b": "x"} for i in range(100)]
    )
    plan = _plan(policy={"interval_width": 100})
    with pytest.raises(ValueError, match="Unsupported diagnostic"):
        execute(RobustLocation(), plan, data)
    result = execute(MedianInterval(), plan, data)
    assert len(result.nodes) == 1
    interval = result.nodes[0].estimate.statistical
    assert interval and interval.lower < 49.5 < interval.upper
    assert interval.level == 0.95 and interval.samples == 100
    assert interval.method == "dkw_iid_median"


def test_interval_model_retains_a_precise_cut_and_scores_held_out_data() -> (
    None
):
    data = Snapshot.model_validate(
        [{"v": 4, "a": str(i % 2), "b": "x"} for i in range(32)]
    )
    model = MedianInterval()
    report = execute(model, _plan(), data)
    assert (
        report.methods
        and report.methods.refinement == "positive_interval_width"
    )
    assert len(report.nodes) == 1 and report.nodes[0].decision == "keep"
    assert model.evaluate(report.nodes[0].estimate, (2.0, 5.0)) == {"mae": 1.5}
    with pytest.raises(ValueError):
        model.evaluate(report.nodes[0].estimate, ())


def test_custom_composition_receives_every_crossed_margin() -> None:
    class CrossedSummary(RobustLocation):
        def capabilities(self) -> Capabilities:
            return Capabilities(
                overlap=True,
                aggregation="custom",
                composition="marginal_counts",
            )

        def compose(self, nodes: tuple[Node, ...]) -> Values:
            return {
                "counts": Structure(
                    fields={
                        "total": float(nodes[0].size),
                        "a": float(
                            sum(
                                n.size
                                for n in nodes
                                if n.depth == 1 and n.axis_index == 0
                            )
                        ),
                        "b": float(
                            sum(
                                n.size
                                for n in nodes
                                if n.depth == 1 and n.axis_index == 1
                            )
                        ),
                    }
                )
            }

    data = Snapshot.model_validate(
        [{"v": i, "a": str(i % 2), "b": str(i % 3)} for i in range(10)]
    )
    report = execute(CrossedSummary(), _plan(crossed=True), data)
    assert report.aggregate["counts"] == Structure(
        fields={"total": 10.0, "a": 10.0, "b": 10.0}
    )


def test_future_contract_rejects_stale_horizons_before_memo_commit() -> None:
    class WrongOrigin(_Last):
        def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
            return tuple(
                Estimate(
                    values={"next": Forecast(origin=0, step=1, point=(1.0,))}
                )
                for _ in batch
            )

    data = Snapshot.model_validate([{"v": 2, "t": 5, "a": "a", "b": "b"}])
    memo = Memo()
    with pytest.raises(ValueError, match="Forecast does not match"):
        execute(
            WrongOrigin(),
            _plan(forecast={"tick": "t", "step": 1, "horizon": 1}),
            data,
            memo=memo,
        )
    assert not memo.entries
    for request in [
        None,
        {"tick": "t", "step": 1, "horizon": 5},
        {"tick": "t", "step": 2**53, "horizon": 1},
    ]:
        with pytest.raises(ValueError):
            execute(_Last(), _plan(forecast=request), data, memo=memo)


def test_signed_replay_reuses_a_committed_cut_on_a_fresh_worker() -> None:
    rows = [{"a": i % 2, "b": str(i % 3), "v": i} for i in range(10)]
    data = Snapshot.model_validate(rows)
    plan = _plan(policy={"heterogeneity": 100})
    prior = execute(RobustLocation(), plan, data)
    transferred = Report.model_validate_json(prior.model_dump_json())
    refined = _plan(
        policy={"heterogeneity": 100}, overrides={prior.nodes[0].key: "split"}
    )
    fresh = Memo()
    replayed = execute(
        RobustLocation(), refined, data, prior=transferred, memo=fresh
    )
    assert fresh.hits == 1 and len(replayed.nodes) == 3
    assert replayed == execute(RobustLocation(), refined, data)
    for wrong_plan, wrong_data in [
        (refined, Snapshot.model_validate(rows[:-1])),
        (_plan(), data),
    ]:
        with pytest.raises(ValueError, match="Incompatible prior"):
            execute(RobustLocation(), wrong_plan, wrong_data, prior=prior)
    reconciled = execute(PooledMean(), _plan(), data)
    fresh = Memo()
    assert (
        execute(PooledMean(), _plan(), data, memo=fresh, prior=reconciled)
        == reconciled
    )
    assert fresh.hits == 0


def test_independent_worker_cuts_merge_without_duplicating_shared_nodes() -> (
    None
):
    data = Snapshot.model_validate(
        [{"a": i % 2, "b": str(i % 3), "v": i} for i in range(12)]
    )
    plan = _plan()
    expected = execute(RobustLocation(), plan, data)
    left, right = [
        execute(RobustLocation(), _plan(overrides={node.key: "keep"}), data)
        for node in expected.nodes
        if node.depth == 1
    ]
    for branches in [(left, right), (right, left)]:
        fresh = Memo()
        merged = execute(
            RobustLocation(), plan, data, memo=fresh, prior=branches
        )
        assert merged == expected
        assert fresh.hits == len(expected.nodes)
    root = right.nodes[0]
    changed = root.model_copy(
        update={"estimate": Estimate(values={"location": -1.0})}
    )
    conflict = right.model_copy(update={"nodes": (changed, *right.nodes[1:])})
    with pytest.raises(ValueError, match="Conflicting"):
        execute(RobustLocation(), plan, data, prior=(left, conflict))
    with pytest.raises(ValueError, match="branch"):
        execute(RobustLocation(), plan, data, prior=(left,) * 5)


def test_replay_checks_sequential_dependencies() -> None:
    data = Snapshot.model_validate(
        [{"a": i % 2, "t": i, "v": i} for i in range(10)]
    )
    plan = _plan(
        axes=[
            {"kind": "category", "field": "a"},
            {"kind": "time", "field": "t", "width": 2},
        ]
    )
    prior = execute(WindowSmoother(), plan, data)
    fresh = Memo()
    assert (
        execute(WindowSmoother(), plan, data, memo=fresh, prior=prior) == prior
    )
    assert fresh.hits == len(prior.nodes)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
