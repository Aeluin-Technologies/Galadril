"""An attachment produces no independent work, a CSV produces every row."""

from __future__ import annotations

import sys

import pytest
from assertions import eventually, require_sequence
from clients import (
    PIPELINE_ID,
    TENANT_ID,
    PipelineExecutionError,
    assert_no_streaming_commands,
    delivery_rejected,
    delivery_settled,
    notification_boundary,
)
from empirical_causal import materialize_trial, promote_trial
from empirical_data import load_trial_rows
from galadril_pipeline.telemetry_contract import ErrorCode
from gateway_scenario import GatewayScenario, gateway_scenario
from pipeline_definition import attachment_source, pipeline_fixture
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import start_streaming_pipeline

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Run the same adapters as the full pipeline lifecycle."""
    return "asyncio"


async def _without_publication(scenario: GatewayScenario, key: str) -> None:
    end = await eventually(
        lambda: notification_boundary(key, None),
        timeout_seconds=90.0,
        description="Notification arrived without a publication",
        abort_on=(AssertionError,),
    )

    async def committed() -> bool:
        state = await scenario.environment.intake_group_state()
        return state.get("committed_offset", -1) >= end

    await eventually(
        committed,
        timeout_seconds=90.0,
        description="Non-publishing offset committed",
    )
    assert await notification_boundary(key, None) == end
    assert await delivery_settled(TENANT_ID, key) is None
    await assert_no_streaming_commands()


async def _reject_csv(scenario: GatewayScenario) -> None:
    """A valid table missing the required Avro content field must settle."""
    environment = scenario.environment
    before = await environment.intake_checkpoint()
    key = await promote_trial(
        scenario.gateway,
        scenario.uploader_token,
        b"other,encoding\nmissing,utf-8\n",
        "trial-205.csv",
    )
    await _without_publication(scenario, key)
    assert await delivery_rejected(TENANT_ID, key)
    for outcome in (("prepare", "rejected"), ("reject", "success")):
        await environment.require_intake_metrics(outcome, checkpoint=before)


async def test_attachment_and_csv_have_distinct_delivery_contracts() -> None:
    """Check quiescence and the durable Vision projection in a single group."""
    async with gateway_scenario() as scenario:
        graph = pipeline_fixture(TENANT_ID, PIPELINE_ID)
        _, csv = require_sequence(graph["sources"], "fixture inputs")
        graph["sources"] = [attachment_source(TENANT_ID, "E2EEntity"), csv]
        await start_streaming_pipeline(scenario, definition=graph)
        attachment = await upload_fixture_text(
            scenario, b"independent evidence", "sample-north.txt"
        )
        await _without_publication(scenario, attachment)
        await _reject_csv(scenario)
        rows = load_trial_rows()[:24]
        try:
            observed, _ = await materialize_trial(
                scenario.gateway,
                scenario.spicedb,
                scenario.uploader_token,
                rows,
            )
        except PipelineExecutionError as terminal:
            failure = terminal.diagnostic
            if failure is not None and failure.code is ErrorCode.ACCESS_DENIED:
                try:
                    await eventually(
                        lambda: scenario.environment.trial_denial(failure),
                        timeout_seconds=12.0,
                        description="Gateway effect decision",
                    )
                except AssertionError:
                    terminal.add_note("No Gateway decision before deadline")
            raise
        assert len(observed) == 24


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
