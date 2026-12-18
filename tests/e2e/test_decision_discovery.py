"""Evaluate the same policy across two discovered populations using a signed raw observation source."""

import json
import sys
from hashlib import sha256

import pytest
from assertions import require_mapping, require_sequence
from clients import TENANT_ID, RelationshipSpec
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_nonempty_string_field,
)
from partition_scenario import source
from pipeline_ingestion import upload_fixture_text
from scenario_engine import (
    advance,
    decision,
    deploy,
    optimization,
    reports,
    rollout,
    scalar,
    table,
)


@pytest.fixture
def anyio_backend() -> str:
    """Run database and broker clients on asyncio."""
    return "asyncio"


def _experiment() -> dict[str, object]:
    return {
        "version": 1,
        "seed": 4,
        "horizon": 1,
        "replications": 16,
        "workers": 1,
        "budget": 4096,
        "levels": [0, 1],
        "variables": [
            {"name": "reading", "field": "reading"},
            {
                "name": "removal",
                "value": 0,
                "min": 0,
                "max": 2,
                "mutable": True,
            },
            {"name": "balance", "value": 0},
        ],
        "stages": [
            {
                "id": "transfer",
                "method": "linear",
                "version": "1",
                "inputs": {"initial": "reading", "out": "removal"},
                "outputs": {"result": "balance"},
                "options": {"noise": 0.1, "weights": {"initial": 1, "out": -1}},
            }
        ],
        "observe": ["balance"],
        "target": {"variable": "balance", "op": "le", "threshold": 10},
        "variants": [
            {
                "name": "moderate",
                "changes": [{"variable": "removal", "value": 1}],
            }
        ],
        "optimization": {
            "version": 1,
            "batch": 2,
            "evaluations": 3,
            "validation": 32,
            "constraints": [
                {
                    "name": "overall",
                    "op": "ge",
                    "threshold": 0.9,
                    "measure": {
                        "metric": "balance",
                        "level": 0,
                        "statistic": "success",
                        "success": {"op": "le", "threshold": 10},
                    },
                }
            ],
            "decisions": [
                {"name": "dose", "variable": "removal", "values": [0, 1, 2]}
            ],
            "objectives": [
                {
                    "name": "peak",
                    "direction": "min",
                    "measure": {
                        "metric": "balance",
                        "level": 1,
                        "aggregate": "max",
                    },
                }
            ],
        },
    }


def _outcomes(
    groups: list[str], root: str, parent: dict[str, object], cohort: str
) -> list[dict[str, object]]:
    """Allocate disjoint units to the two groups and an independent regional pilot."""
    return [
        {
            "unit": f"{cohort}_{i}_{arm}_{j}",
            "node": node,
            "arm": arm,
            "context": "cohort",
            "propensity": 0.5,
            "at_ms": int(scalar(parent, "observed_ms")) + 1,
            "value": baseline + (effect if arm == "chosen" else 0),
        }
        for i, (node, baseline, effect) in enumerate(
            ((groups[0], 10, -2), (groups[1], 10, 2), (root, 12, 0))
        )
        for arm in ("chosen", "reference")
        for j in range(4)
    ]


async def _validate_revision(
    host: GatewayScenario,
    learned: dict[str, object],
    groups: list[str],
    root: str,
) -> dict[str, object]:
    frozen = await advance(host, learned, 6, "frozen", "freeze")
    final = await advance(
        host,
        frozen,
        7,
        "evaluated",
        "observe",
        rows=_outcomes(groups, root, frozen, "future"),
    )
    memory = decision(final)
    assert memory["revision"] == decision(frozen)["revision"]
    evaluation = require_mapping(memory["evaluation"], "forward evaluation")
    assert evaluation["review"] == "improved"
    assert scalar(evaluation, "effect") == pytest.approx(0)
    assert scalar(evaluation, "voi") == pytest.approx(2 / 3)
    policies = [
        require_mapping(p, "policy")
        for p in require_sequence(evaluation["policies"], "policies")
    ]
    (contextual,) = (p for p in policies if p["name"] == "contextual")
    assert scalar(contextual, "gain") == pytest.approx(2 / 3)
    assert scalar(evaluation, "brier_gain") == pytest.approx(1)
    for row in require_sequence(evaluation["predictions"], "predictions"):
        prediction = require_mapping(row, "prediction")
        if prediction["node"] == root:
            calibration = require_mapping(
                prediction["calibration"], "root forecast"
            )
            assert (
                calibration["miscalibrated"] and calibration["frequency"] == 0
            )
        else:
            assert prediction["calibration"] is None
    return final


