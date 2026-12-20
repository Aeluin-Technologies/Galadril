"""Exercise isolated scenarios on a real deployed partition pipeline."""

import json
import re
from uuid import uuid4

import psycopg
from assertions import (
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
)
from clients import PIPELINE_ID, POSTGRES_DSN, TENANT_ID, PipelineExecutionError
from gateway_scenario import GatewayScenario, require_nonempty_string_field
from partition_scenario import committed, definition
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import start_streaming_pipeline

_QUERY = 'query($id:String!){partitionReports(pipelineId:$id,stepId:"infer")}'


async def reports(
    host: GatewayScenario, token: str
) -> dict[str, dict[str, object]]:
    """Read only reports released for this session through the public Gateway."""
    response = await host.gateway.execute(token, _QUERY, {"id": PIPELINE_ID})
    result: dict[str, dict[str, object]] = {}
    for encoded in require_sequence(response["partitionReports"], "reports"):
        assert isinstance(encoded, str)
        assert not any(
            key in encoded
            for key in ("gol_receipt", "storage_path", "raw_payload")
        )
        report = require_json_object(encoded, "partition")
        run = require_nonempty_string_field(report, "run_id")
        assert run not in result
        result[run] = report
    return result


async def assert_isolated(count: int) -> None:
    """Require the exact signed event count and no operational or causal state."""
    await eventually(
        lambda: committed(count),
        timeout_seconds=360,
        abort_on=(PipelineExecutionError,),
        description="isolated simulation and signed ESKG event",
    )
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            """SELECT
                (SELECT COUNT(*) FROM entity_states WHERE tenant_id = %s),
                (SELECT COUNT(*) FROM entity_embeddings WHERE tenant_id = %s),
                (SELECT COUNT(*) FROM causal_runs WHERE tenant_id = %s),
                (SELECT COUNT(*) FROM eskg_events WHERE tenant_id = %s)""",
            (TENANT_ID,) * 4,
        )
        assert await cursor.fetchone() == (0, 0, 0, count)


async def deploy(
    host: GatewayScenario,
    ontology: str,
    plan: dict[str, object],
    experiment: dict[str, object],
    rows: list[dict[str, object]],
    *,
    model: str = "galadril_inference.models.statistics.RobustLocation",
) -> tuple[str, dict[str, object]]:
    """Publish the experiment, admit original observations and wait for the signed result."""
    graph = definition(model, plan)
    infer, sink = require_sequence(graph["pipeline"], "scenario pipeline")
    params = require_mapping(
        require_mapping(infer, "infer")["params"], "settings"
    )
    params["scenario"] = experiment
    require_mapping(sink, "sink")["ontology_required"] = True
    await start_streaming_pipeline(host, definition=graph, ontology=ontology)
    key = await upload_fixture_text(
        host, json.dumps(rows).encode(), "e2e-record.txt"
    )
    await assert_isolated(1)

    async def read() -> dict[str, object] | None:
        current = await reports(host, host.uploader_token)
        if not current:
            return None
        (report,) = current.values()
        return report

    result = await eventually(
        read, timeout_seconds=120, description="authorized simulation"
    )
    assert result["generation"] and result["revision"] and result["data_digest"]
    assert result["pipeline"] == PIPELINE_ID
    assert not await reports(host, host.outsider_token)
    return key, result


def table(report: dict[str, object], name: str) -> list[dict[str, object]]:
    """Return one signed simulation table, independently of observed estimates."""
    scenario = require_mapping(report["scenario"], "scenario")
    assert scenario["version"] == 1
    assert len(require_nonempty_string_field(scenario, "reference")) == 64
    tables = require_mapping(scenario["tables"], "tables")
    return [
        require_mapping(row, name)
        for row in require_sequence(tables["scenario_" + name], name)
    ]


def optimization(report: dict[str, object]) -> dict[str, object]:
    """Require a versioned optimization proof in the authorized simulation."""
    scenario = require_mapping(report["scenario"], "simulation")
    search = require_mapping(scenario["optimization"], "optimization")
    assert search["version"] == 1
    for field in ("problem", "proof"):
        digest = require_nonempty_string_field(search, field)
        assert re.fullmatch("[0-9a-f]{64}", digest)
    assert require_sequence(search["opportunities"], "opportunities")
    return search


