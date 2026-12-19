"""Mine measured upload and permission operations over a deployed GOL pipeline."""

import asyncio
import json
import sys
from time import monotonic_ns, time_ns
from uuid import uuid4

import pytest
from assertions import (
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
)
from authentication import browser_cookie_snapshot
from browser import run_browser_suite
from clients import (
    ONTOLOGY_ID,
    PIPELINE_ID,
    TENANT_ID,
    UPLOADER_ID,
    GraphQLOperationError,
    PipelineExecutionError,
    RelationshipSpec,
)
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_nonempty_string_field,
)
from gol_authoring import gol_access
from partition_scenario import committed, definition
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import start_streaming_pipeline

_MODEL = "galadril_inference.models.process.ObjectCentricProcess"
_REPORTS = 'query($id:String!){partitionReports(pipelineId:$id,stepId:"infer")}'
_HISTORY = 'query($id:String!){discoveryHistory(pipelineId:$id,stepId:"infer")}'
_SNAPSHOT = (
    "query($definition:String!){analyticalSnapshot(definition:$definition)}"
)


@pytest.fixture
def anyio_backend() -> str:
    """Use Vision's production event loop backend."""
    return "asyncio"


def _ontology() -> str:
    return f"""ontology {ONTOLOGY_ID} version "1.0.0" {{
        entity Sample {{
            field operation_id: String;
            field verb: String;
            field participants: List<String>;
            field kinds: List<String>;
            field roles: List<String>;
            field started: i64;
            field finished: i64;
            field service: String;
            field cohort: String;
        }}
        entity E2EObservation {{
            field pipeline_id: String;
            field step_id: String;
            field partition_report: String;
        }}
        {gol_access("Sample")}
        {gol_access("E2EObservation")}
    }}"""


def _graph() -> dict[str, object]:
    return definition(
        _MODEL,
        {
            "version": "1.0.0",
            "features": [
                "operation_id",
                "verb",
                "participants",
                "finished",
                "started",
                "service",
                "kinds",
                "roles",
            ],
            "axes": [{"kind": "category", "field": "cohort"}],
            "budget": 8,
            "discovery": {
                "series": "access_cycles",
                "max_depth": 1,
                "max_axes": 1,
                "parameters": {
                    "optional": "start_ms,resource,object_types,qualifiers",
                    "no_rework": True,
                    "detail_depth": 1,
                },
            },
        },
    )


async def _observe(scenario: GatewayScenario) -> tuple[bytes, int]:
    """Record elapsed client calls without storing keys, principals or tokens."""
    epoch = time_ns() // 1_000_000
    origin = monotonic_ns()
    rows: list[dict[str, object]] = []
    elapsed = 0

    def now() -> int:
        return epoch + (monotonic_ns() - origin) // 1_000_000

    def record(start: int, activity: str, cohort: str) -> None:
        nonlocal elapsed
        end = now()
        elapsed += end - start
        participants = [f"artifact:{cohort}"]
        kinds = ["artifact"]
        roles = ["created" if activity == "Upload" else "protected"]
        if activity != "Upload":
            kinds.append("grant")
            roles.append("revoked" if activity == "Revoke" else "checked")
            participants.append(f"grant:{cohort}")
        rows.append(
            {
                "operation_id": f"op{len(rows)}",
                "verb": activity,
                "participants": participants,
                "kinds": kinds,
                "roles": roles,
                "started": str(start),
                "finished": str(end),
                "service": "Gateway" if activity == "Upload" else "SpiceDB",
                "cohort": cohort,
            }
        )

    for cohort in ("first", "second"):
        start = now()
        key = await upload_fixture_text(
            scenario, b"Access lifecycle", f"cycle-{cohort}.txt"
        )
        record(start, "Upload", cohort)
        for expected in (True, False):
            # Separate successive calls at millisecond resolution. These pauses
            # are outside the measured intervals and never counted as work.
            await asyncio.sleep(0.002)
            if not expected:
                start = now()
                await scenario.spicedb.delete(
                    RelationshipSpec("raw", key, "parent", "tenant", TENANT_ID)
                )
                record(start, "Revoke", cohort)
                await asyncio.sleep(0.002)
            start = now()
            assert (
                await scenario.spicedb.allowed(
                    resource_type="raw",
                    resource_id=key,
                    permission="view",
                    user_id=UPLOADER_ID,
                )
                is expected
            )
            record(start, "Verify", cohort)
    return json.dumps(rows).encode(), elapsed


