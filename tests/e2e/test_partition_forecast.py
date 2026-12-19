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
from clients import PIPELINE_ID, GraphQLOperationError, PipelineExecutionError
from galadril_inference.models.temporal.partition import PartitionTimesFM
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_nonempty_string_field,
)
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


def _forecast_dashboard(run: str, revision: str) -> str:
    channels = {
        "predicted": ("forecast", "forecast"),
        "p10": ("forecast.q0.1", "lower"),
        "p90": ("forecast.q0.9", "upper"),
    }
    return json.dumps(
        {
            "version": 1,
            "title": "Annual sunspot forecast",
            "sources": [
                {
                    "id": "outlook",
                    "label": "Signed TimesFM result",
                    "grain": "year",
                    "input": {
                        "kind": "pipeline",
                        "pipeline": PIPELINE_ID,
                        "step": "infer",
                        "run": run,
                        "revision": revision,
                        "fields": [
                            "year=@tick",
                            *[
                                f"{alias}={selector}"
                                for alias, (selector, _) in channels.items()
                            ],
                        ],
                    },
                }
            ],
            "fields": [
                {
                    "id": "year",
                    "source": "outlook",
                    "kind": "integer",
                    "label": "Year",
                },
                *[
                    {
                        "id": name,
                        "source": "outlook",
                        "kind": "decimal",
                        "label": name,
                        "unit": "sunspots",
                    }
                    for name in channels
                ],
            ],
            "measures": [
                {
                    "id": role,
                    "label": role,
                    "role": role,
                    "field": name,
                    "source": "outlook",
                    "op": "mean",
                    "unit": "sunspots",
                    "nonAdditive": ["year"],
                }
                for name, (_, role) in channels.items()
            ],
            "widgets": [
                {
                    "id": "interval",
                    "title": "Forecast with 10th and 90th percentiles",
                    "kind": "chart",
                    "rows": ["year"],
                    "columns": [],
                    "measures": ["forecast", "lower", "upper"],
                }
            ],
        }
    )


async def _verify_analytical_interval(
    scenario: GatewayScenario,
    report: dict[str, object],
    forecast: dict[str, object],
) -> None:
    """Compare every analytical horizon to the released point and quantiles."""
    run = require_nonempty_string_field(report, "run_id")
    revision = require_nonempty_string_field(report, "revision")
    query = """query Forecast($definition:String!) {
        analyticalSnapshot(definition:$definition)
    }"""
    args = {"definition": _forecast_dashboard(run, revision)}
    response = await scenario.gateway.execute(
        scenario.uploader_token, query, args
    )
    snapshot = require_json_object(
        require_nonempty_string_field(response, "analyticalSnapshot"),
        "forecast",
    )
    sources = require_mapping(snapshot["sources"], "projections")
    outlook = require_mapping(sources["outlook"], "outlook")
    assert outlook["ids"] == [run] * 8
    assert outlook["revision"] == revision
    assert outlook["types"] == {
        "year": "I64",
        "predicted": "F64",
        "p10": "F64",
        "p90": "F64",
    }
    curves = [
        require_mapping(curve, "quantile")
        for curve in require_sequence(forecast["quantiles"], "curves")
    ]

    def quantile(probability: float) -> list[object]:
        (curve,) = [
            item for item in curves if item["probability"] == probability
        ]
        return list(require_sequence(curve["values"], "quantile values"))

    for year, entry, point, lower, upper in zip(
        range(2001, 2009),
        require_sequence(outlook["rows"], "forecast rows"),
        require_sequence(forecast["point"], "point"),
        quantile(0.1),
        quantile(0.9),
        strict=True,
    ):
        row = require_mapping(entry, "forecast row")
        assert set(row) == {"year", "predicted", "p10", "p90"}
        assert row["year"] == str(year)
        assert float(require_nonempty_string_field(row, "predicted")) == point
        assert float(require_nonempty_string_field(row, "p10")) == lower
        assert float(require_nonempty_string_field(row, "p90")) == upper

    for token, publication in (
        (scenario.outsider_token, revision),
        (scenario.uploader_token, "0" * len(revision)),
    ):
        with pytest.raises(GraphQLOperationError) as denial:
            await scenario.gateway.execute(
                token,
                query,
                {"definition": _forecast_dashboard(run, publication)},
            )
        denial.value.require_forbidden(("analyticalSnapshot",))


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
        await _verify_analytical_interval(scenario, result, forecast)
        assert await reports(scenario.outsider_token) == []


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
