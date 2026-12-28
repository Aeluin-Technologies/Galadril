"""Cross-fit a known interaction through the native causal pipeline."""

from __future__ import annotations

import sys
from random import Random

import pytest
from clients import PIPELINE_ID, TENANT_ID
from gateway_scenario import gateway_scenario
from pipeline_causal import run_causal_cohort
from pipeline_definition import pipeline_fixture
from pipeline_publication import start_streaming_pipeline
from study_evidence import project_study


@pytest.fixture
def anyio_backend() -> str:
    """Use the production event loop."""
    return "asyncio"


def _sample(index: int) -> dict[str, float]:
    rng = Random(1700 + index)
    z = 1.0 if index % 2 else -1.0
    x = rng.gauss(0, 1)
    return {"x": x, "z": z, "y": (2 + 3 * z) * x + z + rng.gauss(0, 0.05)}


def _acquisition(index: int) -> dict[str, float]:
    """Collect five independent units in one observation under one source authority."""
    return {
        f"{name}_u{unit}": value
        for unit in range(5)
        for name, value in _sample(index * 5 + unit).items()
    }


@pytest.mark.anyio
async def test_live_conditional_contrast() -> None:
    """Recover a changing treatment slope without pooling it into a main effect."""
    design: dict[str, object] = {
        "version": 1,
        "control": 0,
        "intervention": 1,
        "treatment": "x",
        "outcome": "y",
        "modifier": "z",
        "independent_units": [f"u{i}" for i in range(5)],
        "variables": [
            {"name": n, "feature": f"E2E_OBSERVATION.{n}"} for n in "xzy"
        ],
        "graphs": [
            {
                "name": "interaction",
                "edges": [{"source": n, "target": "y"} for n in "xz"],
                "assumptions": [
                    "causal_sufficiency",
                    "independent_errors",
                    "independent_sampling_units",
                    "pre_treatment_modifier",
                    "linear_effect_modification",
                    "overlap",
                ],
            }
        ],
    }
    async with gateway_scenario() as scenario:
        await start_streaming_pipeline(
            scenario,
            definition=pipeline_fixture(
                TENANT_ID, PIPELINE_ID, investigation=design
            ),
        )
        entity, signed = await run_causal_cohort(
            scenario.gateway,
            scenario.spicedb,
            scenario.uploader_token,
            scenario.environment.worker_request,
            evidence=_acquisition,
            subjects=32,
        )
        assert signed["observation_count"] == 32
        rows = await project_study(scenario, entity, signed)
        for kind, expected in (("total", 2), ("heterogeneity", 3)):
            (record,) = (row for row in rows if row["kind"] == kind)
            assert record["samples"] == "160"
            assert record["status"] == "estimated"
            assert float(str(record["value"])) == pytest.approx(
                expected, abs=0.55
            )
        assert not any(
            row["kind"] in {"direct", "indirect", "counterfactual"}
            for row in rows
        )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
