"""Run a paired stochastic intervention and a second version submitted by Studio."""

import json
import sys
from statistics import median
from uuid import uuid4

import pytest
from assertions import require_json_object, require_mapping, require_sequence
from authentication import browser_cookie_snapshot
from browser import run_browser_suite
from clients import (
    PIPELINE_ID,
    TENANT_ID,
    UPLOADER_ID,
    GraphQLOperationError,
    RelationshipSpec,
)
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_nonempty_string_field,
)
from partition_scenario import source
from pipeline_ingestion import upload_fixture_text
from scenario_engine import (
    advance,
    assert_isolated,
    decision,
    deploy,
    optimization,
    reports,
    rollout,
    scalar,
    table,
)

_SNAPSHOT = (
    "query($definition:String!){analyticalSnapshot(definition:$definition)}"
)


@pytest.fixture
def anyio_backend() -> str:
    """Run database and broker clients on asyncio."""
    return "asyncio"


def _experiment() -> dict[str, object]:
    return {
        "version": 1,
        "seed": 7,
        "horizon": 4,
        "replications": 32,
        "workers": 2,
        "budget": 8192,
        "levels": [0, 1],
        "variables": [
            {
                "name": "inflow",
                "field": "reading",
                "mutable": True,
                "min": 0,
                "max": 100,
            },
            {"name": "stock", "value": 0},
            {"name": "drain", "value": 2, "mutable": True, "min": 0, "max": 20},
        ],
        "stages": [
            {
                "id": "balance",
                "method": "linear",
                "version": "1",
                "inputs": {
                    "inflow": "inflow",
                    "drain": "drain",
                    "stock": "stock",
                },
                "outputs": {"result": "stock"},
                "options": {
                    "weights": {"stock": 1, "inflow": 1, "drain": -1},
                    "noise": 0.2,
                },
            }
        ],
        "observe": ["stock"],
        "target": {"variable": "stock", "op": "le", "threshold": 10},
        "optimization": {
            "version": 1,
            "batch": 2,
            "evaluations": 2,
            "validation": 64,
            "cost_limit": 2,
            "decisions": [
                {
                    "name": "drain",
                    "variable": "drain",
                    "values": [1, 2, 3, 4],
                    "costs": [0, 1, 2, 3],
                }
            ],
            "objectives": [
                {
                    "name": "peak",
                    "direction": "min",
                    "measure": {
                        "metric": "stock",
                        "level": 1,
                        "aggregate": "max",
                    },
                }
            ],
            "constraints": [
                {
                    "name": "within",
                    "measure": {
                        "metric": "stock",
                        "level": 0,
                        "statistic": "success",
                        "success": {"op": "le", "threshold": 2},
                    },
                    "op": "ge",
                    "threshold": 0.9,
                },
                {
                    "name": "reliability",
                    "measure": {
                        "metric": "stock",
                        "level": 1,
                        "aggregate": "max",
                        "statistic": "success",
                        "success": {"op": "le", "threshold": 6},
                    },
                    "op": "ge",
                    "threshold": 0.9,
                },
            ],
        },
        "variants": [
            {
                "name": "stress",
                "changes": [
                    {"variable": "inflow", "value": 9, "at": 1, "until": 4}
                ],
            }
        ],
    }


def _dashboard(
    report: dict[str, object], *, solutions: bool = False, metrics: bool = False
) -> str:
    fields = (
        [
            "arm=@table.scenario_solutions.scenario",
            "node=@table.scenario_solutions.decision_drain",
            "amount=@table.scenario_solutions.objective_peak",
        ]
        if solutions
        else [
            "arm=@table.scenario_outcomes.scenario",
            "node=@table.scenario_outcomes.node",
            "amount=@table.scenario_outcomes.mean",
        ]
    )
    if metrics:
        fields = [
            "arm=@table.decision_metrics.arm",
            "node=@table.decision_metrics.node",
            "amount=@table.decision_metrics.mean",
        ]
    return json.dumps(
        {
            "version": 1,
            "title": "Observed stock" if metrics else "Simulated stock",
            "sources": [
                {
                    "id": "runs",
                    "label": "Observed outcomes"
                    if metrics
                    else "Simulated outcomes",
                    "grain": "arm",
                    "input": {
                        "kind": "pipeline",
                        "pipeline": PIPELINE_ID,
                        "step": "infer",
                        "run": report["run_id"],
                        "revision": report["revision"],
                        "fields": fields,
                    },
                }
            ],
            "fields": [
                {"id": key, "source": "runs", "label": key, "kind": kind}
                for key, kind in (
                    ("arm", "text"),
                    ("node", "decimal" if solutions else "text"),
                    ("amount", "decimal"),
                )
            ],
            "measures": [
                {
                    "id": "stock",
                    "role": "evaluated" if metrics else "simulated",
                    "source": "runs",
                    "field": "amount",
                    "op": "max",
                    "label": "Final stock",
                }
            ],
            "widgets": [
                {
                    "id": "result",
                    "title": "Final stock",
                    "kind": "pivot",
                    "rows": ["arm", "node"],
                    "columns": [],
                    "measures": ["stock"],
                }
            ],
        }
    )


