"""Publish a partitioned model, upload observations and read the authorized event."""

import json
import sys
from uuid import uuid4

import pytest
from assertions import (
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
)
from clients import (
    PIPELINE_ID,
    TENANT_ID,
    UPLOADER_ID,
    PipelineExecutionError,
    RelationshipSpec,
)
from gateway_scenario import gateway_scenario
from partition_scenario import committed, definition, source
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import start_streaming_pipeline

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Use Vision's production event loop backend."""
    return "asyncio"


async def test_live_partition_report() -> None:
    """Require the ordinary Gateway, Registry, broker, Vision and signed ESKG path."""
    async with gateway_scenario() as scenario:
        await start_streaming_pipeline(
            scenario,
            definition=definition(
                "galadril_inference.models.statistics.RobustLocation",
                {
                    "version": "1.0.0",
                    "features": ["reading"],
                    "workers": 2,
                    "budget": 16,
                    "axes": [
                        {"field": "region", "kind": "category"},
                        {
                            "field": "tick",
                            "kind": "time",
                            "width": 10,
                            "stride": 5,
                        },
                    ],
                },
            ),
            ontology=source(),
        )
        await upload_fixture_text(
            scenario,
            b'[{"region":"north","tick":"0","reading":1.0},{"region":"north","tick":"6","reading":3.0},{"region":"south","tick":"7","reading":8.0}]',
            "e2e-record.txt",
        )
        await eventually(
            committed,
            timeout_seconds=360,
            abort_on=(PipelineExecutionError,),
            description="partition DAG, signed event and authorization outbox",
        )
        query = 'query($id:String!){partitionReports(pipelineId:$id,stepId:"infer")}'

        async def read(token: str, request_id: str | None = None) -> str | None:
            data = await scenario.gateway.execute(
                token, query, {"id": PIPELINE_ID}
            )
            reports = require_sequence(data.get("partitionReports"), "reports")
            if not reports:
                return None
            for report in reports:
                assert isinstance(report, str)
                if (
                    request_id is None
                    or require_json_object(report, "report").get("request_id")
                    == request_id
                ):
                    return report
            return None

        encoded = await eventually(
            lambda: read(scenario.uploader_token),
            timeout_seconds=360,
            description="signed inference report",
        )
        result = require_json_object(encoded, "partition report")
        assert result["aggregate"] == {"location": 3.0}
        assert len(require_sequence(result["nodes"], "nodes")) == 8
        assert result["pipeline"] == PIPELINE_ID
        assert result["generation"] and result["revision"]
        assert isinstance(result["observed_ms"], int)
        assert "gol_receipt" not in encoded and "storage_path" not in encoded
        assert await read(scenario.outsider_token) is None

        async def invoke(
            count: int,
            inputs: list[dict[str, object]],
            overrides: dict[str, str],
        ) -> str:
            request_id = str(uuid4())
            manifest = {
                "galadril_partition": {
                    "request_id": request_id,
                    "pipeline": PIPELINE_ID,
                    "revision": result["revision"],
                    "step": "infer",
                    "inputs": inputs,
                    "overrides": overrides,
                }
            }
            await upload_fixture_text(
                scenario,
                json.dumps(manifest).encode(),
                f"e2e-record-{count:02d}.txt",
            )
            await eventually(
                lambda: committed(count),
                timeout_seconds=360,
                abort_on=(PipelineExecutionError,),
                description="scope execution and signed event",
            )
            return await eventually(
                lambda: read(scenario.uploader_token, request_id),
                timeout_seconds=120,
                description="authorized run on deployment",
            )

        north = await upload_fixture_text(
            scenario,
            b'[{"region":"north","tick":"0","reading":1.0},{"region":"north","tick":"6","reading":3.0}]',
            "sample-north.txt",
        )
        south = await upload_fixture_text(
            scenario,
            b'{"region":"south","tick":"7","reading":8.0}',
            "sample-south.txt",
        )
        root, *_ = require_sequence(result["nodes"], "nodes")
        root_key = require_mapping(root, "root")["key"]
        assert isinstance(root_key, str)
        scoped = await invoke(
            2,
            [{"kind": "raw", "key": north}, {"kind": "raw", "key": south}],
            {root_key: "keep"},
        )
        assert north not in scoped and south not in scoped
        kept = require_json_object(scoped, "scoped result")
        assert kept["data_digest"] == result["data_digest"]
        assert len(require_sequence(kept["nodes"], "nodes")) == 1
        assert kept["run_id"] != result["run_id"]
        refined = require_json_object(
            await invoke(
                3,
                [
                    {
                        "kind": "replay",
                        "run_id": kept["run_id"],
                        "data_digest": kept["data_digest"],
                    }
                ],
                {root_key: "split"},
            ),
            "exploratory result",
        )
        assert refined["revision"] == result["revision"]
        assert refined["parent_run"] == kept["run_id"]
        assert refined["nodes"] == result["nodes"]
        assert refined["aggregate"] == result["aggregate"]
        composed = require_json_object(
            await invoke(
                4,
                [
                    {
                        "kind": "pipeline",
                        "pipeline": PIPELINE_ID,
                        "step": "infer",
                        "run": refined["run_id"],
                        "fields": [
                            "region=@step",
                            "tick=@observed_ms",
                            "reading=location",
                        ],
                    }
                ],
                {},
            ),
            "composed",
        )
        assert composed["aggregate"] == result["aggregate"]
        assert composed["data_digest"] != result["data_digest"]
        assert len(require_sequence(composed["nodes"], "nodes")) == 4
        joined = require_json_object(
            await invoke(
                5,
                [
                    {
                        "kind": "replay",
                        "run_id": prior["run_id"],
                        "data_digest": prior["data_digest"],
                    }
                    for prior in (kept, refined)
                ],
                {},
            ),
            "merged cuts",
        )
        assert joined["nodes"] == result["nodes"]
        assert joined["base_run"] == kept["run_id"]
        assert joined["branch_runs"] == [refined["run_id"]]
        exact = await scenario.gateway.execute(
            scenario.uploader_token,
            'query($id:String!,$run:String!){partitionReports(pipelineId:$id,stepId:"infer",runId:$run)}',
            {"id": PIPELINE_ID, "run": kept["run_id"]},
        )
        assert exact.get("partitionReports") == [scoped]
        assert await read(scenario.outsider_token) is None

        edge = RelationshipSpec("raw", north, "parent", "tenant", TENANT_ID)
        await scenario.spicedb.delete(edge)
        assert not await scenario.spicedb.allowed(
            resource_type="raw",
            resource_id=north,
            permission="view",
            user_id=UPLOADER_ID,
        )

        async def independent_only() -> bool:
            data = await scenario.gateway.execute(
                scenario.uploader_token, query, {"id": PIPELINE_ID}
            )
            return data.get("partitionReports") == [encoded]

        await eventually(
            independent_only,
            timeout_seconds=120,
            description="transitive revocation with independent result retained",
        )
        revoked = await scenario.gateway.execute(
            scenario.uploader_token,
            'query($id:String!,$run:String!){partitionReports(pipelineId:$id,stepId:"infer",runId:$run)}',
            {"id": PIPELINE_ID, "run": joined["run_id"]},
        )
        assert revoked.get("partitionReports") == []


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
