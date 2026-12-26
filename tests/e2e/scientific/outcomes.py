"""Read real acquisition, Vision, graph and authorized analytics evidence."""

import base64
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from uuid import uuid4

import psycopg
from assertions import (
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
)
from clients import (
    POSTGRES_DSN,
    CausalScope,
    CausalSkipped,
    GatewayClient,
    GraphQLOperationError,
    PipelineExecutionError,
    WorkerRequest,
    bounded_failure,
    fetch_probe_rows,
    publish_causal_command,
    read_causal_state,
)
from galadril_pipeline.events import Failure
from galadril_pipeline.telemetry_contract import ErrorCode, VisionPhase
from pydantic import ValidationError
from science.transport import Chunk

from scientific.provision import Lane
from scientific.readings import Reading, reconcile

_QUERY = """
query ScienceSnapshot($definition:String!, $known:String) {
    analyticalSnapshot(definition:$definition, known:$known)
}
"""


@dataclass(frozen=True, slots=True)
class Outcome:
    """Observed operational facts. The receipt clock is not dataset time."""

    lane: Lane
    readings: tuple[Reading, ...] = field(repr=False)
    definition: str = field(repr=False)
    cache_key: str = field(repr=False)
    observations: int
    causal_links: int
    within_quarter_hour: bool
    pins: tuple[str, str] = field(repr=False)
    snapshots: tuple[str, str] = field(repr=False)

    @property
    def rows(self) -> int:
        """Return the number of unique rows reconciled against the batch."""
        return len(self.readings)

    @property
    def identities(self) -> int:
        """Count resolved identities without assuming reference labels."""
        return len({row.identity for row in self.readings})


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise AssertionError("Missing scientific evidence field")
    return value


async def _published(
    lane: Lane, chunk: Chunk, source: str, generation: int
) -> str | None:
    checksum = base64.b64encode(bytes.fromhex(chunk.sha256)).decode("ascii")
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            """
            SELECT object_key, ticket->>'state',
                   jsonb_array_length(ticket->'delivery_hash'), ticket->'file'->>'checksum'
            FROM ingestion_uploads
            WHERE tenant_id = %s AND ticket->>'group' = 'science'
              AND ticket->'route'->>'pipeline_id' = %s
              AND ticket->'route'->>'revision_id' = %s
              AND ticket->'route'->>'source_id' = 'samples'
              AND ticket->>'issuer' = %s
            LIMIT 2
            """,
            (
                lane.tenant,
                lane.pipeline,
                lane.revision,
                f"acquisition:{source}:{generation}",
            ),
        )
        results = await fetch_probe_rows(cursor)
    if not results:
        return None
    if len(results) != 1:
        raise AssertionError("Ambiguous scientific delivery")
    key, status, size, observed = results[0]
    if observed != checksum:
        raise AssertionError(
            "Unexpected capture for the active source generation"
        )
    if status in ("rejected", "cancelled"):
        raise PipelineExecutionError("Intake rejected scientific delivery")
    if status in (
        "reserved",
        "verifying",
        "promoting",
        "admitted",
        "publishing",
    ):
        return None
    if status != "published":
        raise AssertionError("Unknown acquisition journal state")
    if size != 32 or not re.fullmatch(
        re.escape(lane.tenant) + r"/raw/science/[a-f0-9]{32}/samples\.csv",
        _text(key),
    ):
        raise AssertionError("Invalid Bronze publication")
    return _text(key)


def _reading(result: tuple[object, ...], lane: Lane) -> Reading:
    entity, event, identity, raw, state = result
    measurement = require_mapping(raw, "measurement")
    body = require_mapping(state, "observed state")
    signed = require_mapping(body.get("gol_state_value"), "signed state")
    encoded = measurement.get("sample_index")
    if (
        not isinstance(encoded, str)
        or not re.fullmatch(r"0|[1-9][0-9]{0,19}", encoded)
        or (index := int(encoded)) >= 2**64
    ):
        raise AssertionError("Invalid signed measurement index")
    if (
        measurement.get("kind") != "measurement"
        or signed.get("tenant_id") != lane.tenant
        or signed.get("entity_id") != entity
        or signed.get("event_id") != event
        or signed.get("licorne_identity_id") != identity
    ):
        raise AssertionError("Measurement and identity evidence disagree")
    scalars = require_mapping(body.get("scalar_evidence", {}), "scalars")
    names = require_sequence(signed.get("scalar_names", []), "scalar names")
    values = require_sequence(signed.get("scalar_values", []), "scalar values")
    if len(names) != len(values) or any(
        type(value) not in (int, float) for value in values
    ):
        raise AssertionError("Malformed signed measurement series")
    signed_scalars = {_text(k): v for k, v in zip(names, values, strict=True)}
    if signed_scalars != scalars or len(names) != len(scalars):
        raise AssertionError(
            "Signed scientific evidence differs from the state"
        )
    return Reading(
        index,
        _text(measurement.get("coordinate")),
        _text(event),
        _text(entity),
        _text(identity),
        scalars,
    )


