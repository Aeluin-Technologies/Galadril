"""Publish an inference step bound to the same GOL input and result types."""

from collections.abc import Sequence

import psycopg
from assertions import require_mapping, require_sequence
from clients import (
    ONTOLOGY_ID,
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    require_pipeline_execution_not_failed,
)
from gol_authoring import gol_access
from pipeline_definition import attachment_source, pipeline_fixture


def definition(model: str, plan: dict[str, object]) -> dict[str, object]:
    """Bind the chosen estimator to an event-only sink."""
    graph = pipeline_fixture(TENANT_ID, PIPELINE_ID)
    source = attachment_source(TENANT_ID, "E2EObservation")
    first, _, third, *_ = require_sequence(graph["pipeline"], "steps")
    infer = require_mapping(first, "infer")
    infer.pop("artifact_path")
    infer.update(
        model=model,
        ontology_required=True,
        params={
            "gol_symbol_key": f"{ONTOLOGY_ID}::Sample",
            "gol_transfer_symbol_key": f"{ONTOLOGY_ID}::E2EObservation",
            "partition": plan,
        },
    )
    sink = require_mapping(third, "sink")
    sink["input_from"] = ["infer"]
    sink["params"] = {
        key: f"{ONTOLOGY_ID}::E2EObservation"
        for key in (
            "gol_transfer_symbol_key",
            "gol_symbol_key",
            "gol_event_symbol_key",
        )
    }
    return {**graph, "sources": [source], "pipeline": [infer, sink]}


def source() -> str:
    """Publish a signed observation with independent symbol and field grants."""
    return f"""ontology {ONTOLOGY_ID} version "1.0.0" {{
        entity Sample {{ field region: String; field tick: i64; field reading: f64; }}
        entity E2EObservation {{ field pipeline_id: String; field step_id: String; field partition_report: String; }}
        {gol_access("Sample")}
        {gol_access("E2EObservation")}
    }}"""


def _check_steps(rows: Sequence[tuple[object, ...]], count: int) -> None:
    states = [(step, status, error) for step, status, error in rows]
    require_pipeline_execution_not_failed(states)
    assert sorted((str(step), str(status)) for step, status, _ in states) == [
        *([("infer", "completed")] * count),
        *([("sink", "completed")] * count),
    ]


async def committed(count: int = 1) -> bool:
    """Distinguish a failed execution from a delayed event grant or release."""
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        rows = await db.execute(
            """SELECT step, status, error FROM pipeline_executions
               WHERE tenant_id = %s AND pipeline LIKE %s""",
            (TENANT_ID, f"%/{PIPELINE_ID}/%"),
        )
        _check_steps(await rows.fetchall(), count)
        result = await db.execute(
            """SELECT COUNT(*), (SELECT COUNT(*) FROM authz_outbox WHERE tenant_id = %s)
               FROM eskg_events WHERE tenant_id = %s
               AND properties#>>'{gol_value,pipeline_id}' = %s
               AND properties#>>'{gol_value,step_id}' = 'infer'
               AND properties ? 'gol_receipt'""",
            (TENANT_ID, TENANT_ID, PIPELINE_ID),
        )
        assert await result.fetchone() == (count, 0)
        return True