async def _read(
    scenario: GatewayScenario, token: str, *, admitted: bool
) -> dict[str, object]:
    reports: list[dict[str, object]] = []
    for query, field in (
        (_REPORTS, "partitionReports"),
        (_HISTORY, "discoveryHistory"),
    ):
        data = await scenario.gateway.execute(token, query, {"id": PIPELINE_ID})
        values = require_sequence(data[field], field)
        if not admitted:
            assert not values
            continue
        (value,) = values
        assert isinstance(value, str)
        assert not any(
            key in value
            for key in ("gol_receipt", "storage_path", "raw_payload")
        )
        reports.append(require_json_object(value, field))
    if not admitted:
        return {}
    report, history = reports
    assert report["run_id"] == history["run_id"]
    scan = require_mapping(history["discovery"], "discovery")
    assert scan["truncated"] is False
    assert any(
        require_mapping(item, "decision")["active"] is True
        for item in require_sequence(scan["findings"], "decisions")
    )
    return report


def _check(report: dict[str, object], elapsed: int) -> None:
    assert report["model"] == _MODEL
    assert report["revision"] and report["generation"] and report["data_digest"]
    nodes = require_sequence(report["nodes"], "multiscale nodes")
    assert len(nodes) == 3
    assert "tables" not in require_mapping(nodes[0], "root")
    local_elapsed = 0
    for node in nodes[1:]:
        detail = require_mapping(
            require_mapping(node, "group")["tables"], "group evidence"
        )
        (row,) = require_sequence(detail["summary"], "group summary")
        local = require_mapping(row, "group metrics")
        assert local["events"] == 4 and local["objects"] == 2
        duration = local["processing_ms"]
        assert isinstance(duration, int)
        local_elapsed += duration
    assert local_elapsed == elapsed
    tables = require_mapping(report["tables"], "process evidence")
    (total,) = require_sequence(tables["summary"], "summary")
    summary = require_mapping(total, "totals")
    assert summary["events"] == 8
    assert summary["objects"] == 4
    assert summary["repeats"] == 4
    assert summary["synchronizations"] == 6
    bindings = [
        require_mapping(row, "membership")
        for row in require_sequence(tables["bindings"], "roles")
    ]
    assert {
        (link["activity"], link["object_type"], link["qualifier"]): link[
            "count"
        ]
        for link in bindings
    } == {
        ("Upload", "artifact", "created"): 2,
        ("Verify", "artifact", "protected"): 4,
        ("Verify", "grant", "checked"): 4,
        ("Revoke", "artifact", "protected"): 2,
        ("Revoke", "grant", "revoked"): 2,
    }
    assert summary["processing_ms"] == elapsed
    assert "waiting_ms" not in summary and "cost_minor" not in summary
    edges = [
        require_mapping(row, "edge")
        for row in require_sequence(tables["edges"], "edges")
    ]
    assert {(row["source"], row["target"]) for row in edges} == {
        ("Upload", "Verify"),
        ("Verify", "Revoke"),
        ("Revoke", "Verify"),
    }
    assert require_sequence(tables["variants"], "variants")
    assert require_sequence(tables["diagnostics"], "diagnostics")


async def _catalog(scenario: GatewayScenario) -> int:
    response = await scenario.gateway.execute(
        scenario.uploader_token, "{analyticalDashboards}"
    )
    page = require_json_object(
        require_nonempty_string_field(response, "analyticalDashboards"),
        "dashboard catalog",
    )
    dashboards = require_sequence(page["items"], "visible dashboards")
    if dashboards:
        (item,) = dashboards
        key = require_nonempty_string_field(
            require_mapping(item, "dashboard"), "id"
        )
        saved = await scenario.gateway.execute(
            scenario.uploader_token,
            'query($id:String!){analyticalDashboard(id:$id,known:"{}")}',
            {"id": key},
        )
        envelope = require_json_object(
            require_nonempty_string_field(saved, "analyticalDashboard"),
            "dashboard",
        )
        projection = require_mapping(envelope["projection"], "saved projection")
        sources = require_mapping(projection["sources"], "sources")
        process = require_mapping(sources["process"], "process")
        edges = require_sequence(process["rows"], "saved transitions")
        assert {require_mapping(edge, "edge")["example"] for edge in edges} == {
            "op4",
            "op5",
            "op6",
        }
    return len(dashboards)


async def _replay(scenario: GatewayScenario, prior: dict[str, object]) -> None:
    """Change only the analysis cut. The signed root evidence must survive."""
    root, *_ = require_sequence(prior["nodes"], "original nodes")
    key = require_nonempty_string_field(require_mapping(root, "root"), "key")
    request = str(uuid4())
    manifest = {
        "galadril_partition": {
            "request_id": request,
            "pipeline": PIPELINE_ID,
            "step": "infer",
            "revision": prior["revision"],
            "inputs": [
                {
                    "kind": "replay",
                    "run_id": prior["run_id"],
                    "data_digest": prior["data_digest"],
                }
            ],
            "overrides": {key: "keep"},
        }
    }
    await upload_fixture_text(
        scenario, json.dumps(manifest).encode(), "e2e-record-02.txt"
    )
    await eventually(
        lambda: committed(2),
        timeout_seconds=420,
        abort_on=(PipelineExecutionError,),
        description="re-admitted process rerun",
    )

    async def read() -> dict[str, object]:
        data = await scenario.gateway.execute(
            scenario.uploader_token, _REPORTS, {"id": PIPELINE_ID}
        )
        reports = require_sequence(data["partitionReports"], "reports")
        assert len(reports) == 2
        for value in reports:
            assert isinstance(value, str)
            report = require_json_object(value, "report")
            if report.get("request_id") == request:
                return report
        raise AssertionError("Missing new process report")

    current = await eventually(
        read, timeout_seconds=120, description="process replay"
    )
    assert current["parent_run"] == prior["run_id"] != current["run_id"]
    assert current["revision"] == prior["revision"]
    assert current["data_digest"] == prior["data_digest"]
    assert current["tables"] == prior["tables"]
    (kept,) = require_sequence(current["nodes"], "replayed cut")
    assert require_mapping(kept, "root")["decision"] == "keep"
    history = await scenario.gateway.execute(
        scenario.uploader_token, _HISTORY, {"id": PIPELINE_ID}
    )
    (only,) = require_sequence(history["discoveryHistory"], "monitoring series")
    assert isinstance(only, str)
    assert require_json_object(only, "monitoring")["run_id"] == prior["run_id"]