def _capture_denial(error: object) -> Failure | None:
    """Never use a generated occurrence ID to attribute a stored denial."""
    if not isinstance(error, str):
        return None
    try:
        diagnostic = Failure.model_validate_json(error)
    except ValidationError:
        return None
    if (
        diagnostic.code is not ErrorCode.ACCESS_DENIED
        or "occurrence_id" not in diagnostic.model_fields_set
    ):
        return None
    return diagnostic


async def _persisted(
    lane: Lane, chunk: Chunk, key: str
) -> tuple[Reading, ...] | None:
    pipeline = f"{lane.tenant}/{lane.pipeline}/{lane.revision}"
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        status = await db.execute(
            """
            WITH candidates AS (
              SELECT failed.step, failed.error, EXISTS (
                SELECT 1 FROM pipeline_executions AS origin
                WHERE origin.tenant_id = failed.tenant_id
                  AND origin.pipeline = failed.pipeline
                  AND origin.correlation_id = failed.correlation_id
                  AND origin.step = 'infer' AND origin.status = 'completed'
                  AND origin.result->'output'->'record'->>'storage_path' = %s
              ) AS current_capture
              FROM pipeline_executions AS failed
              WHERE failed.tenant_id = %s AND failed.pipeline = %s
                AND failed.status = 'failed' AND NOT failed.retry_pending
              ORDER BY failed.created_at, failed.command_id
            ), failures AS (
              SELECT * FROM candidates WHERE current_capture LIMIT 1
            )
            SELECT
              (SELECT step FROM failures),
              (SELECT error FROM failures),
              (SELECT current_capture FROM failures),
              EXISTS (SELECT 1 FROM authz_outbox WHERE tenant_id = %s),
              COUNT(*) FILTER (WHERE updated_at < clock_timestamp() - interval '1 second'),
              COUNT(*)
            FROM pipeline_executions
            WHERE tenant_id = %s AND pipeline = %s
              AND step = 'sink' AND status = 'completed'
              AND result->'output'->'record'->>'storage_path' = %s
            """,
            (
                f"s3://lake/{key}",
                lane.tenant,
                pipeline,
                lane.tenant,
                lane.tenant,
                pipeline,
                f"s3://lake/{key}",
            ),
        )
        (progress,) = await fetch_probe_rows(status)
        step, error, current_capture, pending, settled, completed = progress
        if step is not None and current_capture is True:
            phase = (
                step
                if step in ("infer", "resolve", "sink", "discover")
                else "unknown"
            )
            terminal = PipelineExecutionError(
                f"Scientific Vision {phase} failed: {bounded_failure(error)}"
            )
            terminal.diagnostic = _capture_denial(error)
            raise terminal
        if type(completed) is not int or not 0 <= completed <= len(chunk.rows):
            raise AssertionError("Unexpected scientific sink count")
        if pending is not False or completed < len(chunk.rows):
            return None
        cursor = await db.execute(
            """
            SELECT s.entity_id, e.event_id, i.licorne_identity_id::text,
                   e.properties->'gol_value', s.state_value
            FROM pipeline_executions sink
            JOIN eskg_events e ON e.tenant_id = sink.tenant_id
              AND e.properties->>'record_id' =
                  sink.result->'output'->'record'->>'record_id'
            JOIN entity_states s ON s.tenant_id = e.tenant_id
              AND s.event_id = e.event_id AND s.event_time = e.event_time
            JOIN identity_links i ON i.tenant_id = s.tenant_id
              AND i.entity_id = s.entity_id
            WHERE sink.tenant_id = %s AND sink.pipeline = %s
              AND sink.step = 'sink' AND sink.status = 'completed'
              AND sink.result->'output'->'record'->>'storage_path' = %s
              AND e.properties->>'gol_symbol_key' = %s
              AND NULLIF(e.properties->>'gol_receipt','') IS NOT NULL
              AND s.state_type = 'MEASUREMENT'
              AND s.state_value->>'gol_state_symbol_key' = %s
              AND NULLIF(s.state_value->>'gol_state_receipt','') IS NOT NULL
              AND s.event_time <= date_trunc('second', clock_timestamp())
              AND 2 = (
                SELECT COUNT(DISTINCT p.step) FROM pipeline_executions p
                WHERE p.tenant_id = sink.tenant_id AND p.pipeline = sink.pipeline
                  AND p.correlation_id = sink.correlation_id
                  AND p.status = 'completed' AND p.step IN ('infer','resolve')
              )
            LIMIT %s
            """,
            (
                lane.tenant,
                pipeline,
                f"s3://lake/{key}",
                lane.ontology + "::Measurement",
                lane.ontology + "::ObservationState",
                len(chunk.rows) + 1,
            ),
        )
        rows = await fetch_probe_rows(cursor)
    if len(rows) < len(chunk.rows):
        if settled == len(chunk.rows):
            raise AssertionError(
                f"Scientific graph missing evidence after commit {len(rows)}/{len(chunk.rows)}"
            )
        return None
    return reconcile(chunk, [_reading(row, lane) for row in rows])