def _check(report: dict[str, object], arm: str, expected: float) -> None:
    assert report["aggregate"] == {"location": 3.0}
    outcomes = table(report, "outcomes")
    assert len(outcomes) == 6
    assert {row["depth"] for row in outcomes} == {0, 1}
    totals: dict[str, float] = {}
    for row in outcomes:
        assert row["samples"] == 32 and row["metric"] == "stock"
        assert scalar(row, "p05") < scalar(row, "p50") < scalar(row, "p95")
        if row["depth"] == 0:
            totals[str(row["scenario"])] = scalar(row, "mean")
    assert totals["reference"] == pytest.approx(4, abs=0.5)
    assert totals[arm] == pytest.approx(expected, abs=0.5)
    assert totals[arm] - totals["reference"] == pytest.approx(expected - 4)
    (sensitivity,) = (
        row
        for row in table(report, "sensitivity")
        if row["scenario"] == arm and row["depth"] == 0
    )
    assert sensitivity["variable"] == "inflow"
    assert scalar(sensitivity, "effect") == pytest.approx(expected - 4)
    trajectory = table(report, "trajectory")
    assert len(trajectory) == 24
    assert {row["tick"] for row in trajectory} == set(range(1, 5))
    bins = table(report, "distribution")
    assert (
        sum(
            scalar(row, "count")
            for row in bins
            if row["scenario"] == arm and row["depth"] == 0
        )
        == 32
    )
    (risk,) = (
        row
        for row in table(report, "risk")
        if row["scenario"] == arm and row["depth"] == 0
    )
    assert scalar(risk, "probability") == float(expected < 10)
    assert scalar(risk, "risk") == float(expected > 10)


async def _denied(host: GatewayScenario, token: str, dashboard: str) -> None:
    assert not await reports(host, token)
    with pytest.raises(GraphQLOperationError) as denied:
        await host.gateway.execute(token, _SNAPSHOT, {"definition": dashboard})
    denied.value.require_forbidden(("analyticalSnapshot",))


async def _compare(
    host: GatewayScenario,
    report: dict[str, object],
    dashboard: str,
    *,
    solutions: bool = False,
    metrics: bool = False,
) -> None:
    result = await host.gateway.execute(
        host.uploader_token, _SNAPSHOT, {"definition": dashboard}
    )
    snapshot = require_json_object(
        require_nonempty_string_field(result, "analyticalSnapshot"), "snapshot"
    )
    runs = require_mapping(
        require_mapping(snapshot["sources"], "sources")["runs"], "runs"
    )
    rows = [
        require_mapping(row, "arm")
        for row in require_sequence(runs["rows"], "rows")
    ]
    if metrics:
        tables = require_mapping(decision(report)["tables"], "tables")
        expected_metrics = [
            require_mapping(r, "metric")
            for r in require_sequence(tables["decision_metrics"], "metrics")
        ]
        assert len(rows) == len(expected_metrics) == 2
        assert {
            (r["arm"], r["node"], float(str(r["amount"]))) for r in rows
        } == {
            (r["arm"], r["node"], scalar(r, "mean")) for r in expected_metrics
        }
        return
    if solutions:
        expected_rows = table(report, "solutions")
        assert len(rows) == len(expected_rows)
        solutions_by_arm = {
            (str(row["arm"]), float(str(row["node"]))): float(
                str(row["amount"])
            )
            for row in rows
        }
        for expected in expected_rows:
            assert solutions_by_arm[
                str(expected["scenario"]), scalar(expected, "decision_drain")
            ] == pytest.approx(scalar(expected, "objective_peak"))
        return
    assert len(rows) == len(table(report, "outcomes"))
    actual = {
        (str(r["arm"]), str(r["node"])): float(str(r["amount"])) for r in rows
    }
    for expected in table(report, "outcomes"):
        assert actual[
            str(expected["scenario"]), str(expected["node"])
        ] == pytest.approx(scalar(expected, "mean"))


