"""Real Gateway upload, derived access and distributed trace assertions."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import datetime
from time import perf_counter

import pytest
from assertions import (
    complete_tempo_trace,
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
    require_tempo_native_spans,
    tempo_service_names,
)
from clients import (
    ONTOLOGY_ID,
    OUTSIDER_ID,
    TENANT_ID,
    UPLOADER_ID,
    DerivedPipelineState,
    GatewayClient,
    GraphQLOperationError,
    PipelineExecutionError,
    RelationshipSpec,
    assert_no_streaming_commands,
    authenticated_token,
    canonical_spicedb_object_id,
    consume_dead_letter,
    consume_lineage,
    delivery_settled,
    read_pipeline_state,
    read_s3_object,
    read_tempo_trace,
    reserve_upload,
    stage_upload,
    statuses_by_step,
    upload_declaration,
)
from environment import PipelineFailureEvent
from galadril_pipeline.events import EventStatus, Failure
from galadril_pipeline.telemetry_contract import (
    EVENT_VISION_STEP_FAILED,
    ErrorCode,
    VisionPhase,
)
from gateway_scenario import (
    GatewayScenario,
    require_nonempty_string_field,
)
from intake_telemetry import require_intake_trace
from pipeline_measurements import measure

_STEP_ORDER = ("infer", "resolve", "sink")
_EXPECTED_STEPS = frozenset(_STEP_ORDER)
_PIPELINE_TRACE_SERVICES = frozenset(
    {"galadril-gateway", "galadril-intake", "galadril-vision"}
)
_FAILURE_PROBE = "private diagnostic fixture input"
_EXPECTED_LINEAGE_STATUSES = {
    "infer": frozenset({"accepted", "running", "completed"}),
    "resolve": frozenset({"running", "completed"}),
    "sink": frozenset({"running", "completed"}),
}
_GATEWAY_TRACE_ID = "87e27b4f8c1245938b79ca2831a4f385"


async def _gateway_search(
    gateway: GatewayClient, token: str, entity_id: str
) -> Sequence[object]:
    """Searches one derived entity through the public access API."""
    data = await gateway.execute(
        token,
        """
        query Search($input: StructuredSearchInput!) {
          structuredSearch(input: $input) { kind entityId payload }
        }
        """,
        {"input": {"entityId": entity_id, "limit": 10}},
    )
    return require_sequence(data.get("structuredSearch"), "structuredSearch")


async def _tempo_trace_with_services(
    trace_id: str,
    required_services: frozenset[str],
    required_commands: tuple[str, ...] = (),
) -> dict[str, object] | None:
    """Waits until native command, Kafka and Gateway spans are queryable."""
    trace = await read_tempo_trace(trace_id)
    if trace is not None and (
        missing := required_services - tempo_service_names(trace)
    ):
        raise AssertionError(f"Tempo trace lacks {sorted(missing)}")
    complete = complete_tempo_trace(trace, required_services)
    if complete is not None and required_commands:
        require_tempo_native_spans(complete, required_commands)
        require_intake_trace(complete, trace_id)
    return complete


async def _assert_upload_security_boundaries(
    gateway: GatewayClient,
    staging_key: str,
) -> None:
    """Rejects confused-deputy and path attacks before S3 promotion."""
    mutation = """
        mutation CompleteUpload($stagingKey: String!, $targetName: String!) {
          completeUpload(stagingKey: $stagingKey, targetName: $targetName)
        }
    """
    for token, key, name in (
        (
            authenticated_token(UPLOADER_ID, tenant_id="isolated_e2e_tenant"),
            staging_key,
            "stolen.txt",
        ),
        (
            authenticated_token(UPLOADER_ID),
            f"other_tenant/{UPLOADER_ID}/stolen",
            "stolen.txt",
        ),
        (authenticated_token(UPLOADER_ID), staging_key, "../escaped.txt"),
        (authenticated_token(UPLOADER_ID), staging_key, "nested/escaped.txt"),
    ):
        with pytest.raises(AssertionError, match="GraphQL operation failed"):
            await gateway.execute(
                token,
                mutation,
                {"stagingKey": key, "targetName": name},
            )


_STATUS = (
    "query($key:String!){uploadStatus(stagingKey:$key){state rawKey reason}}"
)
_COMPLETE = "mutation($key:String!,$name:String!){completeUpload(stagingKey:$key,targetName:$name)}"
_CANCEL = "mutation($key:String!){cancelUpload(stagingKey:$key)}"


async def _check_quarantine(scenario: GatewayScenario) -> None:
    """Observe staging without a published object or a runnable Kafka command."""
    gateway, token = scenario.gateway, scenario.uploader_token
    name = "e2e-record-71.txt"
    payload = b"Bounded transfer fixture"
    declaration = upload_declaration(payload, name)
    first = await reserve_upload(gateway, token, declaration)
    repeated = await reserve_upload(gateway, token, declaration)
    assert repeated.key == first.key
    with pytest.raises(GraphQLOperationError):
        await reserve_upload(
            gateway, token, {**declaration, "size": len(payload) + 1}
        )
    key = {"key": first.key}
    proposed = {**key, "name": name}
    target = f"{scenario.tenant_id}/raw/default/{first.key.rsplit('/', 1)[-1]}/{name}"
    assert (await gateway.execute(token, _STATUS, key))["uploadStatus"] == {
        "state": "reserved",
        "rawKey": None,
        "reason": None,
    }
    for unauthorized in (
        scenario.outsider_token,
        authenticated_token(UPLOADER_ID, tenant_id="isolated_e2e_tenant"),
    ):
        for query in (_STATUS, _CANCEL):
            with pytest.raises(GraphQLOperationError):
                await gateway.execute(unauthorized, query, key)
    assert await repeated.put(bytes(len(payload))) in (400, 403)
    assert await repeated.put(payload) in (200, 201, 204)
    assert await first.put(payload) == 412
    assert (await gateway.execute(token, _STATUS, key))["uploadStatus"] == {
        "state": "transferred",
        "rawKey": None,
        "reason": None,
    }
    assert await read_s3_object(target) is None
    grant = RelationshipSpec(
        "tenant", scenario.tenant_id, "administrator", "user", UPLOADER_ID
    )
    await scenario.spicedb.delete(grant)
    try:
        with pytest.raises(GraphQLOperationError):
            await gateway.execute(token, _COMPLETE, proposed)
        assert await read_s3_object(target) is None
    finally:
        await scenario.spicedb.touch(grant)
    for _ in range(2):
        assert (await gateway.execute(token, _CANCEL, key))[
            "cancelUpload"
        ] is True
    with pytest.raises(GraphQLOperationError):
        await gateway.execute(token, _COMPLETE, proposed)
    assert await read_s3_object(target) is None

    async def must_remain_quarantined(malicious: bytes) -> None:
        ticket = await reserve_upload(
            gateway, token, upload_declaration(malicious, name)
        )
        assert await ticket.put(malicious) in (200, 201, 204)
        with pytest.raises(GraphQLOperationError):
            await gateway.execute(
                token, _COMPLETE, {"key": ticket.key, "name": name}
            )
        result = await gateway.execute(token, _STATUS, {"key": ticket.key})
        assert result["uploadStatus"] == {
            "state": "rejected",
            "reason": "inspection_failed",
            "rawKey": None,
        }
        assert (
            await read_s3_object(
                f"{scenario.tenant_id}/raw/default/{ticket.key.rsplit('/', 1)[-1]}/{name}"
            )
            is None
        )

    for malicious in (
        b"<script>blocked</script>",
        b"%PDF-1.7\ninvalid",
        b"\x00hidden",
    ):
        await must_remain_quarantined(malicious)
    async with scenario.environment.scanner_outage():
        await must_remain_quarantined(
            b"Valid text while the scanner is offline."
        )
    await assert_no_streaming_commands()


async def upload_fixture_text(
    scenario: GatewayScenario,
    content: bytes,
    target_name: str,
    *,
    mime: str = "text/plain",
    check_upload_boundaries: bool = False,
) -> str:
    """Promotes a test input through the real Gateway and object store."""
    gateway, uploader_token = scenario.gateway, scenario.uploader_token
    print("E2E stage: uploading through Gateway", flush=True)
    started = perf_counter()
    staging_key = await stage_upload(
        gateway,
        uploader_token,
        content,
        target_name,
        mime=mime,
        trace_id=_GATEWAY_TRACE_ID,
    )
    transferred = perf_counter()
    if check_upload_boundaries:
        await _assert_upload_security_boundaries(gateway, staging_key)
    verification_started = perf_counter()
    complete_data = await gateway.execute(
        uploader_token,
        """
        mutation CompleteUpload(
          $stagingKey: String!, $targetName: String!
        ) {
          completeUpload(
            stagingKey: $stagingKey,
            targetName: $targetName
          )
        }
        """,
        {
            "stagingKey": staging_key,
            "targetName": target_name,
        },
        trace_id=_GATEWAY_TRACE_ID,
    )
    nonce = staging_key.rsplit("/", 1)[-1]
    object_key = f"{scenario.tenant_id}/raw/default/{nonce}/{target_name}"
    assert complete_data.get("completeUpload") == object_key
    if check_upload_boundaries:
        print(
            f"E2E measured upload bytes={len(content)} transfer_ms={(transferred - started) * 1000:.1f} admission_ms={(perf_counter() - verification_started) * 1000:.1f}",
            flush=True,
        )
        recovered = await gateway.execute(
            uploader_token, _COMPLETE, {"key": staging_key, "name": target_name}
        )
        assert recovered == complete_data
        status = await gateway.execute(
            uploader_token, _STATUS, {"key": staging_key}
        )
        assert status["uploadStatus"] == {
            "state": "admitted",
            "rawKey": object_key,
            "reason": None,
        }
        with pytest.raises(GraphQLOperationError):
            await gateway.execute(uploader_token, _CANCEL, {"key": staging_key})
    return object_key


async def ingest_record(
    scenario: GatewayScenario,
    *,
    check_upload_boundaries: bool = False,
    restart_before_consumption: bool = False,
    measured: bool = False,
) -> tuple[DerivedPipelineState, str, str]:
    """Waits for the committed state, draining the authorization outbox."""
    spicedb = scenario.spicedb
    original = b"Galadril E2E record crossing the complete pipeline.\n"
    payload = measure(original).content if measured else original

    async def admit() -> str:
        return await upload_fixture_text(
            scenario,
            payload,
            "e2e-record.json" if measured else "e2e-record.txt",
            mime="application/json" if measured else "text/plain",
            check_upload_boundaries=check_upload_boundaries,
        )

    if restart_before_consumption:
        await _check_quarantine(scenario)
        async with scenario.environment.pause_ingress():
            object_key = await admit()
            await eventually(
                lambda: delivery_settled(scenario.tenant_id, object_key),
                timeout_seconds=90.0,
                description="Intake acknowledgement before Gateway restart",
            )
            await assert_no_streaming_commands()
            print("E2E stage: restarting Gateway after publication", flush=True)
            await scenario.environment.restart_upload_gateway()
            await eventually(
                lambda: scenario.gateway.gol_authoring_ready(
                    scenario.uploader_token
                ),
                timeout_seconds=90.0,
                description="Gateway after journal recovery",
            )
    else:
        object_key = await admit()

    s3_evidence = await read_s3_object(object_key)
    assert s3_evidence is not None
    assert bool(s3_evidence.metadata.get("authz-gol-admission"))
    assert {
        key: value
        for key, value in s3_evidence.metadata.items()
        if key != "authz-gol-admission"
    } == {
        "tenant": TENANT_ID,
        "owner": UPLOADER_ID,
        "authz-origin": "gateway",
        "ingestion-sha256": hashlib.sha256(payload).hexdigest(),
        "authz-permission": "ingest",
        "authz-resource": f"raw:{object_key}",
        "authz-issuer": "https://aeluin.gravitalia.com",
        "authz-delegation-id": s3_evidence.metadata["authz-delegation-id"],
    }
    assert len(s3_evidence.metadata["authz-delegation-id"]) == 32
    assert s3_evidence.tags == {
        "owner": UPLOADER_ID,
        "tenant": TENANT_ID,
    }

    print("E2E stage: awaiting terminal pipeline state", flush=True)
    state = await eventually(
        read_pipeline_state,
        timeout_seconds=360.0,
        description="terminal Vision DAG and drained authz outbox",
        abort_on=(PipelineExecutionError,),
    )
    assert state.completed_steps == _EXPECTED_STEPS
    assert state.state_value.get("label") == "gateway-e2e-record"

    source_raw_id = await spicedb.source_raw_id(state.entity_id)
    assert source_raw_id == canonical_spicedb_object_id(object_key)

    assert source_raw_id is not None
    return state, object_key, source_raw_id


async def assert_ingestion_access(
    scenario: GatewayScenario,
    state: DerivedPipelineState,
    object_key: str,
    source_raw_id: str,
) -> None:
    """Checks the source and derived permission projection through public search."""
    gateway = scenario.gateway
    spicedb = scenario.spicedb
    uploader_token = authenticated_token(UPLOADER_ID)
    outsider_token = authenticated_token(OUTSIDER_ID)
    assert await spicedb.allowed(
        resource_type="raw",
        resource_id=object_key,
        permission="view",
        user_id=UPLOADER_ID,
    )
    assert await spicedb.allowed(
        resource_type="raw",
        resource_id=source_raw_id,
        permission="view",
        user_id=UPLOADER_ID,
        canonical_resource=True,
    )
    assert await spicedb.allowed(
        resource_type="entity_state",
        resource_id=f"{TENANT_ID}/{state.entity_id}",
        permission="view",
        user_id=UPLOADER_ID,
    )
    assert not await spicedb.allowed(
        resource_type="entity_state",
        resource_id=f"{TENANT_ID}/{state.entity_id}",
        permission="view",
        user_id=OUTSIDER_ID,
    )

    uploader_results = await _gateway_search(
        gateway, uploader_token, state.entity_id
    )
    outsider_results = await _gateway_search(
        gateway, outsider_token, state.entity_id
    )
    assert len(uploader_results) == 1
    uploader_hit = require_mapping(
        uploader_results[0], "uploader structured search hit"
    )
    assert uploader_hit.get("kind") == "entity_state"
    assert uploader_hit.get("entityId") == state.entity_id
    assert outsider_results == []
    isolated_results = await _gateway_search(
        gateway,
        authenticated_token(UPLOADER_ID, tenant_id="isolated_e2e_tenant"),
        state.entity_id,
    )
    assert isolated_results == []
    isolated_search = await gateway.execute(
        authenticated_token(UPLOADER_ID, tenant_id="isolated_e2e_tenant"),
        'query { searchEntities(query: "E2E") { entityId } }',
    )
    assert isolated_search.get("searchEntities") == []
    injection_probe = await gateway.execute(
        outsider_token,
        """
        query SearchInjection($query: String!) {
          searchEntities(query: $query, limit: 10) { entityId }
        }
        """,
        {"query": "' OR 1=1 --"},
    )
    assert injection_probe.get("searchEntities") == []


def _observation_dashboard(event: str, entity: str, instant: int) -> str:
    columns = [
        ("events", "eventKey", "text"),
        ("events", "eventKind", "text"),
        ("states", "origin", "text"),
        ("states", "observed", "timestamp"),
        ("states", "score", "decimal"),
    ]
    return json.dumps(
        {
            "version": 1,
            "title": "Ingested observations",
            "sources": [
                {
                    "id": "events",
                    "label": "Events",
                    "grain": "event",
                    "input": {
                        "kind": "events",
                        "ids": [event],
                        "symbol": f"{ONTOLOGY_ID}::E2EObservation",
                        "start_ms": 0,
                        "end_ms": 4102444800000,
                        "fields": ["eventKey=@id", "eventKind=kind"],
                    },
                },
                {
                    "id": "states",
                    "label": "Historical states",
                    "grain": "state",
                    "input": {
                        "kind": "history",
                        "ids": [entity],
                        "symbol": f"{ONTOLOGY_ID}::ObservationState",
                        "start_ms": instant,
                        "end_ms": instant + 1,
                        "fields": [
                            "origin=event_id",
                            "observed=@event_ms",
                            "score=confidence",
                        ],
                    },
                },
            ],
            "fields": [
                {"id": field, "label": field, "source": source, "kind": kind}
                for source, field, kind in columns
            ],
            "relations": [
                {
                    "id": "observation",
                    "from": "origin",
                    "to": "eventKey",
                    "cardinality": "manyToOne",
                }
            ],
            "measures": [
                {
                    "id": "meanScore",
                    "source": "states",
                    "label": "Mean confidence",
                    "field": "score",
                    "op": "mean",
                }
            ],
            "widgets": [
                {
                    "id": "byEvent",
                    "title": "Confidence by event",
                    "kind": "pivot",
                    "rows": ["eventKind"],
                    "columns": ["observed"],
                    "measures": ["meanScore"],
                }
            ],
        }
    )


async def assert_analytical_access(
    scenario: GatewayScenario, state: DerivedPipelineState
) -> None:
    """Bind the signed state to its event without disclosing adjacent fields."""
    signed = require_mapping(
        state.state_value.get("gol_state_value"), "signed state"
    )
    event = require_nonempty_string_field(signed, "event_id")
    observed = datetime.fromisoformat(
        require_nonempty_string_field(signed, "event_time")
    )
    instant = int(observed.timestamp()) * 1000 + observed.microsecond // 1000
    query = """query Observations($definition:String!, $known:String) {
        analyticalSnapshot(definition:$definition, known:$known)
    }"""
    definition = _observation_dashboard(event, state.entity_id, instant)
    args = {"definition": definition}
    data = await scenario.gateway.execute(scenario.uploader_token, query, args)
    snapshot = require_json_object(
        require_nonempty_string_field(data, "analyticalSnapshot"),
        "observations",
    )
    sources = require_mapping(snapshot["sources"], "projections")
    events = require_mapping(sources["events"], "events")
    states = require_mapping(sources["states"], "states")
    assert events["ids"] == [event]
    assert events["rows"] == [{"eventKey": event, "eventKind": "Observation"}]
    assert states["ids"] == [state.entity_id]
    assert states["rows"] == [
        {
            "origin": event,
            "observed": str(instant),
            "score": str(signed["confidence"]),
        }
    ]
    assert states["generation"] == events["generation"]
    assert states["revision"] == events["revision"]
    args["known"] = json.dumps(
        {"events": events["snapshot"], "states": states["snapshot"]}
    )
    for token in (
        scenario.outsider_token,
        authenticated_token(UPLOADER_ID, tenant_id="isolated_e2e_tenant"),
    ):
        with pytest.raises(GraphQLOperationError) as denial:
            await scenario.gateway.execute(token, query, args)
        denial.value.require_forbidden(("analyticalSnapshot",))

    # The event remains authorized while the history lies outside the window.
    # A missing second input must invalidate the entire result, even on refresh.
    args["definition"] = _observation_dashboard(
        event, state.entity_id, instant + 1
    )
    with pytest.raises(GraphQLOperationError) as incomplete:
        await scenario.gateway.execute(scenario.uploader_token, query, args)
    incomplete.value.require_forbidden(("analyticalSnapshot",))


async def assert_ingestion_lineage(state: DerivedPipelineState) -> None:
    """Correlates Kafka lineage with real Intake, Vision and Gateway OTLP traces."""
    print("E2E stage: verifying lineage events", flush=True)
    lineage = await consume_lineage(
        _EXPECTED_LINEAGE_STATUSES, state.correlation_id, 60.0
    )
    statuses = statuses_by_step(lineage)
    assert statuses.get("infer") == {
        "accepted",
        "running",
        "completed",
    }
    assert statuses.get("resolve") == {"running", "completed"}
    assert statuses.get("sink") == {"running", "completed"}
    assert {event.get("correlation_id") for event in lineage} == {
        state.correlation_id
    }
    lineage_trace_ids = {
        trace_id
        for event in lineage
        if isinstance((trace_id := event.get("trace_id")), str)
    }
    assert len(lineage_trace_ids) == 1
    lineage_trace_id = next(iter(lineage_trace_ids))
    completed_commands = {
        require_nonempty_string_field(
            event, "step"
        ): require_nonempty_string_field(event, "command_id")
        for event in lineage
        if event.get("status") == "completed"
    }
    assert completed_commands.keys() == _EXPECTED_STEPS
    assert len(set(completed_commands.values())) == len(_EXPECTED_STEPS)

    print("E2E stage: verifying distributed traces", flush=True)
    await eventually(
        lambda: _tempo_trace_with_services(
            lineage_trace_id,
            _PIPELINE_TRACE_SERVICES,
            tuple(completed_commands[step] for step in _STEP_ORDER),
        ),
        timeout_seconds=60.0,
        description="Intake-to-Vision Tempo trace",
    )
    gateway_trace = await eventually(
        lambda: _tempo_trace_with_services(
            _GATEWAY_TRACE_ID, frozenset({"galadril-gateway"})
        ),
        timeout_seconds=60.0,
        description="caller-propagated Gateway Tempo trace",
    )
    assert "galadril-gateway" in tempo_service_names(gateway_trace)


def _correlated_failure_trace(
    records: Sequence[PipelineFailureEvent], failure: Failure, attempt: int
) -> str | None:
    """Joins origin and broker-confirmed result under one exact trace."""
    occurrence_id = str(failure.occurrence_id)
    observed: dict[str, set[tuple[VisionPhase | None, bool | None]]] = {}
    for record in records:
        if (
            record["event"] == EVENT_VISION_STEP_FAILED
            and record["code"] == failure.code
            and record["occurrence_id"] == occurrence_id
            and record.get("attempt") == attempt
            and (trace_id := record.get("trace_id"))
        ):
            observed.setdefault(trace_id, set()).add(
                (record.get("phase"), record.get("retry_scheduled"))
            )
    expected = {(failure.phase, None), (VisionPhase.RESULT, False)}
    return next(
        (
            trace_id
            for trace_id, phases in observed.items()
            if expected <= phases
        ),
        None,
    )


async def assert_failed_ingestion(scenario: GatewayScenario) -> None:
    """Joins the native execution failure to its committed dead letter and trace."""
    await upload_fixture_text(
        scenario,
        json.dumps({"unexpected": _FAILURE_PROBE}).encode(),
        "e2e-failing-record.txt",
    )
    result = await consume_dead_letter()
    assert result.step == "infer"
    assert result.status is EventStatus.FAILED
    assert result.attempt == 0
    failure = result.failure
    assert failure is not None
    assert failure.code is ErrorCode.INTERNAL
    assert failure.phase is VisionPhase.EXECUTE
    if (
        result.admission is not None
        or result.output
        or result.error_message is not None
        or _FAILURE_PROBE in result.model_dump_json()
    ):
        raise AssertionError(
            "Terminal failure exposed private input or execution output"
        )

    async def correlated_trace() -> str | None:
        records = await scenario.environment.pipeline_failure_events()
        return _correlated_failure_trace(records, failure, result.attempt)

    trace_id = await eventually(
        correlated_trace,
        timeout_seconds=45.0,
        description="corresponding native Vision OTLP failure events",
    )
    trace = await eventually(
        lambda: _tempo_trace_with_services(
            trace_id, _PIPELINE_TRACE_SERVICES, (str(result.command_id),)
        ),
        timeout_seconds=60.0,
        description="native failure trace with its Kafka and Gateway spans",
    )
    if _FAILURE_PROBE in json.dumps(trace, ensure_ascii=False):
        raise AssertionError("Native failure trace exposed private input")