def _dashboard(lane: Lane, reading: Reading, *, causal: bool) -> str:
    source = "analysis" if causal else "events"
    columns = (
        {"samples": "observation_count", "links": "causal_links"}
        if causal
        else {
            "eventKey": "@id",
            "eventKind": "kind",
            "coordinate": "coordinate",
        }
    )
    measure = "observations" if causal else "eventCount"
    return json.dumps(
        {
            "version": 1,
            "title": "Scientific " + lane.ontology,
            "sources": [
                {
                    "id": source,
                    "label": source,
                    "grain": "entity" if causal else "event",
                    "input": {
                        "kind": "causal" if causal else "events",
                        "ids": [reading.entity if causal else reading.event],
                        "fields": [
                            f"{name}={path}" for name, path in columns.items()
                        ],
                        **(
                            {}
                            if causal
                            else {
                                "symbol": lane.ontology + "::Measurement",
                                "start_ms": 0,
                                "end_ms": 4102444800000,
                            }
                        ),
                    },
                }
            ],
            "fields": [
                {
                    "id": name,
                    "label": name,
                    "kind": "integer" if causal else "text",
                    "source": source,
                }
                for name in columns
            ],
            "measures": [
                {
                    "id": measure,
                    "source": source,
                    **(
                        {
                            "label": "Observations",
                            "field": "samples",
                            "op": "max",
                            "role": "causal",
                        }
                        if causal
                        else {
                            "label": "Event count",
                            "field": "eventKey",
                            "op": "count",
                        }
                    ),
                }
            ],
            "widgets": [
                {
                    "id": "summary" if causal else "byCoordinate",
                    "title": "Observations"
                    if causal
                    else "Measurements by coordinate",
                    "kind": "metric" if causal else "pivot",
                    "rows": [] if causal else ["eventKind"],
                    "columns": [] if causal else ["coordinate"],
                    "measures": [measure],
                }
            ],
        }
    )


async def _project(
    gateway: GatewayClient,
    lane: Lane,
    definition: str,
    name: str,
    expected_id: str,
    expected: Mapping[str, str],
) -> tuple[str, str]:
    data = await gateway.execute(lane.token, _QUERY, {"definition": definition})
    snapshot = require_json_object(
        _text(data.get("analyticalSnapshot")), "snapshot"
    )
    sources = require_mapping(snapshot.get("sources"), "sources")
    view = require_mapping(sources.get(name), "projection")
    pin = _text(view.get("snapshot"))
    root = _text(snapshot.get("snapshot"))
    if (
        view.get("ids") != [expected_id]
        or view.get("generation") != lane.generation
        or view.get("rows") != [expected]
        or not re.fullmatch("[a-f0-9]{64}", pin)
        or not re.fullmatch("[a-f0-9]{64}", root)
    ):
        raise AssertionError(
            "Gateway projection differs from committed evidence"
        )
    return pin, root