async def _reject_relaxed_budget(
    host: GatewayScenario, prior: dict[str, object]
) -> None:
    """An authorized uploader cannot relax problem constraints on a replay."""
    scenario = require_mapping(prior["scenario"], "simulation")
    plan = require_mapping(scenario["plan"], "published plan")
    problem = require_mapping(plan["optimization"], "published problem")
    assert problem["cost_limit"] == 2
    control = {
        "galadril_partition": {
            "request_id": str(uuid4()),
            "pipeline": PIPELINE_ID,
            "revision": prior["revision"],
            "step": "infer",
            "inputs": [
                {
                    "kind": "replay",
                    "run_id": prior["run_id"],
                    "data_digest": prior["data_digest"],
                }
            ],
            "scenario": {
                "variants": plan["variants"],
                "optimization": {**problem, "cost_limit": 3},
            },
        }
    }
    response = await host.gateway.request(
        host.uploader_token,
        """
        mutation ChangeBudget($control: String!) {
          stageScenarioReplay(groupId: "default", control: $control, targetName: "e2e-record.txt")
        }
        """,
        {"control": json.dumps(control)},
    )
    assert response.status_code == 200
    payload = require_json_object(response.content, "replay denial")
    assert payload.get("data") is None
    (error,) = require_sequence(payload["errors"], "replay errors")
    denial = require_mapping(error, "denied change")
    assert denial["path"] == ["stageScenarioReplay"]
    assert denial["message"] == "Invalid scenario replay"


async def _compose(
    host: GatewayScenario, prior: dict[str, object], *, evaluated: bool = False
) -> str:
    """Feed one signed evidence grain into a new isolated experiment."""
    if evaluated:
        fields = [
            "region=@table.decision_metrics.arm",
            "tick=@table.decision_metrics.depth",
            "reading=@table.decision_metrics.mae",
        ]
        evaluation = require_mapping(decision(prior)["evaluation"], "holdout")
        readings = [
            scalar(require_mapping(p, "prediction"), "mae")
            for p in require_sequence(evaluation["predictions"], "predictions")
        ]
        count = 11
    else:
        fields = [
            "region=@table.scenario_trajectory.scenario",
            "tick=@table.scenario_trajectory.tick",
            "reading=@table.scenario_trajectory.mean",
        ]
        readings = [scalar(row, "mean") for row in table(prior, "trajectory")]
        count = 4
    request = str(uuid4())
    control: dict[str, object] = {
        "galadril_partition": {
            "request_id": request,
            "pipeline": PIPELINE_ID,
            "revision": prior["revision"],
            "step": "infer",
            "overrides": {},
            "inputs": [
                {
                    "kind": "pipeline",
                    "pipeline": PIPELINE_ID,
                    "step": "infer",
                    "run": prior["run_id"],
                    "fields": fields,
                }
            ],
        }
    }
    await upload_fixture_text(
        host, json.dumps(control).encode(), f"e2e-record-{count:02}.txt"
    )
    await assert_isolated(count)
    current = await reports(host, host.uploader_token)
    (derived,) = (
        report
        for report in current.values()
        if report.get("request_id") == request
    )
    assert derived["data_digest"] != prior["data_digest"]
    assert "parent_run" not in derived
    assert require_mapping(derived["aggregate"], "aggregate")[
        "location"
    ] == pytest.approx(median(readings))
    return _dashboard(derived)


