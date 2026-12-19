"""Complete lifecycle benchmark against one isolated real-service stack."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from time import monotonic

import pytest
from chatbot import exercise_chatbot
from environment import (
    PIPELINE_LIFECYCLE_TIMEOUT_SECONDS,
)
from gateway_scenario import gateway_scenario
from pengolo import exercise_pengolo
from pipeline_authoring import exercise_pipeline_authoring
from pipeline_authorization import (
    exercise_gateway_authorization,
    exercise_revoked_administrator,
)
from pipeline_causal import exercise_causal_branch
from pipeline_empirical import run_empirical_scenarios
from pipeline_ingestion import (
    assert_ingestion_access,
    assert_ingestion_lineage,
    ingest_record,
)
from pipeline_publication import retire_pipeline, start_streaming_pipeline
from pipeline_search import exercise_query_api
from scenario import ADMIN

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Runs the lifecycle on the production asyncio backend only."""
    return "asyncio"


async def _run_complete_lifecycle() -> None:
    started = monotonic()
    async with gateway_scenario(
        tenant_aliases=("isolated_e2e_tenant", "other_tenant"),
        models=True,
        scribe_plugins=("law", "recours_contentieux_administratif"),
    ) as scenario:
        await exercise_gateway_authorization(scenario)
        publication_started = monotonic()
        head = await start_streaming_pipeline(
            scenario, review=exercise_pipeline_authoring
        )
        publication_ready_seconds = monotonic() - publication_started
        state, object_key, source_raw_id = await ingest_record(
            scenario, check_upload_boundaries=True
        )
        await exercise_query_api(
            scenario.gateway, scenario.uploader_token, state.entity_id
        )
        await exercise_causal_branch(
            scenario.gateway,
            scenario.spicedb,
            scenario.uploader_token,
            scenario.environment.worker_request,
            outsider_token=scenario.outsider_token,
        )
        retail, trial = await run_empirical_scenarios(scenario, full=True)
        await exercise_revoked_administrator(scenario, ADMIN)
        await assert_ingestion_access(
            scenario, state, object_key, source_raw_id
        )
        await assert_ingestion_lineage(state)
        await exercise_chatbot(scenario.gateway, scenario.spicedb, state)
        await exercise_pengolo(scenario.gateway, state, administrator=ADMIN)
        await retire_pipeline(scenario, head)

    report = json.dumps(
        {
            "schema_version": 1,
            "lifecycle_seconds": monotonic() - started,
            "publication_ready_seconds": publication_ready_seconds,
            "retail": retail.report(),
            "trial": trial.report(),
        },
        sort_keys=True,
    )
    print(f"Vision lifecycle benchmark: {report}", flush=True)
    if output := os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR"):
        (Path(output) / "vision-lifecycle-benchmark.json").write_text(
            report + "\n", encoding="utf-8"
        )


async def test_complete_pipeline_lifecycle() -> None:
    """Exercises all cohorts with an internal deadline that leaves teardown time."""
    try:
        await asyncio.wait_for(
            _run_complete_lifecycle(),
            timeout=PIPELINE_LIFECYCLE_TIMEOUT_SECONDS,
        )
    except TimeoutError as error:
        raise AssertionError(
            "The complete lifecycle exceeded its "
            f"{PIPELINE_LIFECYCLE_TIMEOUT_SECONDS:.0f}-second internal deadline"
        ) from error


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