async def _explain_skip(
    lane: Lane, reading: Reading, error: CausalSkipped
) -> str:
    """Locate the original event against the exact closed analysis window.

    Never filter the selected event by time before computing its age.
    The count covers all states of this zero-hop entity at probe time.
    """
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            """
            SELECT COUNT(*) FILTER (WHERE s.event_id = %s),
                   MAX((EXTRACT(EPOCH FROM (r.window_end-s.event_time))*1000000)::bigint)
                      FILTER (WHERE s.event_id = %s
                        AND s.event_time = (s.state_value->'gol_state_value'->>'event_time')::timestamptz),
                   (EXTRACT(EPOCH FROM (r.window_end-r.window_start))*1000000)::bigint,
                   COUNT(*) FILTER (WHERE s.event_time BETWEEN r.window_start AND r.window_end)
            FROM causal_runs AS r
            JOIN entity_states AS s
              ON s.tenant_id = r.tenant_id AND s.entity_id = %s
            WHERE r.tenant_id = %s AND r.target = %s AND r.cache_key = %s
              AND r.status = 'skipped'
              AND r.result_summary->>'gol_symbol_key' = %s
              AND r.result_summary->'gol_value'->>'reason' = %s
              AND (r.result_summary->'gol_value'->>'window_start')::timestamptz = r.window_start
              AND (r.result_summary->'gol_value'->>'window_end')::timestamptz = r.window_end
            GROUP BY r.window_start, r.window_end
            """,
            (
                reading.event,
                reading.event,
                reading.entity,
                lane.tenant,
                "entity:" + reading.entity,
                error.cache_key,
                lane.ontology + "::CausalRun",
                error.reason,
            ),
        )
        rows = await fetch_probe_rows(cursor)
    match rows:
        case [(1, int(age), int(width), int(states))] if (
            width > 0 and states >= 0
        ):
            position = (
                "before" if age > width else "after" if age < 0 else "inside"
            )
            return f"position={position} age_us={age} width_us={width} states={states}"
        case _:
            raise AssertionError("Amarth skip scope missing or ambiguous")


async def _check_window(
    lane: Lane, reading: Reading, result: Mapping[str, object]
) -> bool:
    """Compare the zero-hop Amarth scope to the actual persisted states.

    Earlier batches can contribute within the same tenant's rolling window.
    The selected current measurement must itself be inside that window.
    Return whether that same event also falls in the final 15 minutes.
    This comparison never changes the command or its admitted inputs.
    """
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            """
            SELECT COUNT(*), COUNT(DISTINCT s.event_id),
                   COUNT(*) FILTER (WHERE s.event_id = %s),
                   BOOL_AND(s.state_type = 'MEASUREMENT'
                     AND s.state_value->>'gol_state_symbol_key' = %s),
                   BOOL_AND(s.event_time >= r.window_end - interval '15 minutes')
                       FILTER (WHERE s.event_id = %s)
            FROM causal_runs AS r
            JOIN entity_states AS s
              ON s.tenant_id = r.tenant_id AND s.entity_id = %s
              AND s.event_time BETWEEN r.window_start AND r.window_end
            WHERE r.tenant_id = %s AND r.target = %s AND r.cache_key = %s
              AND r.status = 'success'
              AND r.result_summary->>'gol_symbol_key' = %s
              AND NULLIF(r.result_summary->>'gol_receipt', '') IS NOT NULL
            """,
            (
                reading.event,
                lane.ontology + "::ObservationState",
                reading.event,
                reading.entity,
                lane.tenant,
                "entity:" + reading.entity,
                _text(result.get("cache_key")),
                lane.ontology + "::CausalRun",
            ),
        )
        (summary,) = await fetch_probe_rows(cursor)
    if (
        result.get("entity_scope_size") != 1
        or summary[:4]
        != (
            result.get("observation_count"),
            result.get("event_scope_size"),
            1,
            True,
        )
        or len(summary) != 5
        or not isinstance(summary[4], bool)
    ):
        raise AssertionError("Amarth window differs from measured state scope")
    return summary[4]


async def _publication(
    lane: Lane,
    chunk: Chunk,
    source: str,
    generation: int,
    check: Callable[[], Awaitable[None]],
) -> str:
    if not re.fullmatch("science_[a-f0-9]{32}", source) or generation < 1:
        raise ValueError("Invalid acquisition generation")

    async def publication() -> str | None:
        await check()
        return await _published(lane, chunk, source, generation)

    return await eventually(
        publication,
        timeout_seconds=7200,
        description="scientific Bronze publication",
        abort_on=(Exception,),
    )