def _check_search(
    first: dict[str, object],
    second: dict[str, object],
    third: dict[str, object],
) -> None:
    """Only the second batch discovers a reliable, affordable control."""
    start, resumed, cached = map(optimization, (first, second, third))
    assert start["problem"] == resumed["problem"] == cached["problem"]
    assert start["proof"] != resumed["proof"]
    assert start["status"] == "indeterminate"
    assert start["selected"] is None and start["validation"] is None
    assert start["evaluated"] == resumed["reused"] == 2
    assert resumed["evaluated"] == cached["reused"] == 4
    assert resumed["status"] == "approximate"
    assert resumed["stochastic"] is True
    assert resumed["exhaustive"] is True
    previous = require_sequence(start["candidates"], "checkpoint")
    assert len(previous) == 2
    candidates = [
        require_mapping(candidate, "candidate")
        for candidate in require_sequence(resumed["candidates"], "search")
    ]
    assert len(candidates) == 3 and candidates[:2] == previous
    rounds = require_sequence(resumed["rounds"], "rounds")
    assert require_mapping(rounds[-1], "last batch")["rejected"] == [3]
    assert cached["candidates"] == candidates
    assert cached["validation"] == resumed["validation"]
    winner = candidates[-1]
    holdout = require_mapping(resumed["validation"], "validation")
    assert holdout["id"] == winner["id"] == resumed["selected"]
    assert scalar(resumed, "validation_start") >= 32
    for result in (winner, holdout):
        assert result["values"] == {"drain": 3}
        reliability = scalar(
            require_mapping(result["constraints"], "constraints"), "reliability"
        )
        assert 0.9 <= reliability <= 1
        assert result["feasible"] is True and result["cost"] == 2
        assert scalar(result, "gain") == pytest.approx(4)
        assert (
            scalar(require_mapping(result["uncertainty"], "errors"), "peak") > 0
        )
        # The higher-inflow region reaches (4 - 3) * 4 plus innovations.
        objectives = require_mapping(result["objectives"], "objectives")
        assert scalar(objectives, "peak") == pytest.approx(4, abs=0.5)
        assert len(require_sequence(result["outcomes"], "scope outcomes")) == 3
    assert winner["objectives"] != holdout["objectives"]


async def _check_replays(
    host: GatewayScenario, first: dict[str, object]
) -> tuple[str, dict[str, object]]:
    await assert_isolated(3)
    current = await reports(host, host.uploader_token)
    run = require_nonempty_string_field(first, "run_id")
    assert current.pop(run) == first
    (second,) = (
        report for report in current.values() if report["parent_run"] == run
    )
    replay = require_nonempty_string_field(second, "run_id")
    (third,) = (
        report for report in current.values() if report["parent_run"] == replay
    )
    for result in (second, third):
        assert result["base_run"] == run
        for key in ("data_digest", "generation", "revision"):
            assert result[key] == first[key]
    base = require_mapping(first["scenario"], "baseline")
    change = require_mapping(second["scenario"], "intervention")
    repeat = require_mapping(third["scenario"], "repeat")
    assert base["reference"] == change["reference"] == repeat["reference"]
    assert change["reused"] == ["reference"]
    assert set(require_sequence(repeat["reused"], "reused arms")) == {
        "reference",
        "alternative",
    }
    assert repeat["plan"] == change["plan"]
    assert repeat["tables"] == change["tables"]
    _check_search(first, second, third)
    await _compare(
        host, second, _dashboard(second, solutions=True), solutions=True
    )
    _check(second, "alternative", 8)
    await _compare(host, second, _dashboard(second))
    dashboard = _dashboard(third)
    await _compare(host, third, dashboard)
    return await _compose(host, third), third


def _pilot_rows(
    previous: dict[str, object], node: str, cohort: str
) -> list[dict[str, object]]:
    """Balanced prospective pilot with a reversal between two operating contexts."""
    return [
        {
            "unit": f"{cohort}_{context}_{arm}_{index}",
            "context": context,
            "arm": arm,
            "node": node,
            "at_ms": int(scalar(previous, "observed_ms")) + 1,
            "value": level if arm == "chosen" else 8,
            "propensity": 0.5,
        }
        for context, level in (("normal", 4), ("congested", 12))
        for arm in ("chosen", "reference")
        for index in range(4)
    ]


def _check_validation(report: dict[str, object]) -> None:
    """Check independent policy gain and calibration against the pilot oracle."""
    memory = decision(report)
    validation = require_mapping(memory["evaluation"], "evaluation")
    assert validation["stage"] == "validation"
    assert validation["count"] == 16 and validation["status"] == "estimated"
    assert validation["review"] == "improved"
    assert scalar(validation, "effect") == pytest.approx(0)
    assert scalar(validation, "voi") == pytest.approx(2)
    assert scalar(validation, "brier_gain") > 0
    predictions = [
        require_mapping(item, "prediction")
        for item in require_sequence(validation["predictions"], "predictions")
    ]
    (chosen,) = (row for row in predictions if row["arm"] == "chosen")
    assert chosen["mean"] == 8 and chosen["frequency"] == 0
    calibration = require_mapping(chosen["calibration"], "calibration")
    assert calibration["miscalibrated"] is True
    assert scalar(calibration, "forecast") >= 0.9
    assert scalar(calibration, "brier") == pytest.approx(
        scalar(calibration, "forecast") ** 2
    )
    effects = [
        require_mapping(item, "effect")
        for item in require_sequence(validation["effects"], "effects")
    ]
    assert {str(row["context"]): row["effect"] for row in effects} == {
        "normal": -4,
        "congested": 4,
    }
    policies = [
        require_mapping(item, "policy")
        for item in require_sequence(validation["policies"], "policies")
    ]
    (contextual,) = (row for row in policies if row["name"] == "contextual")
    assert scalar(contextual, "gain") == pytest.approx(2)
    assert scalar(contextual, "regret") == pytest.approx(0)


