"""Chatbot and Pengolo over one fresh, live causal cohort."""

from __future__ import annotations

import os
import sys

import pytest
from chatbot import exercise_chatbot
from clients import PIPELINE_ID, TENANT_ID
from gateway_scenario import (
    gateway_scenario,
    provision_fixture_administrator,
    revoke_fixture_admin,
)
from pengolo import PENGOLO_DENIAL_TENANTS, exercise_pengolo
from pipeline_causal import exercise_causal_branch
from pipeline_definition import pipeline_fixture
from pipeline_ingestion import ingest_record
from pipeline_publication import start_streaming_pipeline
from scenario import ADMIN

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    """Runs the lifecycle on the production asyncio backend only."""
    return "asyncio"


async def test_pipeline_assistant() -> None:
    """Checks durable replay, scoped tool evidence, revocation and Chromium flows."""
    clock = os.environ.get("GALADRIL_E2E_ASSISTANT_CLOCK", "notification")
    if clock not in ("source", "notification"):
        raise ValueError("Unknown observation clock")
    measured = clock == "source"
    async with gateway_scenario(
        tenant_aliases=PENGOLO_DENIAL_TENANTS,
        models=True,
        scribe_plugins=("law", "contentieux_administratif"),
    ) as scenario:
        await start_streaming_pipeline(
            scenario,
            definition=pipeline_fixture(TENANT_ID, PIPELINE_ID, measured=True)
            if measured
            else None,
        )
        state, _, _ = await ingest_record(scenario, measured=measured)
        await exercise_causal_branch(
            scenario.gateway,
            scenario.spicedb,
            scenario.uploader_token,
            scenario.environment.worker_request,
            outsider_token=scenario.outsider_token,
            measured=measured,
        )
        await provision_fixture_administrator(scenario, ADMIN)
        await revoke_fixture_admin(scenario)
        await exercise_chatbot(
            scenario.gateway, scenario.spicedb, state, measured=measured
        )
        if measured:
            print("E2E measured chatbot completed", flush=True)
        await exercise_pengolo(
            scenario.gateway, state, administrator=ADMIN, measured=measured
        )
        if measured:
            print("E2E measured Pengolo completed", flush=True)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
