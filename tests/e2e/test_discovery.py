"""Exercise discovery, selective follow-up and timeline reconstruction on a live DAG."""

import json
import sys
from collections.abc import Sequence
from copy import deepcopy
from time import perf_counter
from uuid import uuid4

import psycopg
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
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    GraphQLOperationError,
    PipelineExecutionError,
    RelationshipSpec,
    require_pipeline_execution_not_failed,
)
from gateway_scenario import GatewayScenario, gateway_scenario
from partition_scenario import definition, source
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import start_streaming_pipeline


@pytest.fixture
def anyio_backend() -> str:
    """Use the production asynchronous backend."""
    return "asyncio"


def _graph() -> dict[str, object]:
    graph = definition(
        "galadril_inference.models.discovery.DistributionShift",
        {
            "version": "1.0.0",
            "features": ["reading"],
            "budget": 12,
            "axes": [
                {"kind": "category", "field": "region"},
                {"kind": "category", "field": "tick"},
            ],
            "discovery": {
                "series": "stream",
                "alpha": 0.05,
                "max_axes": 1,
                "max_depth": 1,
            },
        },
    )
    infer, sink = require_sequence(graph["pipeline"], "DAG")
    producer = require_mapping(infer, "producer")
    require_mapping(producer["params"], "options")["investigate"] = True
    follow_up = deepcopy(producer)
    follow_up.update(
        step="measure",
        model="galadril_inference.models.statistics.RobustLocation",
        input_from=["infer"],
    )
    params = require_mapping(follow_up["params"], "measure")
    params.pop("investigate")
    params["partition"] = {
        "version": "1.0.0",
        "features": ["reading"],
        "axes": [{"kind": "category", "field": "region"}],
    }
    require_mapping(sink, "sink")["ontology_required"] = True
    downstream = {
        **require_mapping(sink, "sink"),
        "step": "measured",
        "input_from": ["measure"],
    }
    graph["pipeline"] = [producer, sink, follow_up, downstream]
    return graph