async def _learn(
    host: GatewayScenario, prior: dict[str, object]
) -> tuple[str, str]:
    (root,) = {
        str(row["node"])
        for row in table(prior, "outcomes")
        if row["depth"] == 0
    }
    executed = await rollout(host, prior, 4, "stock", 2, [root])
    learned = await advance(
        host,
        executed,
        8,
        "learning",
        "observe",
        rows=_pilot_rows(executed, root, "learning"),
    )
    evaluation = require_mapping(decision(learned)["evaluation"], "evaluation")
    assert evaluation["stage"] == "learning"
    proposal = require_mapping(evaluation["proposal"], "proposal")
    frozen = await advance(host, learned, 9, "frozen", "freeze")
    assert decision(frozen)["revision"] == proposal
    final = await advance(
        host,
        frozen,
        10,
        "evaluated",
        "observe",
        rows=_pilot_rows(frozen, root, "holdout"),
    )
    memory = decision(final)
    assert memory["revision"] == proposal
    assert memory["learning"] == evaluation
    warm_start = require_mapping(memory["proposal"], "reviewable proposal")
    (control,) = require_sequence(warm_start["decisions"], "controls")
    grid = require_mapping(control, "drain")
    assert grid["values"] == [2, 3, 1, 4]
    assert grid["costs"] == [1, 2, 0, 3]
    assert warm_start["cost_limit"] == 2
    _check_validation(final)
    dashboard = _dashboard(final, metrics=True)
    await _compare(host, final, dashboard, metrics=True)
    await _denied(host, host.outsider_token, dashboard)
    await run_browser_suite(
        "scenario-live.spec.ts",
        {
            "cookies": browser_cookie_snapshot(UPLOADER_ID, TENANT_ID),
            "pipeline": PIPELINE_ID,
            "run": final["run_id"],
            "proof": memory["proof"],
            "decision": True,
        },
    )
    return dashboard, await _compose(host, final, evaluated=True)


@pytest.mark.anyio
async def test_live_scenario_lab() -> None:
    """Align the authorized projection with immutable versions, then revoke the input."""
    plan: dict[str, object] = {
        "version": "1.0.0",
        "features": ["reading"],
        "axes": [{"field": "region", "kind": "category"}],
        "budget": 8,
    }
    rows: list[dict[str, object]] = [
        {
            "region": "north" if i < 2 else "south",
            "tick": str(i),
            "reading": value,
        }
        for i, value in enumerate((1.0, 3.0, 3.0, 5.0))
    ]
    async with gateway_scenario() as host:
        raw, first = await deploy(host, source(), plan, _experiment(), rows)
        _check(first, "stress", 28)
        await _reject_relaxed_budget(host, first)
        dashboard = _dashboard(first)
        await _compare(host, first, dashboard)
        await _denied(host, host.outsider_token, dashboard)
        solutions = _dashboard(first, solutions=True)
        await _denied(host, host.outsider_token, solutions)
        run = require_nonempty_string_field(first, "run_id")
        await run_browser_suite(
            "scenario-live.spec.ts",
            {
                "cookies": browser_cookie_snapshot(UPLOADER_ID, TENANT_ID),
                "pipeline": PIPELINE_ID,
                "run": run,
                "proof": optimization(first)["proof"],
            },
        )
        latest, completed = await _check_replays(host, first)
        metrics, derived = await _learn(host, completed)
        await host.spicedb.delete(
            RelationshipSpec("raw", raw, "parent", "tenant", TENANT_ID)
        )
        await _denied(host, host.uploader_token, metrics)
        await _denied(host, host.uploader_token, derived)
        await _denied(host, host.uploader_token, latest)
        await _denied(host, host.uploader_token, solutions)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