@pytest.mark.anyio
async def test_realized_effects_differ_across_detected_groups() -> None:
    """Trace scores, measured effects and evidence revocation at the same node coordinates."""
    plan: dict[str, object] = {
        "version": "1.0.0",
        "features": ["reading"],
        "axes": [{"field": "region", "kind": "category"}],
        "budget": 8,
        "discovery": {
            "series": "regions",
            "alpha": 0.05,
            "max_axes": 1,
            "max_depth": 1,
        },
    }
    rows: list[dict[str, object]] = [
        {"region": region, "tick": str(i), "reading": float(offset + i % 8)}
        for region, offset in (("low", 0), ("high", 10))
        for i in range(64)
    ]
    async with gateway_scenario() as host:
        _, initial = await deploy(
            host,
            source(),
            plan,
            _experiment(),
            rows,
            model="galadril_inference.models.discovery.DistributionShift",
        )
        discovery = require_mapping(initial["discovery"], "discovery")
        findings = [
            require_mapping(f, "finding")
            for f in require_sequence(discovery["findings"], "findings")
        ]
        nodes = sorted(
            require_nonempty_string_field(f, "node")
            for f in findings
            if f["active"]
        )
        assert len(nodes) == 2
        search = optimization(initial)
        assert search["status"] == "approximate" and search["exhaustive"]
        assert require_mapping(search["validation"], "validation")["feasible"]
        opportunities = [
            require_mapping(o, "opportunity")
            for o in require_sequence(search["opportunities"], "opportunities")
        ]
        assert {
            o["node"] for o in opportunities if o["source"] == "discovery"
        } == set(nodes)
        (root,) = {
            str(r["node"])
            for r in table(initial, "outcomes")
            if r["depth"] == 0
        }
        executed = await rollout(
            host, initial, 1, "balance", 10, [*nodes, root]
        )
        data = json.dumps(_outcomes(nodes, root, executed, "pilot")).encode()
        key = await upload_fixture_text(host, data, "decision-outcomes.txt")
        learned = await advance(
            host,
            executed,
            5,
            "learning",
            "observe",
            key=key,
            sha256=sha256(data).hexdigest(),
        )
        memory = decision(learned)
        assert key not in json.dumps(learned)
        event = require_mapping(
            require_sequence(memory["history"], "history")[-1], "observation"
        )
        assert event["source"] == "raw"
        assert event["digest"] == sha256(data).hexdigest()
        evaluation = require_mapping(memory["evaluation"], "evaluation")
        assert evaluation["status"] == "estimated" and evaluation[
            "effect"
        ] == pytest.approx(0)
        effects = [
            require_mapping(e, "effect")
            for e in require_sequence(evaluation["effects"], "effects")
        ]
        assert {e["node"]: e["effect"] for e in effects} == {
            nodes[0]: -2,
            nodes[1]: 2,
            root: 0,
        }
        final = await _validate_revision(host, learned, nodes, root)
        assert not await reports(host, host.outsider_token)
        await host.spicedb.delete(
            RelationshipSpec("raw", key, "parent", "tenant", TENANT_ID)
        )
        remaining = await reports(host, host.uploader_token)
        assert learned["run_id"] not in remaining
        assert final["run_id"] not in remaining
        assert remaining[str(executed["run_id"])] == executed


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
