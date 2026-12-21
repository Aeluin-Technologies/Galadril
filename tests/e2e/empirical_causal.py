"""Randomized-trial estimate from Gateway-ingested, Vision-persisted evidence."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Hashable
from time import monotonic

import networkx as nx
import pandas as pd
import pytest
from amarth.estimation.dowhy import DowhyEstimator
from assertions import eventually, require_mapping
from authentication import login_user
from clients import (
    TENANT_ID,
    GatewayClient,
    PipelineExecutionError,
    SpiceDBProbe,
    canonical_spicedb_object_id,
    delivery_settled,
    read_trial_states,
    stage_upload,
)
from empirical_data import TrialRow, load_trial_rows, trial_estimate
from environment import EMPIRICAL_STATE_TIMEOUT_SECONDS
from pipeline_timing import CohortTiming
from scenario import ADMIN, encode_trial_rows


async def exercise_empirical_causal(
    gateway: GatewayClient, spicedb: SpiceDBProbe, *, full: bool
) -> CohortTiming:
    """Runs Amarth over the persisted evidence and records both milestones."""
    print("E2E stage: uploading randomized-trial observations", flush=True)
    started = monotonic()
    token = await login_user(ADMIN)
    rows = load_trial_rows()
    if not full:
        rows = (
            tuple(row for row in rows if row.condition == 1)[:12]
            + tuple(row for row in rows if row.condition == 6)[:12]
        )
    observed, durable = await materialize_trial(gateway, spicedb, token, rows)
    frame = pd.DataFrame(
        {
            "treatment": [observed[index][0] for index in sorted(observed)],
            "outcome": [observed[index][1] for index in sorted(observed)],
        }
    )
    graph: nx.DiGraph[Hashable] = nx.DiGraph([("treatment", "outcome")])
    print("E2E stage: estimating randomized effect with Amarth", flush=True)
    estimate = await asyncio.to_thread(
        DowhyEstimator(refutation_simulations=0).estimate_effect,
        frame,
        graph,
        "treatment",
        "outcome",
    )
    assert estimate is not None
    assert math.isfinite(estimate.ate)
    independent = trial_estimate(rows)
    assert estimate.ate == pytest.approx(independent.difference, abs=0.01)
    if full:
        assert independent.lower < 0 < independent.upper
    verified = monotonic()
    print(
        f"E2E trial: {len(rows)} observations and causal estimate in {verified - started:.1f}s",
        flush=True,
    )
    return CohortTiming(len(observed), started, durable, verified)


def _trial_measurement(value: object) -> float:
    """Require a finite number or its decimal storage representation."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise AssertionError("Invalid trial measurement type")
    number = float(value)
    if not math.isfinite(number):
        raise AssertionError("Non-finite trial measurement")
    return number


async def promote_trial(
    gateway: GatewayClient, token: str, content: bytes, target: str
) -> str:
    """Promote a syntactically valid table before Intake checks its schema."""
    staging_key = await stage_upload(
        gateway,
        token,
        content,
        target,
        group="trial",
        mime="text/csv",
    )
    promoted = await gateway.execute(
        token,
        """
        mutation PromoteTrial($key: String!, $target: String!) {
          completeUpload(stagingKey: $key, targetName: $target, groupId: "trial")
        }
        """,
        {"key": staging_key, "target": target},
    )
    nonce = staging_key.rsplit("/", 1)[-1]
    raw_key = f"{TENANT_ID}/raw/trial/{nonce}/{target}"
    assert promoted.get("completeUpload") == raw_key
    return raw_key


async def materialize_trial(
    gateway: GatewayClient,
    spicedb: SpiceDBProbe,
    token: str,
    rows: tuple[TrialRow, ...],
) -> tuple[dict[int, tuple[float, float]], float]:
    """Check every CSV observation and its durable authorization lineage."""
    raw_key = await promote_trial(
        gateway, token, encode_trial_rows(rows), f"trial-{len(rows)}.csv"
    )
    persisted = await eventually(
        lambda: read_trial_states(len(rows)),
        timeout_seconds=EMPIRICAL_STATE_TIMEOUT_SECONDS,
        description=f"{len(rows)} randomized-trial Vision states and drained authz outbox",
        abort_on=(PipelineExecutionError,),
    )
    durable = monotonic()
    await eventually(
        lambda: delivery_settled(TENANT_ID, raw_key),
        timeout_seconds=90.0,
        description="Published CSV batch in the Gateway journal",
    )
    expected = {row.record_id: row for row in rows}
    observed: dict[int, tuple[float, float]] = {}
    event_ids: set[str] = set()
    for _, event_id, source, state in persisted:
        assert source.startswith("trial:")
        record_id = int(source.removeprefix("trial:"))
        assert record_id not in observed
        row = expected[record_id]
        evidence = require_mapping(
            state.get("scalar_evidence"), "trial metrics"
        )
        treatment = _trial_measurement(evidence["treatment"])
        outcome = _trial_measurement(evidence["outcome"])
        assert treatment == (1.0 if row.condition == 1 else 0.0)
        assert outcome == row.units_selected
        observed[record_id] = (treatment, outcome)
        event_ids.add(event_id)
    assert observed.keys() == expected.keys()
    assert len(event_ids) == len(rows)
    source_map = await spicedb.event_sources()
    assert all(
        source_map.get(canonical_spicedb_object_id(f"{TENANT_ID}/{event_id}"))
        == canonical_spicedb_object_id(raw_key)
        for event_id in event_ids
    )
    return observed, durable
