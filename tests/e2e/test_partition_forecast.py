"""Publish real CPU weights and verify the signed rolling forecast through Gateway."""

import asyncio
import json
import sys
from hashlib import sha256
from pathlib import Path
from statistics import fmean

import aioboto3
import httpx
import pytest
from assertions import (
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
)
from clients import PIPELINE_ID, PipelineExecutionError
from galadril_inference.models.temporal.partition import PartitionTimesFM
from gateway_scenario import gateway_scenario
from partition_scenario import committed, definition, source
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import start_streaming_pipeline

_SERIES = "https://raw.githubusercontent.com/statsmodels/statsmodels/v0.14.4/statsmodels/datasets/sunspots/sunspots.csv"
_DIGEST = "f67889b1d9002cd5227f0e0ef54e35b419cdd85a31279adef6f73fb41e5c0a9b"


@pytest.fixture
def anyio_backend() -> str:
    """Use the production asynchronous backend."""
    return "asyncio"


async def _install(model: PartitionTimesFM, path: Path) -> None:
    await asyncio.to_thread(model.download, str(path))
    meta = model.meta()
    async with aioboto3.Session().client(
        "s3",
        endpoint_url="http://127.0.0.1:19000",
        aws_access_key_id="minioadmin",
        aws_secret_access_key="minioadmin",
        region_name="us-east-1",
    ) as client:
        await client.upload_file(
            str(path / "model.onnx"),
            "models",
            f"{meta.name}/{meta.version}/model.onnx",
        )


@pytest.mark.anyio
async def test_published_hindcast(tmp_path: Path) -> None:
    """Require the cold worker to load its verified graph and release a measured series."""
    async with httpx.AsyncClient(timeout=30.0) as client:
        raw = (await client.get(_SERIES)).raise_for_status().content
    assert sha256(raw).hexdigest() == _DIGEST
    observations = [
        (int(year), float(count))
        for year, count in (
            line.split(",") for line in raw.decode().splitlines()[1:]
        )
    ]
    assert len(observations) == 309
    model = PartitionTimesFM()
    plan: dict[str, object] = {
        "version": model.meta().version,
        "features": ["reading"],
        "forecast": {"tick": "tick", "horizon": 8, "step": 1},
        "axes": [{"kind": "category", "field": "region"}],
        "budget": 8,
    }
    async with gateway_scenario() as scenario:
        await _install(model, tmp_path)
        await start_streaming_pipeline(
            scenario,
            definition=definition(model.meta().name, plan),
            ontology=source(),
        )
        history = [
            {
                "region": "early" if year < 1900 else "recent",
                "tick": str(year),
                "reading": count,
            }
            for year, count in observations[:-8]
        ]
        await upload_fixture_text(
            scenario, json.dumps(history).encode(), "e2e-record.txt"
        )
        await eventually(
            committed,
            timeout_seconds=600,
            abort_on=(PipelineExecutionError,),
            description="TimesFM inference and signed ESKG event",
        )

        async def reports(token: str) -> list[object]:
            data = await scenario.gateway.execute(
                token,
                'query($id:String!){partitionReports(pipelineId:$id,stepId:"infer")}',
                {"id": PIPELINE_ID},
            )
            return list(
                require_sequence(data.get("partitionReports"), "reports")
            )

        async def released() -> str | None:
            rows = await reports(scenario.uploader_token)
            if not rows:
                return None
            (row,) = rows
            assert isinstance(row, str)
            return row

        encoded = await eventually(
            released,
            timeout_seconds=180,
            description="authorized TimesFM report",
        )
        result = require_json_object(encoded, "report")
        assert result["model"] == model.meta().name
        assert len(require_sequence(result["nodes"], "nodes")) == 3
        aggregate = require_mapping(result["aggregate"], "aggregate")
        assert aggregate["weights_sha256"] == model.meta().tags["sha256"]
        forecast = require_mapping(aggregate["forecast"], "forecast")
        assert forecast["origin"] == 2000 and forecast["step"] == 1
        curves = require_sequence(forecast["quantiles"], "quantiles")
        assert len(curves) == 9
        point = require_sequence(forecast["point"], "point")
        assert len(point) == 8
        errors: list[float] = []
        for (_, actual), predicted in zip(
            observations[-8:], point, strict=True
        ):
            assert isinstance(predicted, float)
            errors.append(abs(actual - predicted))
        persistence = fmean(
            abs(actual - observations[-9][1]) for _, actual in observations[-8:]
        )
        print(
            "Signed forecast MAE",
            fmean(errors),
            "persistence MAE",
            persistence,
            flush=True,
        )
        assert fmean(errors) < persistence
        assert await reports(scenario.outsider_token) == []


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