async def _resolution(
    lane: Lane, key: str, *, expect_creation: bool
) -> str | Failure | None:
    pipeline = f"{lane.tenant}/{lane.pipeline}/{lane.revision}"
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            """
            SELECT CASE
                     WHEN origin.status = 'failed' THEN 'infer_failed'
                     WHEN resolution.retry_pending THEN 'retry_pending'
                     ELSE resolution.status
                   END,
                   CASE WHEN origin.status = 'completed'
                             AND resolution.status = 'failed'
                             AND NOT resolution.retry_pending
                        THEN resolution.error END,
                   resolution.result->'output'->'record'->>'storage_path' =
                     origin.result->'output'->'record'->>'storage_path'
                   AND resolution.result->'output'->'record'->>'record_id' =
                     origin.result->'output'->'record'->>'record_id'
                   AND CASE WHEN jsonb_typeof(projected.items) = 'array'
                            THEN jsonb_array_length(projected.items) = 1
                            ELSE FALSE END
                   AND projected.items->0->'is_unknown' = 'false'::jsonb
                   AND projected.items->0->'licorne_created_identity' = to_jsonb(%s::boolean)
                   AND EXISTS (
                     SELECT 1 FROM identity_prototypes AS prototype
                     WHERE prototype.tenant_id = resolution.tenant_id
                       AND prototype.entity_id = projected.items->0->>'resolved_entity_id'
                       AND to_jsonb(prototype.licorne_identity_id) =
                           projected.items->0->'licorne_identity_id'
                       AND NULLIF(prototype.gol_receipt, '') IS NOT NULL
                       AND prototype.gol_value->>'entity_id' = prototype.entity_id
                       AND prototype.gol_value->>'licorne_identity_id' =
                           prototype.licorne_identity_id::text
                       AND prototype.gol_value->>'observation_key' = prototype.observation_key
                   )
            FROM pipeline_executions AS origin
            LEFT JOIN pipeline_executions AS resolution
              ON resolution.tenant_id = origin.tenant_id
             AND resolution.pipeline = origin.pipeline
             AND resolution.correlation_id = origin.correlation_id
             AND resolution.step = 'resolve'
            CROSS JOIN LATERAL (
                SELECT resolution.result->'output'->'data' AS items
            ) AS projected
            WHERE origin.tenant_id = %s AND origin.pipeline = %s
              AND origin.step = 'infer' AND NOT origin.retry_pending
              AND (origin.status = 'failed' OR (
                origin.status = 'completed'
                AND origin.result->'output'->'record'->>'storage_path' = %s
              ))
            ORDER BY (origin.status = 'failed') DESC
            LIMIT 2
            """,
            (expect_creation, lane.tenant, pipeline, f"s3://lake/{key}"),
        )
        rows = await fetch_probe_rows(cursor)
    if not rows:
        return None
    # Failed inference may have no output record. Any such terminal row
    # invalidates this dedicated comparison, without attributing it to a key.
    if rows[0][0] == "infer_failed":
        raise PipelineExecutionError("Scientific fixture inference failed")
    if len(rows) != 1:
        raise AssertionError("Ambiguous one-row scientific capture")
    status, error, matched = rows[0]
    if status in (None, "running", "retry_pending"):
        return None
    if status == "completed" and matched is True:
        return "resolved"
    failure = _capture_denial(error)
    if (
        status == "failed"
        and failure is not None
        and failure.phase is VisionPhase.HANDLER
    ):
        return failure
    raise PipelineExecutionError(
        f"Unverified scientific resolve: {bounded_failure(error)}"
    )


class SinkFailure(PipelineExecutionError):
    """The exact resolution succeeded but the following sink failed terminally."""