def scalar(row: dict[str, object], field: str) -> float:
    """Require a numeric cell in signed outcomes, excluding booleans and strings."""
    value = row[field]
    assert isinstance(value, (int, float)) and not isinstance(value, bool)
    return value


def decision(report: dict[str, object]) -> dict[str, object]:
    """Require the embedded decision record to reference the immutable search."""
    memory = require_mapping(report["decision"], "decision")
    assert memory["version"] == 1
    assert memory["proof"] == optimization(report)["proof"]
    return memory


async def advance(
    host: GatewayScenario,
    prior: dict[str, object],
    count: int,
    phase: str,
    kind: str,
    **payload: object,
) -> dict[str, object]:
    """Publish an attested event and verify its authorized signed parent."""
    request = str(uuid4())
    control = {
        "galadril_partition": {
            "request_id": request,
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
            "decision": {"version": 1, "kind": kind, **payload},
        }
    }
    staged = await host.gateway.execute(
        host.uploader_token,
        """mutation Stage($control:String!, $name:String!){
          stageScenarioReplay(groupId:"default",control:$control,targetName:$name)
        }""",
        {"control": json.dumps(control), "name": f"e2e-record-{count:03}.txt"},
    )
    key = require_nonempty_string_field(staged, "stageScenarioReplay")
    await host.gateway.execute(
        host.uploader_token,
        """mutation Complete($key:String!,$name:String!){
          completeUpload(stagingKey:$key,targetName:$name)
        }""",
        {"key": key, "name": f"e2e-record-{count:03}.txt"},
    )
    await assert_isolated(count)
    current = await reports(host, host.uploader_token)
    (report,) = (r for r in current.values() if r.get("request_id") == request)
    assert report["parent_run"] == prior["run_id"]
    assert current[str(prior["run_id"])] == prior
    assert report["scenario"] == prior["scenario"]
    memory = decision(report)
    assert memory["phase"] == phase
    history = require_sequence(memory["history"], "history")
    assert memory["sequence"] == len(history)
    event = require_mapping(history[-1], "event")
    assert event["kind"] == kind
    assert event["run"] == prior["run_id"]
    assert event["request_id"] == request
    if "decision" in prior:
        previous = decision(prior)
        assert memory["protocol"] == previous["protocol"]
        assert memory["origin"] == previous["origin"]
        assert history[:-1] == previous["history"]
    else:
        assert memory["origin"] == prior["run_id"]
        assert len(history) == 1
    return report


async def rollout(
    host: GatewayScenario,
    prior: dict[str, object],
    count: int,
    indicator: str,
    threshold: float,
    nodes: list[str],
    *,
    fraction: float = 1.0,
    alternative: str | None = None,
) -> dict[str, object]:
    """Register before approval and execution, without granting an operational effect."""
    protocol = {
        "indicator": indicator,
        "population": "cohort",
        "nodes": nodes,
        "objective": "min",
        "threshold": threshold,
        "horizon_ms": 3600000,
        "grace_ms": 60000,
        "design": "randomized",
        "assumptions": [
            "random_assignment",
            "no_interference",
            "consistency",
            "positive_support",
        ],
        "cost_weight": 0,
        "method": "paired_policy",
        "method_version": "1",
    }
    registered = await advance(
        host, prior, count + 1, "registered", "register", protocol=protocol
    )
    assert decision(registered)["approved"] is None
    candidate = alternative or require_nonempty_string_field(
        optimization(prior), "selected"
    )
    approved = await advance(
        host,
        registered,
        count + 2,
        "approved",
        "approve",
        candidate=candidate,
        reason="Measured pilot",
    )
    assert (
        require_mapping(decision(approved)["approved"], "approval")["candidate"]
        == candidate
    )
    assert decision(approved)["execution"] is None
    executed = await advance(
        host,
        approved,
        count + 3,
        "executed",
        "execute",
        fraction=fraction,
        receipt="pilot_receipt",
    )
    memory = decision(executed)
    assert (
        require_mapping(memory["execution"], "execution")["fraction"]
        == fraction
    )
    assert not memory["samples"] and memory["evaluation"] is None
    return executed