def _population(gap: int) -> bytes:
    return json.dumps(
        [
            {
                "region": region,
                "tick": str((i // 8) % 2),
                "reading": float(i % 8 + offset),
            }
            for region, offset in (("north", gap), ("south", 0))
            for i in range(64)
        ]
    ).encode()


async def _committed(count: int, investigations: int) -> bool:
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            """SELECT step,status,error FROM pipeline_executions
               WHERE tenant_id=%s AND pipeline LIKE %s""",
            (TENANT_ID, f"%/{PIPELINE_ID}/%"),
        )
        _check_steps(await cursor.fetchall(), count, investigations)
        return True


def _check_steps(
    rows: Sequence[tuple[object, object, object]],
    count: int,
    investigations: int,
) -> None:
    require_pipeline_execution_not_failed(rows)
    expected = [("infer", "completed"), ("sink", "completed")] * count + [
        ("measure", "completed"),
        ("measured", "completed"),
    ] * investigations
    assert sorted(
        (str(step), str(status)) for step, status, _ in rows
    ) == sorted(expected)


async def _history(
    scenario: GatewayScenario, token: str, count: int
) -> list[dict[str, object]]:
    data = await scenario.gateway.execute(
        token,
        'query($id:String!){discoveryHistory(pipelineId:$id,stepId:"infer")}',
        {"id": PIPELINE_ID},
    )
    encoded = require_sequence(data.get("discoveryHistory"), "history")
    assert len(encoded) == count
    rows: list[dict[str, object]] = []
    for value in encoded:
        assert isinstance(value, str)
        assert all(
            secret not in value
            for secret in ("gol_receipt", "storage_path", "raw_payload")
        )
        rows.append(require_json_object(value, "discovery"))
    return rows


def _status(result: dict[str, object], state: str) -> set[str]:
    scan = require_mapping(result["discovery"], "scan")
    assert scan["family_size"] == 4 and scan["truncated"] is False
    findings = require_sequence(scan["findings"], "comparisons")
    assert len(findings) == 2
    keys: set[str] = set()
    for entry in findings:
        finding = require_mapping(entry, "finding")
        assert finding["status"] == state and finding["kind"] == "test"
        assert finding["probability"] is None
        assert finding["active"] is (state != "resolved")
        if state != "resolved":
            assert finding["value"] == 1.0
            raw, corrected = finding["p_value"], finding["adjusted_p"]
            assert isinstance(raw, float) and isinstance(corrected, float)
            assert corrected == pytest.approx(4 * raw) and 0 < corrected < 0.05
        key = finding["key"]
        assert isinstance(key, str)
        keys.add(key)
    assert len(keys) == 2
    return keys


_SNAPSHOT = """query Read($definition:String!,$known:String) {
  analyticalSnapshot(definition:$definition,known:$known)
}"""
_SAVE = """mutation Save($definition:String!,$expected:String,$shared:Boolean!) {
  saveAnalyticalDashboard(id:"discoveries",definition:$definition,expected:$expected,shared:$shared)
}"""
_LOAD = """query Load($revision:String,$known:String) {
  analyticalDashboard(id:"discoveries",revision:$revision,known:$known)
}"""
_SCOPE = """query Scope($definition:String!,$snapshot:String!,$selection:String!) {
  analyticalScope(definition:$definition,snapshot:$snapshot,selection:$selection)
}"""


def _dashboard(run: object) -> dict[str, object]:
    return {
        "version": 1,
        "title": "Detection history",
        "group": "runs",
        "sources": [
            {
                "id": "scan",
                "grain": "finding",
                "label": "Signed findings",
                "input": {
                    "kind": "pipeline",
                    "pipeline": PIPELINE_ID,
                    "step": "infer",
                    "run": run,
                    "fields": [
                        "region=@finding.key",
                        "tick=@observed_ms",
                        "reading=@finding.value",
                    ],
                },
            }
        ],
        "fields": [
            {
                "id": "region",
                "source": "scan",
                "kind": "text",
                "label": "Region",
                "semantic": "region",
            },
            {
                "id": "tick",
                "source": "scan",
                "kind": "timestamp",
                "label": "Observed",
            },
            {
                "id": "reading",
                "source": "scan",
                "kind": "decimal",
                "label": "Estimate",
            },
        ],
        "measures": [
            {
                "id": "mean",
                "source": "scan",
                "field": "reading",
                "op": "mean",
                "role": "discovery",
                "label": "Mean",
            }
        ],
        "widgets": [
            {
                "id": "pivot",
                "title": "By region",
                "kind": "pivot",
                "rows": ["region"],
                "columns": [],
                "measures": ["mean"],
            }
        ],
    }


def _payload(response: dict[str, object], field: str) -> dict[str, object]:
    value = response[field]
    assert isinstance(value, str)
    assert all(
        s not in value
        for s in ("gol_receipt", "storage_path", "raw_payload", "owner_id")
    )
    return require_json_object(value, field)


async def _explore(
    scenario: GatewayScenario, opened: dict[str, object], keys: set[str]
) -> tuple[dict[str, object], list[object]]:
    user = scenario.uploader_token
    api = scenario.gateway
    plan = _dashboard(opened["run_id"])
    args: dict[str, object] = {"definition": json.dumps(plan)}
    started = perf_counter()
    first = _payload(
        await api.execute(user, _SNAPSHOT, args), "analyticalSnapshot"
    )
    cold = perf_counter() - started
    projections = require_mapping(first["sources"], "analytical sources")
    scan = require_mapping(projections["scan"], "scan")
    rows = require_sequence(scan["rows"], "analytical rows")
    assert len(rows) == 2
    assert {require_mapping(row, "row")["region"] for row in rows} == keys
    pins = {"scan": scan["snapshot"]}
    args["known"] = json.dumps(pins)
    started = perf_counter()
    delta = _payload(
        await api.execute(user, _SNAPSHOT, args), "analyticalSnapshot"
    )
    assert delta == {"sources": {}, "snapshot": first["snapshot"]}
    print(
        f"Authorized projections, rows=2 first_ms={cold * 1000:.2f} unchanged_ms={(perf_counter() - started) * 1000:.2f}",
        flush=True,
    )
    with pytest.raises(GraphQLOperationError) as forbidden:
        await api.execute(scenario.outsider_token, _SNAPSHOT, args)
    forbidden.value.require_forbidden(("analyticalSnapshot",))

    plan["state"] = {
        "pins": pins,
        "selections": [],
        "collections": [
            {"id": "prior", "label": "Prior", "source": "scan", "indices": [0]}
        ],
    }
    save = {"definition": json.dumps(plan), "shared": False}
    original = _payload(
        await api.execute(user, _SAVE, save), "saveAnalyticalDashboard"
    )
    assert original["owned"] is True and original["previous"] is None
    update = {**save, "expected": original["revision"], "shared": True}
    shared = _payload(
        await api.execute(user, _SAVE, update), "saveAnalyticalDashboard"
    )
    assert shared["previous"] == original["revision"] != shared["revision"]
    with pytest.raises(GraphQLOperationError) as conflict:
        await api.execute(user, _SAVE, update)
    (error,) = conflict.value.errors
    assert (
        require_mapping(error.get("extensions"), "save conflict")["code"]
        == "CONFLICT"
    )
    assert (
        _payload(
            await api.execute(user, _LOAD, {"revision": original["revision"]}),
            "analyticalDashboard",
        )
        == original
    )
    assert (
        _payload(await api.execute(user, _LOAD), "analyticalDashboard")
        == shared
    )
    for known, projection in [({}, first), (pins, delta)]:
        response = await api.execute(user, _LOAD, {"known": json.dumps(known)})
        assert _payload(response, "analyticalDashboard") == {
            "dashboard": shared,
            "projection": projection,
        }
    with pytest.raises(GraphQLOperationError) as unavailable:
        await api.execute(
            scenario.outsider_token, _LOAD, {"known": json.dumps(pins)}
        )
    unavailable.value.require_forbidden(("analyticalDashboard",))
    await run_browser_suite(
        "analytics-live.spec.ts",
        {
            "cookies": browser_cookie_snapshot(UPLOADER_ID, TENANT_ID),
            "keys": sorted(keys),
        },
    )
    assert await _committed(3, 2)
    scope = {
        "definition": json.dumps(plan),
        "snapshot": first["snapshot"],
        "selection": json.dumps([{"source": "scan", "indices": [0]}]),
    }
    with pytest.raises(GraphQLOperationError):
        await api.execute(user, _SCOPE, {**scope, "snapshot": "0" * 64})
    result = _payload(await api.execute(user, _SCOPE, scope), "analyticalScope")
    inputs = list(require_sequence(result["inputs"], "pinned inputs"))
    (selected,) = inputs
    assert require_mapping(selected, "selection")["kind"] == "analytical"
    return args, inputs


async def _denied_after_revoke(
    scenario: GatewayScenario, args: dict[str, object]
) -> None:
    for query, field, variables in [
        (_LOAD, "analyticalDashboard", {}),
        (_SNAPSHOT, "analyticalSnapshot", args),
    ]:
        with pytest.raises(GraphQLOperationError) as denied:
            await scenario.gateway.execute(
                scenario.uploader_token, query, variables
            )
        denied.value.require_forbidden((field,))
    page = _payload(
        await scenario.gateway.execute(
            scenario.uploader_token, "{analyticalDashboards}"
        ),
        "analyticalDashboards",
    )
    assert page["items"] == []


@pytest.mark.anyio
async def test_live_discovery() -> None:
    """One detector and one scientific follow-up, both normally provisioned."""
    async with gateway_scenario() as scenario:
        await start_streaming_pipeline(
            scenario, definition=_graph(), ontology=source()
        )

        async def read(n: int) -> list[dict[str, object]]:
            return await eventually(
                lambda: _history(scenario, scenario.uploader_token, n),
                timeout_seconds=120,
                description="authorized discovery timeline",
            )

        first = await upload_fixture_text(
            scenario, _population(100), "e2e-record-01.txt"
        )

        async def complete(n: int, expected: int) -> None:
            await eventually(
                lambda: _committed(n, expected),
                timeout_seconds=420,
                abort_on=(PipelineExecutionError,),
                description="signed detections and conditional investigation",
            )

        await complete(1, 1)
        (opened,) = await read(1)
        assert opened["investigate"] is True
        keys = _status(opened, "opened")
        assert await _history(scenario, scenario.outsider_token, 0) == []
        control = await upload_fixture_text(
            scenario, _population(2), "quiet.txt"
        )

        def manifest(key: str) -> bytes:
            return json.dumps(
                {
                    "galadril_partition": {
                        "request_id": str(uuid4()),
                        "pipeline": PIPELINE_ID,
                        "revision": opened["revision"],
                        "step": "infer",
                        "inputs": [{"kind": "raw", "key": key}],
                    }
                }
            ).encode()

        await upload_fixture_text(
            scenario, manifest(control), "e2e-record-02.txt"
        )
        await complete(2, 1)
        _, closed = await read(2)
        assert _status(closed, "resolved") == keys
        active = await upload_fixture_text(
            scenario, _population(100), "active.txt"
        )
        await upload_fixture_text(
            scenario, manifest(active), "e2e-record-03.txt"
        )
        await complete(3, 2)
        _, _, again = await read(3)
        assert _status(again, "reopened") == keys

        async def measured() -> bool:
            result = await scenario.gateway.execute(
                scenario.uploader_token,
                'query($id:String!){partitionReports(pipelineId:$id,stepId:"measure")}',
                {"id": PIPELINE_ID},
            )
            reports = require_sequence(
                result.get("partitionReports"), "measured"
            )
            assert len(reports) == 2
            for report in reports:
                assert isinstance(report, str)
                assert require_json_object(report, "estimate")["aggregate"] == {
                    "location": 53.5
                }
            return True

        await eventually(
            measured, timeout_seconds=120, description="two positive follow-ups"
        )
        live, inputs = await _explore(scenario, opened, keys)
        # Reuse signed observations through a new admitted calculation. Two
        # rows are insufficient for this detector, so no track changes state.
        projection = {
            "galadril_partition": {
                "request_id": str(uuid4()),
                "pipeline": PIPELINE_ID,
                "revision": opened["revision"],
                "step": "infer",
                "inputs": [
                    {
                        "kind": "pipeline",
                        "pipeline": PIPELINE_ID,
                        "step": "infer",
                        "run": opened["run_id"],
                        "fields": [
                            "region=@finding.key",
                            "tick=@observed_ms",
                            "reading=@finding.value",
                        ],
                    }
                ],
            }
        }
        await upload_fixture_text(
            scenario, json.dumps(projection).encode(), "e2e-record-04.txt"
        )
        await complete(4, 2)
        *_, projected = await read(4)
        assert (
            require_mapping(projected["discovery"], "projected")["findings"]
            == []
        )
        (root,) = require_sequence(projected["nodes"], "nodes")
        assert require_mapping(root, "root")["size"] == 2

        # One selected row instead of the full two-row signed report.
        await upload_fixture_text(
            scenario,
            json.dumps(
                {
                    "galadril_partition": {
                        "request_id": str(uuid4()),
                        "pipeline": PIPELINE_ID,
                        "revision": opened["revision"],
                        "step": "infer",
                        "inputs": inputs,
                    }
                }
            ).encode(),
            "e2e-record-05.txt",
        )
        await complete(5, 2)
        *_, scoped = await read(5)
        (selected_root,) = require_sequence(scoped["nodes"], "selected nodes")
        assert require_mapping(selected_root, "selected root")["size"] == 1

        await scenario.spicedb.delete(
            RelationshipSpec("raw", first, "parent", "tenant", TENANT_ID)
        )
        assert not await scenario.spicedb.allowed(
            resource_type="raw",
            resource_id=first,
            permission="view",
            user_id=UPLOADER_ID,
        )
        # Reconstruct only from authorized evidence after revocation.
        prior, newest = await read(2)
        assert (
            prior["run_id"] == closed["run_id"]
            and newest["run_id"] == again["run_id"]
        )
        assert _status(newest, "opened") == keys
        await _denied_after_revoke(scenario, live)
        print(
            "Discovery: 5 observations, 2 follow-ups, revocation removed direct and derived observations.",
            flush=True,
        )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