async def _sink_settled(lane: Lane, key: str) -> bool | None:
    """Drain this exact delivery before replacing the process generation."""
    pipeline = f"{lane.tenant}/{lane.pipeline}/{lane.revision}"
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        cursor = await db.execute(
            """
            SELECT downstream.status, downstream.retry_pending,
                   EXISTS (SELECT 1 FROM authz_outbox WHERE tenant_id = origin.tenant_id), downstream.error
            FROM pipeline_executions AS origin
            JOIN pipeline_executions AS downstream
              ON downstream.tenant_id = origin.tenant_id
             AND downstream.pipeline = origin.pipeline
             AND downstream.correlation_id = origin.correlation_id
             AND downstream.step = 'sink'
            WHERE origin.tenant_id = %s AND origin.pipeline = %s
              AND origin.step = 'infer' AND origin.status = 'completed'
              AND origin.result->'output'->'record'->>'storage_path' = %s
            LIMIT 2
            """,
            (lane.tenant, pipeline, f"s3://lake/{key}"),
        )
        rows = await fetch_probe_rows(cursor)
    if not rows:
        return None
    if len(rows) != 1:
        raise AssertionError("Ambiguous downstream sink")
    status, retry, pending, error = rows[0]
    if retry is True or status == "running":
        return None
    if status == "failed" and retry is False and pending is False:
        failure = SinkFailure(
            f"Resolved record failed at downstream sink: {bounded_failure(error)}"
        )
        failure.diagnostic = _capture_denial(error)
        raise failure
    if status == "failed" and retry is False and pending is True:
        return None
    if status != "completed" or retry is not False:
        raise PipelineExecutionError(
            "Resolved record failed at downstream sink"
        )
    return True if pending is False else None


async def resolve_probe(
    lane: Lane,
    chunk: Chunk,
    *,
    source: str,
    generation: int,
    expect_creation: bool,
    check: Callable[[], Awaitable[None]],
    denial: Callable[[Failure], Awaitable[str | None]],
) -> str:
    """Compare one immutable row through inference and resolution only.

    The Gateway join must supply an exact effect decision for this capture.
    A correlated denial is diagnostic evidence, never a successful resolution.
    """
    if len(chunk.rows) != 1 or not chunk.envelope:
        raise ValueError("Expected one enveloped measurement")
    key = await _publication(lane, chunk, source, generation, check)
    result: str | Failure = await eventually(
        lambda: _resolution(lane, key, expect_creation=expect_creation),
        timeout_seconds=7200,
        description="current scientific resolution",
        abort_on=(Exception,),
    )
    if isinstance(result, str):
        await eventually(
            lambda: _sink_settled(lane, key),
            timeout_seconds=7200,
            description="downstream sink settlement after resolution",
            abort_on=(Exception,),
        )
        return result

    async def evidence() -> str | None:
        decision = await denial(result)
        if decision in (None, "gateway"):
            return None
        if not re.fullmatch(
            r"gateway write_invariant Flow (?:WriteDown|Restriction|Poisoned|Compound|Clearance|Binding|Busy) "
            r"(?:symbol|field) (?:identity_state|other) (?:fresh|verified) (?:same_generation|pinned)|"
            r"gateway (?:(?:active|pinned)_policy (?:Read|Write|Transfer)|"
            r"write_invariant|(?:retained_|receipt_)?dependencies) "
            r"(?:Runtime|Version|Route|Resource|Dependency|Relationship|Conditional|"
            r"Unavailable|Freshness|Cedar|CedarError|Flow)",
            decision,
        ):
            raise AssertionError("Unverified Gateway decision")
        return decision

    return await eventually(
        evidence,
        timeout_seconds=12.0,
        description="current scientific denial",
        abort_on=(AssertionError,),
    )


async def _explain_denial(
    terminal: PipelineExecutionError,
    lane: Lane,
    denial: Callable[[Failure], Awaitable[str | None]],
) -> None:
    """Attach only the exact Gateway decision to a durable step failure."""
    failure = terminal.diagnostic
    if failure is not None and failure.code is ErrorCode.ACCESS_DENIED:
        # The environment joins the exact Gateway span and returns only
        # allowlisted decision labels. Keep the primary Vision exception.
        try:
            decision = await eventually(
                lambda: denial(failure),
                timeout_seconds=12.0,
                description="scientific Gateway effect decision",
            )
        except AssertionError:
            decision = "no correlated Gateway decision before deadline"
        alias = {
            "science.river": "river",
            "science.machine": "machine",
        }.get(lane.ontology, "unknown")
        terminal.add_note(f"Scientific {alias}: {decision}")


