"""Known structural equations through Gateway, Vision, Amarth and Analytics."""

from __future__ import annotations

import sys
from random import Random

import pytest
from authentication import browser_cookie_snapshot
from browser import run_browser_suite
from clients import PIPELINE_ID, TENANT_ID, UPLOADER_ID
from gateway_scenario import gateway_scenario
from pipeline_causal import run_causal_cohort
from pipeline_definition import pipeline_fixture
from pipeline_publication import start_streaming_pipeline
from study_evidence import project_study


@pytest.fixture
def anyio_backend() -> str:
    """Run on the production event loop."""
    return "asyncio"


def _evidence(index: int) -> dict[str, float]:
    """Give each uploaded row independent seeded structural disturbances."""
    rng = Random(20261217 + index)
    z = rng.gauss(0, 1)
    x = 0.7 * z + rng.gauss(0, 1)
    m = -0.5 * x + rng.gauss(0, 0.02)
    y = 1.5 * x + 2.5 * m + 1.25 * z + rng.gauss(0, 0.0005)
    return {"z": z, "x": x, "m": m, "y": y}


def _plan() -> dict[str, object]:
    mechanisms = [
        {"source": "x", "target": "m"},
        {"source": "m", "target": "y"},
        {"source": "x", "target": "y"},
    ]
    return {
        "version": 1,
        "variables": [
            {"name": name, "feature": f"E2E_OBSERVATION.{name}"}
            for name in ("z", "x", "m", "y")
        ],
        "treatment": "x",
        "outcome": "y",
        "graphs": [
            {
                "name": label,
                "edges": [
                    *mechanisms,
                    {"source": common, "target": "x"},
                    {"source": common, "target": "y"},
                ],
                "latent": list(latent),
                "assumptions": [
                    "linear_additive",
                    "independent_errors",
                    *([] if label == "hidden" else ["causal_sufficiency"]),
                ],
            }
            for label, common, latent in (
                ("adjusted", "z", ()),
                ("hidden", "u", ("u",)),
                # The declared sufficiency assumption cannot override a
                # shared unobserved parent in the actual graph.
                ("shared", "u", ("u",)),
            )
        ],
        "control": 0,
        "intervention": 1,
        "scales": [1],
        "discovery_lag": 0,
        "resamples": 64,
        "seed": 0,
    }


@pytest.mark.anyio
async def test_live_causal_investigation() -> None:
    """Recover the adjusted contrast and abstain under hidden confounding."""
    async with gateway_scenario() as scenario:
        await start_streaming_pipeline(
            scenario,
            definition=pipeline_fixture(
                TENANT_ID, PIPELINE_ID, investigation=_plan()
            ),
        )
        entity, signed = await run_causal_cohort(
            scenario.gateway,
            scenario.spicedb,
            scenario.uploader_token,
            scenario.environment.worker_request,
            evidence=_evidence,
        )
        rows = await project_study(scenario, entity, signed)
        for kind, expected in (
            ("direct", 1.5),
            ("indirect", -1.25),
            ("total", 0.25),
        ):
            (effect,) = (
                row
                for row in rows
                if row["graph"] == "adjusted" and row["kind"] == kind
            )
            assert effect["status"] == "estimated"
            assert float(str(effect["value"])) == pytest.approx(
                expected, abs=0.05
            )
            assert effect["samples"] == "30"
            if kind == "total":
                assert float(str(effect["lower"])) < float(str(effect["upper"]))
        hidden = [row for row in rows if row["graph"] == "hidden"]
        assert any(row["status"] == "abstained" for row in hidden)
        assert all(row["status"] != "estimated" for row in hidden)
        await run_browser_suite(
            "causal-live.spec.ts",
            {
                "cookies": browser_cookie_snapshot(UPLOADER_ID, TENANT_ID),
                "entity": entity,
                "run": signed["cache_key"],
            },
        )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