def _dashboard(run: str, revision: str) -> str:
    return json.dumps(
        {
            "version": 1,
            "title": "Access lifecycle",
            "sources": [
                {
                    "id": "calls",
                    "label": "Verified operations",
                    "grain": "activity",
                    "input": {
                        "kind": "pipeline",
                        "pipeline": PIPELINE_ID,
                        "step": "infer",
                        "run": run,
                        "revision": revision,
                        "fields": [
                            "activity=@table.activities.activity",
                            "events=@table.activities.events",
                        ],
                    },
                }
            ],
            "fields": [
                {
                    "id": "activity",
                    "source": "calls",
                    "label": "Activity",
                    "kind": "text",
                },
                {
                    "id": "events",
                    "source": "calls",
                    "label": "Calls",
                    "kind": "integer",
                },
            ],
            "measures": [
                {
                    "id": "count",
                    "source": "calls",
                    "field": "events",
                    "op": "sum",
                    "label": "Operations",
                }
            ],
            "widgets": [
                {
                    "id": "pivot",
                    "title": "By activity",
                    "kind": "pivot",
                    "rows": ["activity"],
                    "columns": [],
                    "measures": ["count"],
                }
            ],
        }
    )


async def _denied(scenario: GatewayScenario, token: str, plan: str) -> None:
    await _read(scenario, token, admitted=False)
    with pytest.raises(GraphQLOperationError) as denied:
        await scenario.gateway.execute(token, _SNAPSHOT, {"definition": plan})
    denied.value.require_forbidden(("analyticalSnapshot",))


@pytest.mark.anyio
async def test_live_process_intelligence() -> None:
    """Check client-observed service operations against signed process evidence."""
    async with gateway_scenario() as scenario:
        await start_streaming_pipeline(
            scenario, definition=_graph(), ontology=_ontology()
        )
        data, elapsed = await _observe(scenario)
        key = await upload_fixture_text(scenario, data, "e2e-record.txt")
        await eventually(
            committed,
            timeout_seconds=420,
            abort_on=(PipelineExecutionError,),
            description="process execution and signed ESKG event",
        )
        user = scenario.uploader_token
        report = await eventually(
            lambda: _read(scenario, user, admitted=True),
            timeout_seconds=120,
            description="process findings and signed tables",
        )
        _check(report, elapsed)
        run = require_nonempty_string_field(report, "run_id")
        plan = _dashboard(
            run, require_nonempty_string_field(report, "revision")
        )
        response = await scenario.gateway.execute(
            user, _SNAPSHOT, {"definition": plan}
        )
        snapshot = require_json_object(
            require_nonempty_string_field(response, "analyticalSnapshot"),
            "snapshot",
        )
        calls = require_mapping(
            require_mapping(snapshot["sources"], "sources")["calls"],
            "activities",
        )
        rows = [
            require_mapping(row, "activity")
            for row in require_sequence(calls["rows"], "rows")
        ]
        assert len(rows) == 3
        assert {
            require_nonempty_string_field(row, "activity"): row["events"]
            for row in rows
        } == {"Upload": "2", "Verify": "4", "Revoke": "2"}
        await _denied(scenario, scenario.outsider_token, plan)
        await run_browser_suite(
            "process-live.spec.ts",
            {
                "cookies": browser_cookie_snapshot(UPLOADER_ID, TENANT_ID),
                "pipeline": PIPELINE_ID,
                "run": run,
            },
        )
        assert await _catalog(scenario) == 1
        assert await committed()
        await _replay(scenario, report)
        await scenario.spicedb.delete(
            RelationshipSpec("raw", key, "parent", "tenant", TENANT_ID)
        )
        await _denied(scenario, user, plan)
        assert await _catalog(scenario) == 0
        print(
            f"Process intelligence: 8 measured calls, 4 objects, client elapsed sum {elapsed} ms, revoked.",
            flush=True,
        )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