async def collect_outcome(
    gateway: GatewayClient,
    lane: Lane,
    chunk: Chunk,
    authorize: WorkerRequest,
    *,
    source: str,
    generation: int,
    published: Callable[[], None],
    check: Callable[[], Awaitable[None]],
    denial: Callable[[Failure], Awaitable[str | None]],
) -> Outcome:
    """Follow one exact Bronze publication through graph and causal analysis.

    Both operational fixtures use one-second buckets on the ingestion clock.
    No scientific score is derived from these processing-time windows.
    """

    key = await _publication(lane, chunk, source, generation, check)
    published()
    bronze = time.monotonic_ns()
    try:
        readings = await eventually(
            lambda: _persisted(lane, chunk, key),
            timeout_seconds=7200,
            description="scientific graph commits",
            abort_on=(Exception,),
        )
    except PipelineExecutionError as terminal:
        await _explain_denial(terminal, lane, denial)
        raise
    settled = time.monotonic_ns()
    first = readings[0]
    definition = _dashboard(lane, first, causal=False)
    events, event_root = await _project(
        gateway,
        lane,
        definition,
        "events",
        first.event,
        {
            "eventKey": first.event,
            "eventKind": "measurement",
            "coordinate": first.coordinate,
        },
    )
    scope = CausalScope(
        lane.tenant,
        lane.pipeline,
        lane.revision,
        "discover",
        lane.ontology + "::Measurement",
    )
    projected = time.monotonic_ns()
    correlation = await publish_causal_command(
        first.entity,
        source_key=key,
        trace_id=uuid4().hex,
        authorize=authorize,
        scope=scope,
        event=first.event,
    )
    dispatched = time.monotonic_ns()
    side = {"science.machine": "left", "science.river": "right"}.get(
        lane.ontology, "unknown"
    )
    print(
        f"SCIENCE_TIMING side={side} rows={len(readings)} graph_ns={settled - bronze} "
        f"projection_ns={projected - settled} dispatch_ns={dispatched - projected}",
        flush=True,
    )
    try:
        result = await eventually(
            lambda: read_causal_state(
                first.entity, correlation_id=correlation, scope=scope
            ),
            timeout_seconds=7200,
            description="Amarth discovery result",
            abort_on=(Exception,),
        )
    except CausalSkipped as skipped:
        evidence = await _explain_skip(lane, first, skipped)
        raise AssertionError(f"{skipped} side={side} {evidence}") from None
    except PipelineExecutionError as terminal:
        await _explain_denial(terminal, lane, denial)
        raise
    observations, links = (
        result.get("observation_count"),
        result.get("causal_links"),
    )
    if (
        type(observations) is not int
        or observations < 1
        or type(links) is not int
        or links < 0
    ):
        raise AssertionError("Missing Amarth analysis counts")
    within_quarter_hour = await _check_window(lane, first, result)
    analysis, analysis_root = await _project(
        gateway,
        lane,
        _dashboard(lane, first, causal=True),
        "analysis",
        first.entity,
        {"samples": str(observations), "links": str(links)},
    )
    return Outcome(
        lane,
        readings,
        definition,
        _text(result.get("cache_key")),
        observations,
        links,
        within_quarter_hour,
        (events, analysis),
        (event_root, analysis_root),
    )


async def _unchanged(
    gateway: GatewayClient,
    owner: Lane,
    arguments: Mapping[str, object],
    expected: str,
) -> None:
    data = await gateway.execute(owner.token, _QUERY, arguments)
    delta = require_json_object(
        _text(data.get("analyticalSnapshot")), "owner projection"
    )
    if delta != {"sources": {}, "snapshot": expected}:
        raise AssertionError("Owner snapshot changed during cross-tenant check")


async def check_isolation(
    gateway: GatewayClient, own: Outcome, foreign: Outcome
) -> None:
    """Observe non-disclosure while the owner can still read the exact pins.

    A field-level FORBIDDEN may mask an internal error. These observations
    do not establish which authorization rule caused it.
    """
    if (
        own.lane.tenant == foreign.lane.tenant
        or own.cache_key == foreign.cache_key
        or set(own.pins).intersection(foreign.pins)
    ):
        raise AssertionError("Scientific scopes or cache entries overlap")
    for name, pin, root in zip(
        ("events", "analysis"), foreign.pins, foreign.snapshots, strict=True
    ):
        definition = _dashboard(
            foreign.lane, foreign.readings[0], causal=name == "analysis"
        )
        arguments = {
            "definition": definition,
            "known": json.dumps({name: pin}),
        }
        await _unchanged(gateway, foreign.lane, arguments, root)
        try:
            await gateway.execute(own.lane.token, _QUERY, arguments)
        except GraphQLOperationError as error:
            error.require_forbidden(["analyticalSnapshot"])
        else:
            raise AssertionError(
                "Gateway accepted a foreign analytical projection"
            )
        await _unchanged(gateway, foreign.lane, arguments, root)
