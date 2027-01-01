"""Bazel-runfiles-aware Docker Compose lifecycle for pipeline E2E tests."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import secrets
import signal
import tarfile
from collections import deque
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import asynccontextmanager, suppress
from copy import deepcopy
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal, NotRequired, TypedDict
from uuid import UUID, uuid4

import orjson
from assertions import (
    eventually,
    is_json_object,
    iter_json_objects,
    require_mapping,
    require_sequence,
)
from clients import (
    VISION_RUNTIME_READY_TIMEOUT_SECONDS,
    prepare_ray_journal,
    vision_runtime_ready,
)
from embedding_fixture import replay_profiles
from galadril_pipeline.events import Failure
from galadril_pipeline.telemetry_contract import (
    ATTR_ERROR_CODE,
    ATTR_ERROR_OCCURRENCE_ID,
    ATTR_PIPELINE_ATTEMPT,
    ATTR_VISION_PHASE,
    ATTR_VISION_RETRY_SCHEDULED,
    EVENT_GOL_WORKER_FAILED,
    EVENT_VISION_STEP_FAILED,
    ErrorCode,
    VisionPhase,
)
from intake_telemetry import (
    IntakeCheckpoint,
    Signal,
    expected_signals,
    intake_signals,
    telemetry_id,
)
from pydantic import ConfigDict, JsonValue, TypeAdapter, ValidationError
from vision_cpu_fixture import (
    VISION_CPU_SERVICES,
    CpuStepProfile,
    VisionCpuConfiguration,
    VisionCpuMode,
    vision_cpu_configuration,
)

from infrastructure.envoy.testing import identity_files, provider_identity

_JSON = TypeAdapter(JsonValue, config=ConfigDict(hide_input_in_errors=True))

_AVRO_SCHEMA_NAMES = (
    "audio.avsc",
    "authz.avsc",
    "authz_tuple.avsc",
    "document.avsc",
    "image.avsc",
    "ingestion_manifest.avsc",
    "observation_context.avsc",
    "sensor.avsc",
    "text.avsc",
    "transaction.avsc",
    "video.avsc",
)
# The two empirical cohorts run through the same authorizing worker pipeline.
EMPIRICAL_STATE_TIMEOUT_SECONDS = 2 * 60 * 60.0
PIPELINE_LIFECYCLE_TIMEOUT_SECONDS = 5 * 60 * 60.0
_SCIENCE_TENANTS = ("debug_tenant", "isolated_e2e_tenant")
_SCIENCE_VOLUMES = (
    "acquisition",
    "acquisition-left",
    "acquisition-right",
    "acquisition-relay",
)
type ScientificSeed = Callable[[str], Awaitable[None]]

_MODEL_VOLUMES = (
    "model-peer",
    "gateway-model-keys",
    "vision-model-keys",
    "scribe-model-keys",
    "snapshots",
)
_CONFIG_CATEGORIES = (
    "application",
    "intake-config",
    "observability",
    "database",
    "proxy",
    "hydra",
    "gol-secrets",
    "registry-secrets",
    "ingestion-secrets",
    "ingestion-delivery",
    "gol-handoff-secrets",
    "scribe-plugins",
    "worker-secrets",
)


CONFIGURATION_IMAGE = (
    "busybox:1.37.0-musl@sha256:"
    "f6a95d611e0a8780fabdb2aec43e31275b2720dfefa3e41b16835bfc42454478"
)


type _ProxyOperation = Literal["up", "port", "logs"]

_PROXY_COMPOSE_COMMANDS: Mapping[_ProxyOperation, tuple[str, ...]] = {
    "up": ("up", "--detach", "--wait", "--no-deps", "api-proxy"),
    "port": ("port", "api-proxy", "8080"),
    "logs": ("logs", "--tail", "80", "api-proxy"),
}
_PROXY_PORT_OVERRIDE = (
    b"services:\n  api-proxy:\n    ports: !override\n      - 127.0.0.1::8080\n"
)
_PROXY_CONFIGURATION_MOUNTS = (
    "application",
    "observability",
    "database",
    "proxy",
)
_PROXY_CONFIGURATION_PROBE = (
    "test -s /config/application/connectors.yaml; "
    "test -s /config/observability/otel-collector.yaml; "
    "test -x /config/database/003-install-extensions.sh; "
    "test -s /config/proxy/envoy.yaml; "
    "test -s /config/proxy/identity/key.pem; "
    "test -s /config/proxy/public/key.pem; "
    'test -z "$(find /config/application /config/observability '
    '/config/database -name key.pem)"'
)
SCIENCE_EXECUTION_PROGRESS = """
    SELECT json_build_object('executions', COALESCE(json_agg(progress), '[]'::json))
    FROM (
        SELECT CASE tenant_id WHEN 'debug_tenant' THEN 'left' ELSE 'right' END AS lane,
               step, status, retry_pending,
               sink_effect_committed,
               prepared_admission_sha256 IS NOT NULL AS staged,
               date_trunc('hour', created_at AT TIME ZONE 'UTC') <>
                   date_trunc('hour', updated_at AT TIME ZONE 'UTC') AS crossed_hour,
               count(*) AS count,
               round(sum(extract(epoch FROM updated_at - created_at)) * 1000)
                   AS claim_to_update_ms,
               round(percentile_cont(0.5) WITHIN GROUP (
                   ORDER BY extract(epoch FROM updated_at - created_at) * 1000
               )) AS p50_ms,
               round(percentile_cont(0.95) WITHIN GROUP (
                   ORDER BY extract(epoch FROM updated_at - created_at) * 1000
               )) AS p95_ms,
               round(max(extract(epoch FROM updated_at - created_at)) * 1000)
                   AS longest_ms,
               round(extract(epoch FROM max(updated_at) - min(created_at)) * 1000)
                   AS span_ms
        FROM pipeline_executions
        WHERE tenant_id IN ('debug_tenant', 'isolated_e2e_tenant')
          AND step IN ('infer', 'resolve', 'sink', 'discover')
          AND status IN ('running', 'completed', 'failed')
        GROUP BY 1, 2, 3, 4, 5, 6, 7
        ORDER BY 1, 2, 3, 4, 5, 6, 7
        LIMIT 96
    ) AS progress
"""
# Restrict the in-memory join key to one terminal resolution in the fixture.
# Never add this column to the published pipeline progress query.
_RESOLUTION_OCCURRENCE = """
    SELECT COALESCE(to_json(CASE WHEN COUNT(*) = 1 THEN
        MAX(CASE WHEN failure->>'code' = 'unavailable'
                 AND failure->>'phase' = 'handler'
                 AND NOT retry_pending AND NOT sink_effect_committed
                 AND failure->>'occurrence_id' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
                 THEN failure->>'occurrence_id' END)
    END), 'null'::json)
    FROM (
        SELECT CASE WHEN error IS JSON OBJECT WITH UNIQUE KEYS
                    THEN error::json END AS failure,
               retry_pending, sink_effect_committed
        FROM public.pipeline_executions
        WHERE tenant_id = 'debug_tenant' AND step = 'resolve' AND status = 'failed'
        LIMIT 2
    ) AS terminal
"""
_PIPELINE_EXECUTION_PROGRESS = """
    SELECT json_build_object(
        'executions', COALESCE((
            SELECT json_agg(row_to_json(execution))
            FROM (
                SELECT step, status, COUNT(*) AS count
                FROM pipeline_executions
                WHERE tenant_id = 'debug_tenant'
                GROUP BY step, status
                ORDER BY step, status
                LIMIT 32
            ) AS execution
        ), '[]'::json),
        'entity_count', (
            SELECT COUNT(*) FROM entity_states WHERE tenant_id = 'debug_tenant'
        ),
        'outbox_count', (
            SELECT COUNT(*) FROM authz_outbox WHERE tenant_id = 'debug_tenant'
        )
    );
"""


class CommandFailure(RuntimeError):
    """Reports a failed environment command with its bounded output."""


class ReviewDenied(CommandFailure):
    """Preserve an effect refusal and its independently correlated phase."""

    def __init__(self, diagnosis: str) -> None:
        super().__init__(f"{diagnosis} — GOL worker effect returned 403")
        owner, _, detail = diagnosis.partition(" ")
        phase = detail.partition(" ")[0]
        self.phase: str | None = (
            phase
            if owner == "gateway" and phase in _GATEWAY_EFFECT_PHASES
            else None
        )

    def require_phase(self, expected: str) -> None:
        """Reject ambiguous denials, including expired or unknown admissions."""
        if self.phase != expected:
            raise AssertionError("Inconclusive Gateway refusal phase") from self


class PipelineFailureEvent(TypedDict):
    """Carries catalog fields that can safely be attached to a failed test."""

    event: str
    code: ErrorCode
    occurrence_id: str
    trace_id: NotRequired[str]
    phase: NotRequired[VisionPhase]
    attempt: NotRequired[int]
    retry_scheduled: NotRequired[bool]


def context_samples(logs: str) -> Iterator[str]:
    """Expose only bounded numeric counters from the isolated Scribe fixture."""
    fields = {
        "scribe.context.facts": ("milliseconds", "outcome"),
        "scribe.context.provider": ("consult", "throttled", "failed"),
        "scribe.context.reasoning": ("tokens",),
        "scribe.context.reservation": ("reduced",),
        "scribe.context.budget": (
            "instructions",
            "skills",
            "tools",
            "history",
            "evidence",
            "media",
            "estimate",
            "cache_read",
            "reserved",
            "output",
            "closing",
        ),
        "scribe.context.totals": (
            "input",
            "output",
            "cache_read",
            "milliseconds",
        ),
    }
    for line in logs.splitlines()[-350:]:
        if len(line) > 2048 or "scribe.context." not in line:
            continue
        try:
            row = _JSON.validate_json(line)
        except ValidationError:
            continue
        if not isinstance(row, dict):
            continue
        event = row.get("event")
        if event == "scribe.context.instruction":
            receipt = row.get("receipt")
            if isinstance(receipt, str) and re.fullmatch(
                "[a-f0-9]{64}", receipt
            ):
                yield "instruction " + receipt
            continue
        if not isinstance(event, str) or event not in fields:
            continue
        counts = [row.get(k) for k in fields[event]]
        if all(type(v) is int and 0 <= v <= 10**9 for v in counts):
            yield event.rsplit(".", 1)[-1] + " " + " ".join(map(str, counts))


def _collector_log_records(
    line: str, *, gateway_only: bool = False
) -> Iterator[dict[str, object]]:
    """Read log records while skipping malformed JSON and mixed-value batches."""
    try:
        envelope = _JSON.validate_json(line)
    except ValidationError:
        return
    if not is_json_object(envelope):
        return
    for resource in iter_json_objects(envelope.get("resourceLogs")):
        if gateway_only:
            owner = resource.get("resource")
            if not is_json_object(owner):
                continue
            if _log_fields(owner).get("service.name") != "galadril-gateway":
                continue
        for scope in iter_json_objects(resource.get("scopeLogs")):
            yield from iter_json_objects(scope.get("logRecords"))


def _log_fields(record: Mapping[str, object]) -> dict[str, str]:
    fields: dict[str, str] = {}
    for pair in iter_json_objects(record.get("attributes")):
        key, value = pair.get("key"), pair.get("value")
        if isinstance(key, str) and is_json_object(value):
            text = value.get("stringValue")
            if key in fields:
                return {}
            if isinstance(text, str):
                fields[key] = text
    return fields


_GATEWAY_EFFECT_PHASES = frozenset(
    """admission effect_request effect_boundary effect_ownership worker_source
    lease_binding native_settlement parent_pipeline worker_identity
    relationship_revision dependencies live_binding
    embedding_profile release related_resource related_resource_bytes
    effect_reader provenance
    retained_dependencies receipt_dependencies write_instance write_invariant
    write_proposal_fields write_proposal_projection write_proposal_validation
    write_visibility outcome_flow active_snapshot pinned_snapshot read_provenance
    provenance_budget sign_receipts pinned_policy active_policy""".split()
)
_GOL_DENIALS = frozenset(
    """Runtime Version Route Resource Dependency Relationship Conditional
    Unavailable Freshness Cedar CedarError Flow""".split()
)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Never select a last-writer winner from duplicate JSON members."""
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate collector member")
    return fields


def _resolution_fields(record: Mapping[str, object]) -> dict[str, str]:
    """Reject duplicate OTLP keys even when the second value is not text."""
    fields: dict[str, str] = {}
    seen: set[str] = set()
    for item in require_sequence(record.get("attributes", []), "attributes"):
        pair = require_mapping(item, "attribute")
        key = pair.get("key")
        value = require_mapping(pair.get("value"), "attribute value")
        if not isinstance(key, str) or key in seen or len(value) != 1:
            raise ValueError("Invalid collector attribute")
        seen.add(key)
        text = value.get("stringValue")
        if isinstance(text, str):
            fields[key] = text
        elif key in {
            "service.name",
            "event.name",
            ATTR_ERROR_OCCURRENCE_ID,
            ATTR_ERROR_CODE,
        }:
            raise ValueError("Invalid collector discriminator")
    return fields


def _invalid_constant(_raw: str) -> object:
    raise ValueError("Non-finite collector value")


_decode_resolution: Callable[[str], object] = json.JSONDecoder(
    object_pairs_hook=_unique_fields, parse_constant=_invalid_constant
).decode


def _resolution_records(line: str) -> Iterator[dict[str, object]]:
    """Check all envelopes before claiming a unique Gateway observation."""
    envelope = require_mapping(_decode_resolution(line), "envelope")
    for item in require_sequence(envelope.get("resourceLogs"), "resources"):
        batch = require_mapping(item, "batch")
        resource = require_mapping(batch.get("resource"), "resource")
        service = _resolution_fields(resource).get("service.name")
        if not service:
            raise ValueError("Missing collector service")
        for entry in require_sequence(batch.get("scopeLogs"), "scopes"):
            scope = require_mapping(entry, "scope")
            for raw in require_sequence(scope.get("logRecords"), "records"):
                record = require_mapping(raw, "record")
                if service == "galadril-gateway":
                    yield record


def _resolution_snapshot(path: Path, occurrence: str) -> str:
    """Read at most the fixture's four MiB rotation limit and one sentinel."""
    limit = 4 * 1024 * 1024
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit or raw.count(b"\n") > 4096:
        return "collector_limit"
    if raw and not raw.endswith(b"\n"):
        return "collector_invalid"
    try:
        return _resolution_gateway(io.StringIO(raw.decode("utf-8")), occurrence)
    except (ValueError, AssertionError, RecursionError):
        return "collector_invalid"


def _resolution_gateway(lines: Iterable[str], occurrence: str) -> str:
    """Match one Gateway span without publishing identifiers or raw fields."""
    owner: tuple[str, str] | None = None
    phases: dict[tuple[str, str], str] = {}
    remaining = 16384
    for line in lines:
        for record in _resolution_records(line):
            if remaining == 0:
                return "collector_limit"
            remaining -= 1
            fields = _resolution_fields(record)
            trace = telemetry_id(record.get("traceId"), 16)
            span = telemetry_id(record.get("spanId"), 8)
            if (
                record.get("eventName") == EVENT_GOL_WORKER_FAILED
                and fields.get(ATTR_ERROR_OCCURRENCE_ID) == occurrence
            ):
                if fields.get(ATTR_ERROR_CODE) != ErrorCode.UNAVAILABLE.value:
                    return "gateway_missing"
                if not trace or not span:
                    return "span_missing"
                if owner is not None:
                    return "ambiguous_gateway"
                owner = (trace, span)
            if fields.get("event.name") != "gol.worker.effect.denied":
                continue
            if not trace or not span:
                return "span_missing"
            key = (trace, span)
            phase = fields.get("phase", "")
            if key in phases:
                phases[key] = "ambiguous_phase"
            elif (
                phase not in _GATEWAY_EFFECT_PHASES
                or fields.get("reason") != "Unavailable"
            ):
                phases[key] = "unknown_phase"
            else:
                archive = {
                    "Some(Expired)": "expired",
                    "Some(Timeout)": "timeout",
                    "Some(Unavailable)": "unavailable",
                    "None": "none",
                }.get(fields.get("archive_error", ""), "unknown")
                phases[key] = f"begin {phase} {archive}"
    if owner is None:
        return "gateway_missing"
    return phases.get(owner, "gateway_only")


def _trial_denial(lines: Iterable[str], failure: Failure) -> str | None:
    """Join only Gateway records from the failed effect's exact OTLP span."""
    if failure.code is not ErrorCode.ACCESS_DENIED:
        return None
    return _gateway_occurrence(lines, str(failure.occurrence_id))


def _gateway_occurrence(lines: Iterable[str], occurrence: str) -> str | None:
    """Locate a Gateway denial without inventing a failed Vision step."""
    owners: set[tuple[str, str]] = set()
    phases: dict[tuple[str, str], set[str]] = {}
    policies: dict[tuple[str, str], set[tuple[str, str, str]]] = {}
    writes: dict[tuple[str, str], list[dict[str, str]]] = {}
    for line in lines:
        for record in _collector_log_records(line, gateway_only=True):
            trace = telemetry_id(record.get("traceId"), 16)
            span = telemetry_id(record.get("spanId"), 8)
            if not trace or not span:
                continue
            key = (trace, span)
            fields = _log_fields(record)
            if record.get("eventName") == EVENT_GOL_WORKER_FAILED and (
                fields.get(ATTR_ERROR_CODE) == ErrorCode.ACCESS_DENIED.value
                and fields.get(ATTR_ERROR_OCCURRENCE_ID) == occurrence
            ):
                owners.add(key)
            name = fields.get("event.name")
            if name in {
                "gol.authorization.write.denied",
                "gol.worker.invariant.denied",
            }:
                writes.setdefault(key, []).append(fields)
            if name == "gol.worker.effect.denied":
                phases.setdefault(key, set()).add(fields.get("phase", ""))
            elif name in {
                "gol.worker.checkpoint.denied",
                "gol.worker.resume.denied",
                "gol.worker.open.denied",
            }:
                phases.setdefault(key, set()).add(name.split(".")[2])
            elif name == "gol.worker.policy.denied":
                policies.setdefault(key, set()).add(
                    (
                        f"{fields.get('archive', '')}_policy",
                        fields.get("operation", ""),
                        fields.get("reason", ""),
                    )
                )
            elif name in {
                "gol.worker.invariant.denied",
                "gol.worker.dependency.denied",
                "gol.worker.write_contract.denied",
            }:
                policies.setdefault(key, set()).add(
                    (name, "", fields.get("reason", ""))
                )
    if len(owners) != 1:
        return None
    owner = owners.pop()
    decision = _gateway_decision(
        phases.get(owner, set()), policies.get(owner, set())
    )
    if decision == "gateway write_invariant Flow":
        return decision + _write_evidence(writes.get(owner, []))
    return decision


def _write_evidence(records: list[dict[str, str]]) -> str:
    """Require one kernel decision and its exact enclosing Gateway check."""
    by_name = {record.get("event.name"): record for record in records}
    rule = by_name.get("gol.authorization.write.denied", {})
    gate = by_name.get("gol.worker.invariant.denied", {})
    fields = (
        rule.get("reason", ""),
        rule.get("target_kind", ""),
        gate.get("write_scope", ""),
        gate.get("input_receipt", ""),
        gate.get("reader", ""),
    )
    if (
        len(records) != 2
        or rule.get("operation") != "Write"
        or fields[0]
        not in {
            "WriteDown",
            "Restriction",
            "Poisoned",
            "Compound",
            "Clearance",
            "Binding",
            "Busy",
        }
        or fields[1] not in {"symbol", "field"}
        or fields[2] not in {"identity_state", "other"}
        or fields[3] not in {"fresh", "verified"}
        or fields[4] not in {"same_generation", "pinned"}
    ):
        return ""
    return " " + " ".join(fields)


def _gateway_decision(
    stages: set[str], decisions: set[tuple[str, str, str]]
) -> str:
    if len(stages) != 1:
        return "gateway"
    (phase,) = stages
    if phase in {"checkpoint", "resume", "open"}:
        return f"gateway {phase}"
    if phase not in _GATEWAY_EFFECT_PHASES:
        return "gateway"
    summary = f"gateway {phase}"
    if len(decisions) != 1:
        return summary
    ((check, operation, reason),) = decisions
    if (
        check == "gol.worker.write_contract.denied"
        and phase == "write_proposal_validation"
    ):
        return (
            f"{summary} {reason}"
            if reason
            in {
                "Unavailable",
                "Precision",
                "Unsupported",
                "Profile",
                "Limit",
                "Mapping",
                "InvalidJson",
                "WriteDenied",
                "AuthorizationUnavailable",
                "ArchiveUnavailable",
                "Business",
            }
            else summary
        )
    if reason not in _GOL_DENIALS:
        return summary
    if check == "gol.worker.invariant.denied" and phase == "write_invariant":
        return f"{summary} {reason}"
    if check == "gol.worker.dependency.denied" and phase in {
        "dependencies",
        "receipt_dependencies",
        "retained_dependencies",
    }:
        return f"{summary} {reason}"
    if (
        check == phase
        and phase in {"active_policy", "pinned_policy"}
        and operation in {"Read", "Write", "Transfer"}
    ):
        return f"{summary} {operation} {reason}"
    return summary


def _otlp_string(value: Mapping[str, object]) -> str:
    raw = value.get("stringValue")
    if not isinstance(raw, str):
        raise ValueError("Expected an OTLP string value")
    return raw


def _otlp_int(value: Mapping[str, object]) -> int:
    raw = value.get("intValue")
    if isinstance(raw, str):
        return int(raw)
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    raise ValueError("Expected an OTLP integer value")


def _is_vision_ingress_ready(record: Mapping[str, object]) -> bool:
    if record.get("body") != {"stringValue": "Vision source ingress ready"}:
        return False
    return record.get("eventName") == "service.ready" or any(
        item.get("key") == "event.name"
        and item.get("value") == {"stringValue": "service.ready"}
        for item in iter_json_objects(record.get("attributes"))
    )


def _failure_event(record: Mapping[str, object]) -> PipelineFailureEvent | None:
    event = record.get("eventName")
    if not isinstance(event, str) or event not in (
        EVENT_GOL_WORKER_FAILED,
        EVENT_VISION_STEP_FAILED,
    ):
        return None

    attributes = {
        key: value
        for attribute in iter_json_objects(record.get("attributes"))
        if isinstance(key := attribute.get("key"), str)
        and is_json_object(value := attribute.get("value"))
    }
    try:
        details = PipelineFailureEvent(
            event=event,
            code=ErrorCode(_otlp_string(attributes.get(ATTR_ERROR_CODE, {}))),
            occurrence_id=str(
                UUID(_otlp_string(attributes.get(ATTR_ERROR_OCCURRENCE_ID, {})))
            ),
        )
        trace_id = telemetry_id(record.get("traceId"), 16)
        if trace_id is not None:
            details["trace_id"] = trace_id
        if event == EVENT_VISION_STEP_FAILED:
            details["phase"] = VisionPhase(
                _otlp_string(attributes.get(ATTR_VISION_PHASE, {}))
            )
            details["attempt"] = _otlp_int(
                attributes.get(ATTR_PIPELINE_ATTEMPT, {})
            )
            retry = attributes.get(ATTR_VISION_RETRY_SCHEDULED, {}).get(
                "boolValue"
            )
            if isinstance(retry, bool):
                details["retry_scheduled"] = retry
    except ValueError:
        return None
    return details


def resolution_trace_matches(
    events: Iterable[PipelineFailureEvent], failure: Failure
) -> bool:
    """Require one Gateway decision and two terminal Vision observations on one trace."""
    current = [
        event
        for event in events
        if event["occurrence_id"] == str(failure.occurrence_id)
    ]
    if len(current) != 3 or any(
        event["code"] != failure.code for event in current
    ):
        return False
    traces = {event.get("trace_id") for event in current}
    if len(traces) != 1 or None in traces:
        return False
    return {
        (
            event["event"],
            event.get("phase"),
            event.get("attempt"),
            event.get("retry_scheduled"),
        )
        for event in current
    } == {
        (EVENT_GOL_WORKER_FAILED, None, None, None),
        (EVENT_VISION_STEP_FAILED, VisionPhase.HANDLER, 0, None),
        (EVENT_VISION_STEP_FAILED, VisionPhase.RESULT, 0, False),
    }


def _pipeline_failure_events(
    lines: Iterable[str],
) -> list[PipelineFailureEvent]:
    """Retain the latest catalog events without their bodies or arbitrary attributes."""
    recent: deque[PipelineFailureEvent] = deque(maxlen=24)
    for line in lines:
        for record in _collector_log_records(line):
            if (event := _failure_event(record)) is not None:
                recent.append(event)
    return list(recent)


_INTAKE_GROUP = "galadril-e2e"


def intake_group_progress(output: str) -> dict[str, int]:
    """Reads only the local Intake notification group's counts and offsets."""
    diagnostics: dict[str, int] = {}
    for group in iter_json_objects(_JSON.validate_json(output)):
        if group.get("group_name") != _INTAKE_GROUP:
            continue
        members = group.get("members")
        if type(members) is int:
            diagnostics["members"] = members
        for partition in iter_json_objects(group.get("partitions")):
            if (
                partition.get("topic") == "s3-notification"
                and partition.get("partition") == 0
            ):
                value = partition.get("current_offset")
                if type(value) is int:
                    diagnostics["committed_offset"] = value
    return diagnostics


def image_loader_command(loader: Path) -> tuple[str, str]:
    """Builds a command that tolerates remote-cache mode-bit loss."""
    return ("/bin/bash", str(loader))


def _add_archive_file(
    archive: tarfile.TarFile,
    source: Path,
    destination: str,
    *,
    mode: int = 0o644,
) -> None:
    """Adds deterministic file content without preserving runfile symlinks."""
    content = source.read_bytes()
    metadata = tarfile.TarInfo(destination)
    metadata.size = len(content)
    metadata.mode = mode
    metadata.mtime = 0
    archive.addfile(metadata, io.BytesIO(content))


def _scientific_authority(source: bytes) -> bytes:
    """Retain the authenticated ingress floor on all derived records and fields."""
    host = require_mapping(_JSON.validate_json(source), "authority")
    floors = require_mapping(host["module_floors"], "module floors")
    floor = dict(
        classification="Restricted",
        compartments=[],
        purposes=None,
        destinations=None,
    )
    additions = {
        module: floor for module in ("science.machine", "science.river")
    }
    if floors.keys() & additions.keys():
        raise ValueError("Existing science floors require explicit review")
    revision = hashlib.sha256(
        source + json.dumps(additions, sort_keys=True).encode()
    ).digest()
    return json.dumps(
        {
            **host,
            "module_floors": {**floors, **additions},
            "revision": {
                "version": {
                    "name": "galadril.gol.e2e_science",
                    "version": "1.0.0",
                },
                "sha256": list(revision),
            },
        }
    ).encode()


def _qualification_authority(source: bytes) -> bytes:
    """Bind the synthetic legal test to a dedicated host revision.

    Clearance is necessary but insufficient. The instance's complete transfer
    checks, manifest allowlist and explicit per-revision consent still apply.
    Mailbox is deliberately absent. No deployed or replay configuration changes.
    """
    host = require_mapping(_JSON.validate_json(source), "authority")
    sinks = require_mapping(host["sinks"], "sinks")
    local = {
        "kind": "External",
        "clearance": "Restricted",
        "compartments": ["Legal"],
        "purposes": ["extraction"],
    }
    revision = hashlib.sha256(
        source + json.dumps(local, sort_keys=True).encode()
    ).digest()
    return json.dumps(
        {
            **host,
            "sinks": {**sinks, "llm": local},
            "revision": {
                "version": {
                    "name": "galadril.gol.e2e_external",
                    "version": "1.0.0",
                },
                "sha256": list(revision),
            },
        }
    ).encode()


def scientific_configuration(
    revisions: Mapping[str, str], mode: VisionCpuMode
) -> VisionCpuConfiguration:
    """Pin each tenant to its own publication and distinct per-step profiles."""
    if set(revisions) != set(_SCIENCE_TENANTS):
        raise ValueError("Both disposable science tenants are required")

    def settings(tenant: str) -> VisionCpuConfiguration:
        return vision_cpu_configuration(
            mode,
            tenant,
            "observations",
            revisions[tenant],
            cpu_dispatch=2,
            compiled_profiles=(
                CpuStepProfile("infer", f"{tenant}-infer", "gpu"),
                CpuStepProfile("resolve", f"{tenant}-resolve", "cpu"),
                CpuStepProfile("sink", f"{tenant}-sink", "cpu"),
                CpuStepProfile("discover", f"{tenant}-discover", "causal"),
            ),
        )

    left, right = map(settings, _SCIENCE_TENANTS)
    first, second = left.native, right.native
    first.ingress["tenants"] = list(_SCIENCE_TENANTS)
    first.profiles.update(second.profiles)
    for base, extra in (
        (first.worker, second.worker),
        (first.command_worker, second.command_worker),
        (first.causal_worker, second.causal_worker),
    ):
        if base is None or extra is None:
            raise ValueError("Missing science worker lane")
        publications = base["publications"]
        additional = extra["publications"]
        if not isinstance(publications, list) or not isinstance(
            additional, list
        ):
            raise ValueError("Invalid science worker bindings")
        publications.extend(additional)
    return left


def _application_package(name: str) -> Path:
    """Resolve one unpacked test wheel by distribution and manifest identity."""
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name):
        raise ValueError("Invalid Scribe plugin fixture package name")
    try:
        wheel = distribution("galadril-plugin-" + name.replace("_", "-"))
    except PackageNotFoundError as error:
        raise ValueError("Missing Scribe plugin fixture") from error

    path = wheel.locate_file(f"galadril_plugins/{name}")
    if not isinstance(path, Path) or not path.is_dir():
        raise ValueError("Expected an unpacked Scribe plugin fixture")
    manifest = require_mapping(
        _JSON.validate_json((path / "plugin.json").read_bytes()),
        "application fixture",
    )
    if manifest.get("id") != name or manifest.get("version") != wheel.version:
        raise ValueError("Unexpected Scribe plugin fixture identity")
    return path


def configuration_archive(
    *,
    streaming: bool = True,
    model_runtime: bool = False,
    scientific: bool = False,
    science_denial: bool = False,
    qualification: bool = False,
    synthetic_legal: bool = False,
    scribe_plugins: tuple[str, ...] = (),
    approved_catalog: bytes | None = None,
) -> bytes:
    """Packages isolated configuration volumes without daemon host paths."""
    if (science_denial and not scientific) or (
        scientific and (qualification or synthetic_legal)
    ):
        raise ValueError("Conflicting fixture authority profiles")
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        plugin_volume = tarfile.TarInfo("scribe-plugins")
        plugin_volume.type = tarfile.DIRTYPE
        plugin_volume.mode = 0o755
        archive.addfile(plugin_volume)
        if len(set(scribe_plugins)) != len(scribe_plugins):
            raise ValueError("Duplicate Scribe plugin fixture")
        for name in scribe_plugins:
            package = _application_package(name)
            for resource in sorted(package.rglob("*")):
                if resource.is_file() and "__pycache__" not in resource.parts:
                    relative = resource.relative_to(package).as_posix()
                    _add_archive_file(
                        archive,
                        resource,
                        f"scribe-plugins/{name}/{relative}",
                    )
        for relative_path in (
            "connectors.yaml",
            "otel-collector.yaml",
        ):
            _add_archive_file(
                archive,
                runfile(f"tests/e2e/fixtures/{relative_path}"),
                (
                    "application/"
                    if relative_path == "connectors.yaml"
                    else "observability/"
                )
                + relative_path,
            )
        _add_archive_file(
            archive,
            runfile("tests/e2e/fixtures/intake.yaml"),
            "intake-config/connectors.yaml",
            mode=0o444,
        )
        authority = runfile("tests/e2e/fixtures/gol-authorities.json")
        if (
            qualification
            or synthetic_legal
            or (scientific and not science_denial)
        ):
            factory = (
                _scientific_authority
                if scientific
                else _qualification_authority
            )
            profile = factory(authority.read_bytes())
            metadata = tarfile.TarInfo("application/gol-authorities.json")
            metadata.size = len(profile)
            archive.addfile(metadata, io.BytesIO(profile))
        else:
            _add_archive_file(
                archive, authority, "application/gol-authorities.json"
            )
        if approved_catalog is None:
            approved_catalog = runfile(
                "tests/e2e/fixtures/executable-capabilities.json"
            ).read_bytes()
        catalog = tarfile.TarInfo("application/executable-capabilities.json")
        catalog.size = len(approved_catalog)
        archive.addfile(catalog, io.BytesIO(approved_catalog))
        profiles = json.dumps(
            {
                "version": 1,
                "tenants": []
                if qualification
                else [
                    {
                        "tenant_id": "debug_tenant",
                        "profiles": [
                            profile.model_dump(mode="json")
                            for profile in replay_profiles()
                        ],
                    }
                ],
            }
        ).encode()
        profile_file = tarfile.TarInfo("application/embedding-profiles.json")
        profile_file.size = len(profiles)
        archive.addfile(profile_file, io.BytesIO(profiles))
        gol = runfile("tests/e2e/fixtures/gol-runtime.json").read_bytes()
        if model_runtime or scientific:
            runtime = require_mapping(_JSON.validate_json(gol), "GOL runtime")
            floors = require_mapping(runtime["ingress_floors"], "source floors")
            if model_runtime:
                floors["isolated_e2e_tenant/default"] = floors[
                    "debug_tenant/default"
                ]
            if scientific:
                context = require_mapping(
                    runtime["context_floor"], "context floor"
                )
                for tenant in _SCIENCE_TENANTS:
                    floors[f"{tenant}/science"] = {
                        **context,
                        "classification": "Restricted",
                    }
            gol = json.dumps(runtime).encode()
        receipt_config = tarfile.TarInfo("application/gol-runtime.json")
        receipt_config.size = len(gol)
        archive.addfile(receipt_config, io.BytesIO(gol))
        worker_key = secrets.token_bytes(32)
        worker_metadata = tarfile.TarInfo("worker-secrets/worker-key")
        worker_metadata.size = len(worker_key)
        worker_metadata.mode = 0o444
        archive.addfile(worker_metadata, io.BytesIO(worker_key))
        for path in (
            "ingestion-secrets/intake-key",
            "ingestion-delivery/kafka-key",
            "gol-handoff-secrets/issuer-key",
        ):
            metadata = tarfile.TarInfo(path)
            metadata.size = 32
            metadata.mode = 0o444
            archive.addfile(metadata, io.BytesIO(secrets.token_bytes(32)))
        gateway_key = secrets.token_bytes(32)
        gateway_metadata = tarfile.TarInfo("registry-secrets/gateway-key")
        gateway_metadata.size = len(gateway_key)
        gateway_metadata.mode = 0o444
        archive.addfile(gateway_metadata, io.BytesIO(gateway_key))
        effect_key = secrets.token_bytes(32)
        effect_metadata = tarfile.TarInfo("gol-secrets/gol-effect-key")
        effect_metadata.size = len(effect_key)
        effect_metadata.mode = 0o444
        archive.addfile(effect_metadata, io.BytesIO(effect_key))
        _add_archive_file(
            archive,
            runfile("infrastructure/observability/tempo.yaml"),
            "observability/tempo.yaml",
        )
        _add_archive_file(
            archive,
            runfile("infrastructure/docker/s3-notifications.yaml"),
            "application/s3-notifications.yaml",
        )
        for name, content in identity_files().items():
            if not name.startswith(
                ("identity/gateway/", "identity/registry/", "identity/hydra/")
            ):
                continue
            destination = name.replace("identity/gateway/", "proxy/public/")
            destination = destination.replace(
                "identity/registry/", "proxy/identity/"
            )
            destination = destination.replace("identity/hydra/", "hydra/tls/")
            metadata = tarfile.TarInfo(destination)
            metadata.size = len(content)
            metadata.mode = 0o444
            archive.addfile(metadata, io.BytesIO(content))
        _add_archive_file(
            archive,
            runfile("infrastructure/envoy/error-page.lua"),
            "proxy/error-page.lua",
        )
        content = runfile("infrastructure/envoy/local.yaml").read_text()
        payload = content.encode("utf-8")
        metadata = tarfile.TarInfo("proxy/envoy.yaml")
        metadata.size = len(payload)
        metadata.mode = 0o444
        archive.addfile(metadata, io.BytesIO(payload))
        for name in ("hydra.yaml", "kratos.yaml", "identity.schema.json"):
            destination = (
                "hydra/hydra.yaml"
                if name == "hydra.yaml"
                else "application/auth/" + name
            )
            _add_archive_file(
                archive, runfile(f"infrastructure/auth/{name}"), destination
            )
        ca = identity_files()["identity/hydra/ca.pem"]
        metadata = tarfile.TarInfo("application/auth/ca.pem")
        metadata.size = len(ca)
        archive.addfile(metadata, io.BytesIO(ca))
        _add_archive_file(
            archive,
            runfile("schemas/spicedb/schema.zed"),
            "application/spicedb/schema.zed",
        )
        if streaming:
            _add_archive_file(
                archive,
                runfile("tests/e2e/fixtures/e2e_inference_model.py"),
                "application/site-packages/e2e_inference_model.py",
            )
            _add_archive_file(
                archive,
                runfile("tests/e2e/fixtures/vision_sitecustomize.py"),
                "application/site-packages/sitecustomize.py",
            )
            if os.environ.get("GALADRIL_E2E_VISION_SIGLIP") == "1":
                _add_archive_file(
                    archive,
                    runfile("tests/e2e/fixtures/vision_kafka_siglip2.py"),
                    "application/site-packages/vision_kafka_siglip2.py",
                )
            for schema_name in _AVRO_SCHEMA_NAMES:
                for category in ("application", "intake-config"):
                    _add_archive_file(
                        archive,
                        runfile(f"schemas/avro/{schema_name}"),
                        f"{category}/avro/{schema_name}",
                    )
        for source_path, destination in (
            (
                "database/docker-entrypoint-initdb.d/003-install-extensions.sh",
                "003-install-extensions.sh",
            ),
            (
                "database/docker-entrypoint-initdb.d/004-create-galadril-app.sh",
                "004-create-galadril-app.sh",
            ),
            ("platform/eskg/postgres/schema.sql", "005-eskg-v2.sql"),
            (
                "infrastructure/docker/init-scripts/01-init-spicedb.sh",
                "010-init-spicedb.sh",
            ),
            (
                "infrastructure/docker/init-scripts/02-init-galadril-roles.sh",
                "020-init-galadril-roles.sh",
            ),
            (
                "infrastructure/docker/init-scripts/03-init-auth.sh",
                "030-init-auth.sh",
            ),
        ):
            _add_archive_file(
                archive,
                runfile(source_path),
                "database/" + destination,
                mode=0o755,
            )
    return output.getvalue()


def runfile(relative_path: str) -> Path:
    """Resolves one workspace file from a Bazel test runfiles tree."""
    relative = Path(relative_path)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Runfile path must remain workspace-relative")
    # Keeping the unresolved module path preserves Bazel's runfiles symlink tree
    # while avoiding caller-controlled environment roots.
    candidate = Path(__file__).absolute().parents[2] / relative
    if not candidate.exists():
        raise FileNotFoundError(f"Runfile is unavailable: {relative_path}")
    return candidate


async def _run(
    command: Sequence[str],
    *,
    environment: Mapping[str, str] | None = None,
    input_bytes: bytes | None = None,
    check: bool = True,
    timeout_seconds: float = 180.0,
) -> str:
    """Runs one bounded orchestration command without blocking the event loop."""
    merged_environment = os.environ.copy()
    if environment is not None:
        merged_environment.update(environment)
    process = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        stdin=(
            asyncio.subprocess.PIPE
            if input_bytes is not None
            else asyncio.subprocess.DEVNULL
        ),
        env=merged_environment,
        start_new_session=True,
    )
    communication = asyncio.create_task(process.communicate(input=input_bytes))
    try:
        output_bytes, _ = await asyncio.wait_for(
            asyncio.shield(communication),
            timeout=timeout_seconds,
        )
    except (TimeoutError, asyncio.CancelledError) as error:
        # OCI loaders spawn tar and Docker children that inherit output pipes.
        # Preserve the reader until the entire command group has been reaped.
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        try:
            output_bytes, _ = await asyncio.wait_for(
                asyncio.shield(communication), timeout=5.0
            )
        except TimeoutError:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            try:
                output_bytes, _ = await asyncio.wait_for(
                    communication, timeout=5.0
                )
            except TimeoutError as cleanup_error:
                raise CommandFailure(
                    "Timed-out orchestration process could not be reaped"
                ) from cleanup_error
        if isinstance(error, asyncio.CancelledError):
            raise
        rendered = " ".join(command)
        output = output_bytes.decode("utf-8", errors="replace")[-100_000:]
        raise CommandFailure(
            f"Command timed out after {timeout_seconds:.2f}s: {rendered}\n{output}"
        ) from error
    output = output_bytes.decode("utf-8", errors="replace")[-100_000:]
    if check and process.returncode != 0:
        rendered = " ".join(command)
        raise CommandFailure(
            f"Command failed with status {process.returncode}: {rendered}\n{output}"
        )
    return output


# The live Chromium harness uses the same bounded command executor as Compose.
run_command = _run


def credential_path(secret: Path) -> str:
    """Validate a private runner-owned file without reading its contents."""
    if not secret.is_absolute() or secret.is_symlink() or not secret.is_file():
        raise ValueError("Missing isolated credential")
    info = secret.stat()
    if (
        not 1 <= info.st_size <= 4096
        or info.st_mode & 0o077
        or info.st_nlink != 1
    ):
        raise ValueError("Invalid credential size, permissions or link count")
    return str(secret.resolve(strict=True))


def _execution_overlays(images: tuple[str, ...]) -> tuple[str, ...]:
    """Keep the recovery listener check out of ordinary execution stacks."""
    if "execution" not in images:
        return ()
    shared = ("--file", str(runfile("tests/e2e/environment/execution.yaml")))
    if os.getenv("GALADRIL_E2E_EXECUTION_RECOVERY") != "1":
        return shared
    return (
        *shared,
        "--file",
        str(runfile("tests/e2e/environment/execution-recovery.yaml")),
    )


class ComposeEnvironment:
    """Loads current-source images and owns an isolated Compose project."""

    __slots__ = (
        "_approved_catalog",
        "_command",
        "_config_volume",
        "_environment",
        "_images",
        "_loaders",
        "_markers",
        "_scribe_plugins",
        "_scientific",
        "_scientific_pins",
        "_local_generation",
        "_qualification_key",
        "_synthetic_legal",
        "_trial_failure",
    )

    def __init__(
        self,
        *,
        scribe_plugins: tuple[str, ...] = (),
        approved_catalog: bytes | None = None,
        qualification_key: Path | Literal["lexical"] | None = None,
        synthetic_legal: bool = False,
    ) -> None:
        self._qualification_key: Path | Literal["lexical"] | None = (
            qualification_key
        )
        self._synthetic_legal = synthetic_legal
        self._trial_failure: Failure | None = None
        self._approved_catalog = approved_catalog
        compose_file = runfile("tests/e2e/environment/compose.yaml")
        project = f"galadril-e2e-{uuid4().hex}"
        self._markers: dict[str, str] = {}
        self._loaders = tuple(os.environ.get("GALADRIL_E2E_IMAGES", "").split())
        intake = [name for name in self._loaders if name.startswith("intake")]
        if len(intake) > 1:
            raise ValueError("A Compose project must use one Intake engine")
        if intake:
            engine = os.environ.get("GALADRIL_E2E_INTAKE", "jvm")
            if engine not in ("jvm", "native") or intake != [
                f"intake_{engine}"
            ]:
                raise ValueError("Unexpected Intake image profile")
        self._images = tuple(
            "intake" if image in intake else image for image in self._loaders
        )
        self._scientific_pins: tuple[tuple[str, str], ...] | None = None
        self._local_generation: tuple[str, ...] | None = None
        self._scientific = os.getenv("GALADRIL_E2E_SCIENTIFIC") == "1"
        self._scribe_plugins = scribe_plugins
        self._config_volume = f"{project}-config"
        self._command = (
            str(runfile("infrastructure/docker/docker-compose")),
            "--project-name",
            project,
            "--file",
            str(compose_file),
        )
        if self._scientific:
            self._command += (
                "--file",
                str(runfile("tests/e2e/environment/scientific.yaml")),
            )
        self._command += _execution_overlays(self._images)
        if os.getenv("GALADRIL_E2E_MODEL_RUNTIME") == "1":
            self._command += (
                "--file",
                str(runfile("tests/e2e/environment/models.yaml")),
            )
        self._environment = {
            "COMPOSE_PROJECT_NAME": project,
            "E2E_SCRIBE_ENABLED": "true"
            if "scribe" in self._images
            else "false",
            "E2E_SCRIBE_PLUGIN_ALLOWLIST": ",".join(scribe_plugins),
            "E2E_CONFIG_VOLUME": self._config_volume,
            "E2E_PLUGIN_VAULT_KEYS": json.dumps(
                {
                    "active": "current",
                    "keys": {
                        "current": base64.b64encode(
                            secrets.token_bytes(32)
                        ).decode("ascii")
                    },
                }
            ),
            "GALADRIL_AUTH_PASSWORD": "e2e-auth-only",
            "HYDRA_DATABASE_PASSWORD": "e2e-hydra-only",
            "POLIS_DATABASE_PASSWORD": "e2e-polis-only",
            "POLIS_API_KEY": "e2e-polis-only-012345678901234567890123456789",
            "POLIS_ENCRYPTION_KEY": "01234567890123456789012345678901",
            "POLIS_CLIENT_SECRET_VERIFIER": "e2e-verifier-only-01234567890123456789",
            "SSO_PROVISIONING_KEY": "e2e-provisioning-only-01234567890123456789",
            "AUTH_PUBLIC_ORIGIN": "https://127.0.0.1:18080",
            "AUTH_LOCAL_LOGIN_ENABLED": "true",
            "AUTH_CLIENT_SECRET": "e2e-client-only-01234567890123456789",
            "AUTH_SESSION_SECRET": "e2e-session-only-01234567890123456789",
            "AUTH_GATEWAY_KEY": "e2e-private-gateway-only-01234567890123456789",
            "HYDRA_SYSTEM_SECRET": "e2e-hydra-system-01234567890123456789",
            "KRATOS_DATABASE_PASSWORD": "e2e-kratos-only",
            "KRATOS_COOKIE_SECRET": "e2e-kratos-cookie-01234567890123456789",
            "KRATOS_CIPHER_SECRET": "01234567890123456789012345678901",
        }

    def _mount_drafting(self, secret: Path) -> None:
        """Bind only the runner secret file to Scribe and verify the privacy model."""
        if "scribe" not in self._images:
            raise ValueError("Missing isolated Scribe credential")
        architecture = os.environ.get(
            "GALADRIL_RESEARCH_ARCHITECTURE", "single"
        )
        if architecture not in ("adaptive", "single"):
            raise ValueError("Invalid delegation policy")
        self._environment["E2E_WORKFLOW_DELEGATION"] = (
            "true" if architecture == "adaptive" else "false"
        )
        model = os.environ["GALADRIL_DRAFT_MODEL"]
        if not re.fullmatch(r"gpt-[a-z0-9.-]{1,60}", model):
            raise ValueError("Invalid OpenAI model")
        self._environment["E2E_OPENAI_KEY_FILE"] = credential_path(secret)
        self._environment["E2E_DRAFT_MODELS"] = json.dumps(
            {
                "openai": {
                    "provider": "openai",
                    "model": model,
                    "reasoning_efforts": ["medium", "low"],
                    "reserve_structured_output": True,
                    "structured_window": {"context": 400000, "output": 128000}
                    if model == "gpt-5.4-mini"
                    else None,
                    "default_reasoning_effort": "medium",
                }
            }
        )

    def _mount_models(self, secret: Path | Literal["lexical"]) -> None:
        """Both modes run real local privacy preprocessing."""
        privacy = Path(os.environ["GALADRIL_LOCAL_REDACTION"])
        if (
            not privacy.is_absolute()
            or privacy.is_symlink()
            or not privacy.is_dir()
        ):
            raise ValueError("Invalid local redaction directory")
        expected = {
            "config.json": "bcffcd343dc5efa5ef2d5a58d2b405eed108f01cc45b48d0a907b333ec41801f",
            "gliner_config.json": "e348cb99a3fc0990a329723d46b5595e5cc9702e19cb9771bc6bab5442bd2db9",
            "model.safetensors": "2100142f31627531497850659dcb3821c99d5e71c08a8e01a98e4b11ef32a199",
            "spm.model": "13c8d666d62a7bc4ac8f040aab68e942c861f93303156cc28f5c7e885d86d6e3",
            "tokenizer_config.json": "3f3978e0c036f2c2588cac34a6047cbb0af0b0dc1814254e291028529805496d",
        }
        if {path.name for path in privacy.iterdir()} != set(expected):
            raise ValueError("Unexpected redaction file")
        for name, fingerprint in expected.items():
            path = privacy / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("Invalid redaction file")
            with path.open("rb") as source:
                if (
                    hashlib.file_digest(source, "sha256").hexdigest()
                    != fingerprint
                ):
                    raise ValueError("Unverified redaction model")
        self._environment["E2E_LOCAL_REDACTION"] = str(
            privacy.resolve(strict=True)
        )
        self._command = (
            *self._command,
            "--file",
            str(runfile("tests/e2e/environment/qualification.yaml")),
        )

        if isinstance(secret, Path):
            self._mount_drafting(secret)
            self._command = (
                *self._command,
                "--file",
                str(runfile("tests/e2e/environment/drafting.yaml")),
            )
            libre = os.environ.get("GALADRIL_LIBREJUSTICE_FILE")
            piste = os.environ.get("GALADRIL_PISTE_FILE")
            if libre is not None or piste is not None:
                if not libre or not piste:
                    raise ValueError("Incomplete legal research configuration")
                paths = (
                    credential_path(Path(libre)),
                    credential_path(Path(piste)),
                )
                if len({*paths, self._environment["E2E_OPENAI_KEY_FILE"]}) != 3:
                    raise ValueError("Provider credentials must be distinct")
                (
                    self._environment["E2E_LIBREJUSTICE_FILE"],
                    self._environment["E2E_PISTE_FILE"],
                ) = paths
                self._command = (
                    *self._command,
                    "--file",
                    str(runfile("tests/e2e/environment/research.yaml")),
                )

    async def load_images(self) -> None:
        """Loads the application images and bounded inference protocol fixture."""
        if self._qualification_key is not None:
            await asyncio.to_thread(self._mount_models, self._qualification_key)
        for service in self._loaders:
            if service == "chat_model" and self._qualification_key is not None:
                continue
            target = f"tests/e2e/load_{service}.sh"
            timeout_seconds = 1200.0 if service.startswith("vision") else 600.0
            started = monotonic()
            print(f"E2E stage: loading {target}", flush=True)
            print(
                await _run(
                    image_loader_command(runfile(target)),
                    timeout_seconds=timeout_seconds,
                ),
                flush=True,
            )
            print(
                f"E2E image import: {service} elapsed={monotonic() - started:.2f}s",
                flush=True,
            )

    async def _prepare_model_volumes(self) -> None:
        """Generate peer keys inside the disposable daemon without emitting them."""
        volumes: list[str] = []
        for name in _MODEL_VOLUMES:
            volume = f"{self._config_volume}-{name}"
            await _run(("docker", "volume", "create", volume))
            volumes.extend(("--volume", f"{volume}:/config/{name}"))
        await _run(
            (
                "docker",
                "run",
                "--rm",
                *volumes,
                CONFIGURATION_IMAGE,
                "sh",
                "-ec",
                "cd /config && umask 077; "
                "chown 1000:1000 snapshots; "
                "for role in vision scribe ray; do "
                'peer="$role"; if [ "$role" = ray ]; then peer=vision; fi; '
                'head -c 32 /dev/urandom > "gateway-model-keys/$role-key"; '
                'cp "gateway-model-keys/$role-key" "$peer-model-keys/$role-key"; '
                "done; chmod 0444 *-model-keys/*-key",
            )
        )

    def model_marker(self, capability: str) -> str:
        """Return a synthetic bearer token scoped to one isolated provider."""
        return self._markers[capability]

    async def _start_model_peer(self) -> None:
        """Pin the simulated peer to this disposable network, CA and two identities."""
        files = provider_identity()
        ca = files["identity/provider/ca.pem"].decode()
        bundle = io.BytesIO()
        with tarfile.open(fileobj=bundle, mode="w") as archive:
            items = {
                "server.py": runfile(
                    "tests/e2e/environment/model_peer.py"
                ).read_bytes(),
                "cert.pem": files["identity/provider/cert.pem"],
                "key.pem": files["identity/provider/key.pem"],
            }
            for capability in (
                "generation",
                "embedding",
                "rotated-embedding",
                "reranking",
            ):
                marker = secrets.token_urlsafe(32)
                self._markers[capability] = marker
                items[capability] = hashlib.sha256(
                    ("Bearer " + marker).encode()
                ).digest()
            for name, content in items.items():
                entry = tarfile.TarInfo(name)
                entry.uid, entry.gid = 1000, 1000
                entry.size, entry.mode = len(content), 0o400
                archive.addfile(entry, io.BytesIO(content))
        await _run(
            (
                "docker",
                "run",
                "--rm",
                "--network=none",
                "--interactive",
                "--volume",
                f"{self._config_volume}-model-peer:/peer",
                CONFIGURATION_IMAGE,
                "tar",
                "-xf",
                "-",
                "-C",
                "/peer",
            ),
            input_bytes=bundle.getvalue(),
        )
        await _run(
            (*self._command, "up", "--detach", "--wait", "model-peer"),
            environment=self._environment,
        )
        (peer,) = await self.cpu_vision_container_ids(("model-peer",))
        address = await _run(
            (
                "docker",
                "inspect",
                "--format",
                "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                peer,
            )
        )
        self._environment["E2E_MODEL_ROUTES"] = json.dumps(
            [
                {
                    "tenant": tenant,
                    "host": host,
                    "port": 8443,
                    "address": address.strip(),
                    "ca_pem": ca,
                }
                for tenant, host in (
                    ("other_tenant", "mistral.example.test"),
                    ("isolated_e2e_tenant", "embeddings.example.test"),
                )
            ]
        )

    async def check_model_redaction(self, marker: str) -> None:
        """Reject a synthetic canary in container logs and exported OTLP logs."""
        logs = await _run(
            (
                *self._command,
                "logs",
                "--no-color",
                "--tail",
                "2000",
                "gateway",
                "api-proxy",
                "registry",
                *(
                    ("vision-cpu-worker", "scribe", "model-peer")
                    if self._markers
                    else ()
                ),
            ),
            environment=self._environment,
        )
        if marker in logs:
            raise AssertionError("Model credential found in service logs")
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "collector.jsonl"
            if not await self._copy_collector_log(path):
                raise AssertionError("Missing collector evidence")

            def leaked() -> bool:
                with path.open("rb") as stream:
                    return any(marker.encode() in line for line in stream)

            if await asyncio.to_thread(leaked):
                raise AssertionError("Model credential found in exported logs")

    async def wait_model_listener(self) -> None:
        """Wait for the operator socket before issuing any single-use admission."""
        await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                "vision-cpu-worker",
                "/app",
                "--wait-model-listener",
            ),
            environment=self._environment,
        )

    async def call_model(
        self,
        service: Literal["scribe", "vision-cpu-worker"],
        body: Mapping[str, object],
    ) -> dict[str, object]:
        """Run the actual typed model client inside the caller with its own mount."""
        output = await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                service,
                "/app",
                "--test-model",
            ),
            environment=self._environment,
            input_bytes=json.dumps(body).encode(),
        )
        line = next(
            (line for line in output.splitlines() if line.startswith("MODEL ")),
            "",
        )
        return require_mapping(
            _JSON.validate_json(line.removeprefix("MODEL ")), "model response"
        )

    async def prepare_configuration(self) -> None:
        """Copies runfiles through Docker stdin into isolated daemon volumes."""
        print("E2E stage: preparing configuration", flush=True)
        print(await _run(("docker", "version")), flush=True)
        print(await _run((self._command[0], "version")), flush=True)
        if os.getenv("GALADRIL_E2E_MODEL_RUNTIME") == "1":
            await self._prepare_model_volumes()
        mounts: list[str] = []
        for category in _CONFIG_CATEGORIES:
            volume = f"{self._config_volume}-{category}"
            await _run(("docker", "volume", "create", volume))
            mounts.extend(("--volume", f"{volume}:/config/{category}"))
        # Older remote Compose clients ignore volume subpaths. Separate volumes
        # also prevent application containers from reading proxy private keys.
        await _run(
            (
                "docker",
                "run",
                "--rm",
                "--interactive",
                *mounts,
                "--tmpfs",
                "/bundle",
                CONFIGURATION_IMAGE,
                "sh",
                "-ec",
                "tar -xf - -C /bundle; "
                f"for category in {' '.join(_CONFIG_CATEGORIES)}; do "
                'cp -a "/bundle/$category/." "/config/$category/"; done',
            ),
            input_bytes=configuration_archive(
                scientific=self._scientific,
                science_denial=os.getenv("GALADRIL_E2E_SCIENTIFIC_SCENARIO")
                == "denial",
                model_runtime=os.getenv("GALADRIL_E2E_MODEL_RUNTIME") == "1",
                streaming=any(
                    service in self._images
                    for service in ("vision_postgres_admin", "intake")
                ),
                scribe_plugins=self._scribe_plugins,
                qualification=self._qualification_key is not None,
                synthetic_legal=self._synthetic_legal,
                approved_catalog=self._approved_catalog,
            ),
        )

    async def run_compose(
        self, operation: _ProxyOperation, *, override: Path | None = None
    ) -> str:
        """Run the isolated proxy startup fixture's fixed Compose operations.

        Startup and port discovery require the fixture's loopback-only file.
        Logs always use the project's base configuration and tolerate failure.

        Raises:
            ValueError: The operation or override violates the fixture contract.
            OSError: The fixture override could not be opened.
            CommandFailure: Startup or port discovery failed.
        """
        try:
            arguments = _PROXY_COMPOSE_COMMANDS[operation]
        except KeyError:
            raise ValueError("Unsupported proxy Compose operation") from None

        options: tuple[str, ...] = ()
        if operation == "logs":
            if override is not None:
                raise ValueError(
                    "Proxy diagnostics use only the base configuration"
                )
        else:
            if override is None or not override.is_file():
                raise ValueError("A local loopback port override is required")
            with override.open("rb") as source:
                candidate = source.read(len(_PROXY_PORT_OVERRIDE) + 1)
            if candidate != _PROXY_PORT_OVERRIDE:
                raise ValueError("Unexpected proxy port override")
            options = ("--file", str(override))

        return await _run(
            (*self._command, *options, *arguments),
            environment=self._environment,
            check=operation != "logs",
        )

    async def assert_proxy_configuration(self) -> None:
        """Verify the prepared proxy volumes are readable with read-only mounts."""
        mounts = tuple(
            argument
            for category in _PROXY_CONFIGURATION_MOUNTS
            for argument in (
                "--volume",
                f"{self._config_volume}-{category}:/config/{category}:ro",
            )
        )
        await _run(
            (
                "docker",
                "run",
                "--rm",
                *mounts,
                CONFIGURATION_IMAGE,
                "sh",
                "-ec",
                _PROXY_CONFIGURATION_PROBE,
            )
        )

    async def start_core(self) -> None:
        """Starts the control plane and the selected scenario entry points."""
        if os.getenv("GALADRIL_E2E_MODEL_RUNTIME") == "1":
            await self._start_model_peer()
        print("E2E stage: starting Registry and SpiceDB", flush=True)
        await _run(
            (
                *self._command,
                "up",
                "--detach",
                "--wait",
                "registry",
                "spicedb",
            ),
            environment=self._environment,
            timeout_seconds=1200.0,
        )
        if "intake" in self._images:
            # The Camel workload has no topic administration responsibility.
            await _run(
                (*self._command, "up", "--detach", "--wait", "redpanda"),
                environment=self._environment,
                timeout_seconds=1200.0,
            )
            await self._create_cpu_topics(("s3-notification",), 1)
        services = ("gateway", "hydra", "kratos", "studio") + tuple(
            service
            for service in ("intake", "scribe")
            if service in self._images
        )
        print(f"E2E stage: starting {', '.join(services)}", flush=True)
        await _run(
            (
                *self._command,
                "up",
                "--detach",
                "--wait",
                *services,
            ),
            environment=self._environment,
            timeout_seconds=1200.0,
        )

    async def restart_control_plane(
        self, binding: Mapping[str, object]
    ) -> None:
        """Provision one synthetic workload in isolated volumes, then restart services."""
        operator = self._config_volume + "-operator"
        workload = self._config_volume + "-workload"
        origin = "https://collector.example.invalid"
        deployment = {
            "version": 1,
            "services": [{"url": origin, "key_slot": 0, "binding": binding}],
        }
        await _run(
            (
                "docker",
                "run",
                "--rm",
                "--interactive",
                "--network=none",
                "--volume",
                f"{operator}:/operator",
                "--volume",
                f"{workload}:/workload",
                CONFIGURATION_IMAGE,
                "sh",
                "-ec",
                "mkdir -p /operator/0 /workload/0; "
                "cat >/operator/extension-services.json; "
                "head -c 36 /dev/urandom | base64 >/operator/0/service-key; "
                "head -c 36 /dev/urandom | base64 >/workload/0/credential-key; "
                "chmod 0444 /operator/*.json /operator/0/* /workload/0/*",
            ),
            input_bytes=json.dumps(deployment).encode(),
        )
        gateway = {
            "environment": {
                "EXTENSION_SERVICES_FILE": "/run/galadril-extension-services/extension-services.json",
                "EXTENSION_SERVICE_ORIGIN_0": origin,
            },
            "volumes": [
                "operator:/run/galadril-extension-services:ro",
                "operator:/run/galadril-extension-keys:ro",
                "workload:/run/galadril-credential-keys:ro",
            ],
        }
        override = {
            "services": {"gateway": gateway},
            "volumes": {
                "operator": {"external": True, "name": operator},
                "workload": {"external": True, "name": workload},
            },
        }
        await _run(
            (*self._command, "restart", "--no-deps", "registry"),
            environment=self._environment,
        )
        await _run(
            (
                *self._command,
                "--file",
                "-",
                "up",
                "--detach",
                "--force-recreate",
                "--no-deps",
                "--wait",
                "gateway",
            ),
            environment=self._environment,
            input_bytes=json.dumps(override).encode(),
        )

    async def verify_credential_channel(
        self, context: Mapping[str, object]
    ) -> None:
        """Exercise the private listener without exposing the key to Studio or the host."""
        proxy = await _run(
            (*self._command, "ps", "--no-trunc", "--quiet", "api-proxy"),
            environment=self._environment,
        )
        (container_id,) = (
            line
            for line in proxy.splitlines()
            if len(line) == 64
            and all(char in "0123456789abcdef" for char in line)
        )
        script = runfile("tests/e2e/credential_probe.cjs").read_text()
        await _run(
            (
                "docker",
                "run",
                "--rm",
                "--interactive",
                "--read-only",
                "--network",
                f"container:{container_id}",
                "--volume",
                f"{self._config_volume}-workload:/run/workload:ro",
                "--entrypoint",
                "/nodejs/bin/node",
                "local/galadril-studio:e2e",
                "-e",
                script,
            ),
            input_bytes=json.dumps(context).encode(),
            timeout_seconds=60,
        )

    async def public_versions(self) -> list[str]:
        """Read only the public catalog of the isolated, single-trial Scribe service."""
        if not isinstance(self._qualification_key, Path):
            raise ValueError("A live private stack is required")
        with TemporaryDirectory() as directory:
            target = Path(directory) / "versions.jsonl"
            await _run(
                (
                    *self._command,
                    "cp",
                    "scribe:/tmp/qualification-versions.jsonl",
                    str(target),
                ),
                environment=self._environment,
                timeout_seconds=15,
            )
            if (
                target.is_symlink()
                or not target.is_file()
                or target.stat().st_size > 256 * 1024
            ):
                raise ValueError("Invalid consultation catalog")
            return (
                await asyncio.to_thread(target.read_text, encoding="utf-8")
            ).splitlines()

    async def research_receipts(self) -> tuple[set[str], dict[str, str]]:
        """Read only anonymous passage receipts and digest pairs from this disposable stack."""
        if not isinstance(self._qualification_key, Path):
            raise ValueError("A live private stack is required")
        (container,) = await self.cpu_vision_container_ids(("scribe",))
        logs = await _run(
            ("docker", "logs", "--tail", "2000", container),
            check=True,
            timeout_seconds=5,
        )
        delivered: set[str] = set()
        sources: dict[str, str] = {}
        for line in logs.splitlines():
            if len(line) > 2048 or "scribe.context." not in line:
                continue
            try:
                row = _JSON.validate_json(line)
            except ValidationError:
                continue
            if not isinstance(row, dict):
                continue
            receipt = row.get("receipt")
            if not isinstance(receipt, str) or not re.fullmatch(
                "[a-f0-9]{64}", receipt
            ):
                continue
            if row.get("event") == "scribe.context.delivery":
                delivered.add(receipt)
            elif row.get("event") == "scribe.context.authority":
                source = row.get("source")
                if isinstance(source, str) and re.fullmatch(
                    "[a-f0-9]{64}", source
                ):
                    sources[receipt] = source
        return delivered, sources

    async def inference_resources(self) -> dict[str, dict[str, str]]:
        """Report per-service Docker samples at the measurement boundary, without identifiers."""
        if self._qualification_key is None:
            raise ValueError("A fixture cannot report local resources")
        services = ("scribe", "gateway", "registry")
        containers = await self.cpu_vision_container_ids(services)
        results: dict[str, dict[str, str]] = {}
        for service, container in zip(services, containers, strict=True):
            raw = await _run(
                (
                    "docker",
                    "stats",
                    "--no-stream",
                    "--format",
                    "{{.CPUPerc}}|{{.MemUsage}}|{{.PIDs}}",
                    container,
                ),
                timeout_seconds=15,
            )
            cpu, memory, tasks = raw.strip().split("|")
            if (
                not cpu.endswith("%")
                or "/" not in memory
                or not tasks.isdecimal()
            ):
                raise ValueError("Missing runtime resource counters")
            results[service] = {"cpu": cpu, "memory": memory, "tasks": tasks}
        return results

    async def identity_request(
        self, url: str, body: Mapping[str, object] | None, method: str
    ) -> Mapping[str, object]:
        """Calls loopback identity APIs without publishing administrative ports."""
        script = "const fs=require('node:fs');const x=JSON.parse(fs.readFileSync(0,'utf8'));fetch(x.url,{method:x.method,headers:{'content-type':'application/json'},body:x.body===null?undefined:JSON.stringify(x.body)}).then(async r=>{if(!r.ok)throw Error('Identity request failed '+r.status);console.log((await r.text())||'{}')}).catch(()=>process.exit(1))"
        output = await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                "studio",
                "/nodejs/bin/node",
                "-e",
                script,
            ),
            environment=self._environment,
            input_bytes=json.dumps(
                {"url": url, "body": body, "method": method}
            ).encode(),
        )
        return require_mapping(_JSON.validate_json(output), "identity response")

    async def review_request(
        self, phase: str, body: Mapping[str, object]
    ) -> Mapping[str, object]:
        """Send a review under the same numeric representation as Vision.

        Gateway authenticates the complete proposal. With arbitrary precision
        numbers, an equivalent exponent spelling can invalidate its receipt.
        Keep even the non-projected fields in the worker's wire format.
        """
        encoded = orjson.dumps(dict(body))
        if len(encoded) > 160 * 1024:
            raise ValueError("Oversized review request")
        return await self._send_worker_request(
            phase, encoded, inspect_denial=True
        )

    async def _review_stage(self, occurrence: str) -> str:
        """Observe one bounded export. Missing telemetry never implies permission."""

        def inspect(path: Path) -> str:
            with path.open("rb") as stream:
                raw = stream.read(4 * 1024 * 1024 + 1)
            if len(raw) > 4 * 1024 * 1024 or not raw.endswith(b"\n"):
                return "unknown"
            return (
                _gateway_occurrence(io.StringIO(raw.decode()), occurrence)
                or "unknown"
            )

        try:
            async with asyncio.timeout(15):
                await asyncio.sleep(6.0)
                with TemporaryDirectory() as temporary:
                    path = Path(temporary) / "otlp.jsonl"
                    if await self._copy_collector_log(path, checked=True):
                        return await asyncio.to_thread(inspect, path)
        except (CommandFailure, OSError, ValueError, RecursionError):
            return "unknown"
        return "unknown"

    async def worker_request(
        self,
        phase: str,
        body: Mapping[str, object],
    ) -> Mapping[str, object]:
        """Preserve the existing dispatch and settlement wire format."""
        return await self._send_worker_request(
            phase, json.dumps(body).encode(), inspect_denial=False
        )

    async def _send_worker_request(
        self,
        phase: str,
        encoded: bytes,
        *,
        inspect_denial: bool,
    ) -> Mapping[str, object]:
        """Dispatch on-demand work through Vision's private GOL transport.

        Keep the workload credential in its container and send opaque state
        through stdin. Neither the public listener nor Studio receives it.
        """
        if phase not in {"runtime", "effect"}:
            raise ValueError("Invalid GOL worker operation")
        script = """
import http.client
import os
import re
import sys
from pathlib import Path

key = Path(os.environ["GOL_WORKER_KEY_PATH"]).read_bytes()
client = http.client.HTTPConnection("127.0.0.1", 8082, timeout=35)
client.request("POST", "/internal/gol/" + sys.argv[1], sys.stdin.buffer.read(), {
    "content-type": "application/json",
    "x-galadril-gol-worker-key": key.hex(),
})
response = client.getresponse()
if response.status == 403 and sys.argv[1:] == ["effect", "review"]:
    occurrence = response.getheader("x-galadril-error-occurrence-id") or ""
    if re.fullmatch("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", occurrence):
        sys.stdout.write("denied/" + occurrence)
        sys.exit(0)
if response.status != 200:
    sys.exit(f"GOL worker {sys.argv[1]} returned {response.status}")
sys.stdout.buffer.write(response.read(100_000))
"""
        output = await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                "vision-cpu-causal-worker",
                "/usr/bin/python3.13",
                "-I",
                "-c",
                script,
                phase,
                *(("review",) if inspect_denial else ()),
            ),
            environment=self._environment,
            input_bytes=encoded,
        )
        if (
            inspect_denial
            and phase == "effect"
            and output.startswith("denied/")
        ):
            stage = await self._review_stage(
                output.strip().removeprefix("denied/")
            )
            raise ReviewDenied(stage)
        return require_mapping(_JSON.validate_json(output), "worker response")

    async def authentication_ready(self) -> bool | None:
        """Wait for the public sign-in path as well as private identity services."""
        for url in (
            "http://127.0.0.1:8081/healthz",
            "http://127.0.0.1:4434/health/ready",
            "http://127.0.0.1:4445/health/ready",
        ):
            await self.identity_request(url, None, "GET")
        # Private readiness does not prove that Envoy can reach the Nuxt auth server.
        studio = await self.identity_request(
            "https://127.0.0.1:8080/healthz", None, "GET"
        )
        if studio.get("status") != "ok":
            return None

        # Hydra's admin health bypasses the public proxy and signing key store.
        jwks = await self.identity_request(
            "https://127.0.0.1:8080/.well-known/jwks.json", None, "GET"
        )
        for key in iter_json_objects(jwks.get("keys")):
            kid = key.get("kid")
            if isinstance(kid, str) and kid:
                return True
        return None

    @asynccontextmanager
    async def inspection_outage(
        self, service: Literal["upload-antivirus", "execution"]
    ) -> AsyncGenerator[None, None]:
        """Stop a single mandatory inspection service until the assertion completes."""
        await _run(
            (*self._command, "stop", service),
            environment=self._environment,
        )
        try:
            yield
        finally:
            await _run(
                (
                    *self._command,
                    "up",
                    "--detach",
                    "--no-deps",
                    "--wait",
                    service,
                ),
                environment=self._environment,
            )

    @asynccontextmanager
    async def scanner_outage(self) -> AsyncGenerator[None, None]:
        """Keep ClamAV unavailable during the fail-closed assertion."""
        async with self.inspection_outage("upload-antivirus"):
            yield

    @asynccontextmanager
    async def pause_ingress(self) -> AsyncGenerator[None, None]:
        """Hold the consumer while testing recovery of acknowledged deliveries."""
        await _run(
            (*self._command, "pause", "vision-cpu-ingress"),
            environment=self._environment,
        )
        try:
            yield
        finally:
            await _run(
                (*self._command, "unpause", "vision-cpu-ingress"),
                environment=self._environment,
            )

    async def restart_upload_gateway(self) -> None:
        """Drop all in-memory worker handles after publication."""
        await _run(
            (*self._command, "restart", "--no-deps", "gateway"),
            environment=self._environment,
        )

    async def prepare_vision_database(self) -> None:
        """Apply the same technical PostgreSQL initialization used by Rust roles."""
        if "vision_postgres_admin" not in self._images:
            raise AssertionError(
                "Vision PostgreSQL admin must be declared in Bazel"
            )
        await _run(
            (
                *self._command,
                "run",
                "--rm",
                "--no-deps",
                "--no-TTY",
                "vision-postgres-admin",
            ),
            environment=self._environment,
        )

    @property
    def scientific_volume(self) -> str:
        """Expose the disposable configuration prefix to the science seeder."""
        if not self._scientific:
            raise ValueError("Scientific fixture is disabled")
        return self._config_volume

    async def start_scientific_vision(
        self, revisions: Mapping[str, str]
    ) -> VisionCpuConfiguration:
        """Start isolated Vision workers after both Gateway deployments."""
        if not self._scientific or "intake" not in self._images:
            raise ValueError("Scientific fixture requires Intake")
        mode = VisionCpuMode(
            os.environ.get("GALADRIL_E2E_VISION_CPU_MODE", "rust-local")
        )
        if self._scientific_pins is not None:
            raise ValueError("Science workers already provisioned")
        pins = tuple(sorted(revisions.items()))
        settings = scientific_configuration(dict(pins), mode)
        self._scientific_pins = pins
        await self._create_cpu_topics(
            tuple(f"{tenant}.raw.samples" for tenant in _SCIENCE_TENANTS), 1
        )
        await self.start_streaming_vision_ingress(
            settings.native.ingress, cpu_partitions=4
        )
        await eventually(
            self.streaming_vision_ingress_ready,
            timeout_seconds=VISION_RUNTIME_READY_TIMEOUT_SECONDS,
            description="Science ingress loaded the Registry snapshot",
            abort_on=(AssertionError,),
        )
        generation = await self._start_scientific_workers(settings)
        if mode is VisionCpuMode.LOCAL:
            self._local_generation = generation
        return settings

    async def switch_scientific_to_ray(
        self, revisions: Mapping[str, str]
    ) -> VisionCpuConfiguration:
        """Replace settled Local lanes once while keeping the exact publications.

        Call after the Local batch has committed and before exposing new inputs.
        A failed transition invalidates this generation for further comparison.
        """
        local = self._local_generation
        pins = self._scientific_pins
        if (
            local is None
            or pins is None
            or tuple(sorted(revisions.items())) != pins
        ):
            raise ValueError("Expected the original Local science publications")
        if "vision_native_ray_cpu_fixture" not in self._images:
            raise ValueError("Ray worker image is not provisioned")
        settings = scientific_configuration(dict(pins), VisionCpuMode.RAY)
        self._local_generation = None
        if await self.cpu_vision_container_ids(settings.services) != local:
            raise AssertionError(
                "Science containers changed during Local replay"
            )
        await self.assert_streaming_vision_stable(settings)

        # Remove only the recorded worker containers. Non-forced removal must
        # succeed before rewriting their configuration or admitting Ray.
        ingress, *lanes = local
        await _run(("docker", "stop", "--time", "60", *lanes))
        await _run(("docker", "rm", *lanes))
        current = await self._start_scientific_workers(
            settings, replace_workers=True
        )
        if current[0] != ingress or set(current[1:]).intersection(local):
            raise AssertionError(
                "Unexpected Ray generation or replaced ingress"
            )
        return settings

    async def _start_scientific_workers(
        self, settings: VisionCpuConfiguration, *, replace_workers: bool = False
    ) -> tuple[str, ...]:
        if (journal := settings.ray_journal) is not None:
            await prepare_ray_journal(
                database=journal.database,
                owner=journal.owner,
                password=journal.password,
                schema=runfile(
                    "platform/vision/rust/sql/ray_runtime_journal.sql"
                ).read_bytes(),
            )
        await self._start_cpu_services(
            settings, skip_ingress=True, replace_workers=replace_workers
        )
        await eventually(
            vision_runtime_ready,
            timeout_seconds=VISION_RUNTIME_READY_TIMEOUT_SECONDS,
            description="Science Vision schema and all consumer groups",
        )
        await self.assert_streaming_vision_stable(settings)
        generation = await self.cpu_vision_container_ids(settings.services)
        if len(set(generation)) != len(settings.services):
            raise AssertionError("Ambiguous science container identities")
        for service, identifier in zip(
            settings.services[1:], generation[1:], strict=True
        ):
            image = await _run(
                (
                    "docker",
                    "inspect",
                    "--format",
                    "{{.Config.Image}}",
                    identifier,
                )
            )
            if image.strip() != settings.compose["services"][service]["image"]:
                raise AssertionError("Unexpected Vision science worker image")
        return generation

    async def start_streaming_vision_ingress(
        self,
        ingress: dict[str, JsonValue],
        *,
        cpu_partitions: Literal[1, 4] = 1,
    ) -> None:
        """Start source ingress before the tenant's publication becomes available."""
        await self.prepare_vision_database()
        # Provision CPU partitions before ingress can trigger topic creation.
        # All other lanes retain their original ordering and offset layout.
        cpu: tuple[str, ...] = ("pipeline.commands.cpu.v1",)
        if cpu_partitions != 1:
            await self._create_cpu_topics(cpu, cpu_partitions)
            cpu = ()
        await self._create_cpu_topics(
            (
                "e2e.raw",
                *cpu,
                "pipeline.commands.gpu.v1",
                "pipeline.commands.causal.v1",
                "pipeline.results.v1",
                "pipeline.lineage.v1",
                "pipeline.dead-letter.v1",
            ),
            1,
        )
        await self._install_native_cpu_configuration(
            {"vision-cpu-ingress.json": ingress}
        )
        print("E2E stage: starting Vision ingress", flush=True)
        await _run(
            (*self._command, "up", "--detach", "vision-cpu-ingress"),
            environment=self._environment,
        )

    async def streaming_vision_ingress_ready(self) -> bool | None:
        """Observe the Rust ingress after its first Registry snapshot."""
        await self._assert_cpu_services_stable(("vision-cpu-ingress",), None)
        with TemporaryDirectory() as temporary:
            log_path = Path(temporary) / "otlp.jsonl"
            if await self._copy_collector_log(log_path):
                with log_path.open(encoding="utf-8") as logs:
                    for line in logs:
                        for record in _collector_log_records(line):
                            if _is_vision_ingress_ready(record):
                                return True
        return None

    async def delivery_rejected(self) -> bool | None:
        """Observe only confirmed MAC rejection by the running ingress process."""
        await self._assert_cpu_services_stable(("vision-cpu-ingress",), None)
        with TemporaryDirectory() as temporary:
            log_path = Path(temporary) / "otlp.jsonl"
            if await self._copy_collector_log(log_path):
                with log_path.open(encoding="utf-8") as logs:
                    for line in logs:
                        for record in _collector_log_records(line):
                            if record.get("body") == {
                                "stringValue": "Invalid Intake delivery signature"
                            }:
                                return True
        return None

    async def start_streaming_vision_workers(
        self, settings: VisionCpuConfiguration
    ) -> None:
        """Start workers for the exact published revision without replacing ingress."""
        await self._start_cpu_services(settings, skip_ingress=True)

    async def assert_streaming_vision_stable(
        self, settings: VisionCpuConfiguration
    ) -> None:
        """Verify that ingress and all configured worker lanes remain live."""
        await self.assert_cpu_vision_stable(settings)

    async def start_cpu_vision(self, settings: VisionCpuConfiguration) -> float:
        """Prepare the common schema and start only the selected CPU services."""
        await self.prepare_vision_database()
        topics = ("e2e.raw", "pipeline.results.v1", "pipeline.lineage.v1")
        if settings.cpu_command_topic:
            topics += ("pipeline.commands.cpu.v1",)
        if settings.causal_command_topic:
            topics += ("pipeline.commands.causal.v1",)
        command_topic = ("pipeline.commands.gpu.v1",)
        if settings.command_partitions == 1:
            topics += command_topic
        else:
            await self._create_cpu_topics(
                command_topic, settings.command_partitions
            )
        await self._create_cpu_topics(topics, 1)
        return await self._start_cpu_services(settings, skip_ingress=False)

    async def _start_cpu_services(
        self,
        settings: VisionCpuConfiguration,
        *,
        skip_ingress: bool,
        replace_workers: bool = False,
    ) -> float:
        native = settings.native
        files = {
            "vision-cpu-worker.json": native.worker,
            "vision-cpu-profiles.json": native.profiles,
        }
        if not skip_ingress:
            files["vision-cpu-ingress.json"] = native.ingress
        if native.command_worker is not None:
            files["vision-cpu-command-worker.json"] = native.command_worker
        if native.causal_worker is not None:
            files["vision-cpu-causal-worker.json"] = native.causal_worker
        await self._install_native_cpu_configuration(files)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            compose = deepcopy(settings.compose)
            if settings.ray_journal is not None:
                journal_env = root / "vision-journal.env"
                journal_env.write_text(
                    f"VISION_RAY_JOURNAL_DATABASE_URL={settings.ray_journal.controller_url}\n",
                    encoding="utf-8",
                )
                for service in settings.services:
                    if service != "vision-cpu-ingress":
                        compose["services"][service]["env_file"] = [
                            str(journal_env)
                        ]
            override_path = root / "vision-cpu-compose.json"
            override_path.write_text(json.dumps(compose), encoding="utf-8")
            services = tuple(
                service
                for service in settings.services
                if not skip_ingress or service != "vision-cpu-ingress"
            )
            if settings.cpu_command_topic and not replace_workers:
                services += ("vision-authz-relay",)
            started = monotonic()
            await _run(
                (
                    *self._command,
                    "--file",
                    str(override_path),
                    "up",
                    "--detach",
                    *(("--no-deps",) if replace_workers else ()),
                    *services,
                ),
                environment=self._environment,
            )
        return started

    async def _create_cpu_topics(
        self, topics: tuple[str, ...], partitions: int
    ) -> None:
        await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                "redpanda",
                "rpk",
                "topic",
                "create",
                *topics,
                "--if-not-exists",
                "--partitions",
                str(partitions),
                "--replicas",
                "1",
            ),
            environment=self._environment,
        )

    async def _install_native_cpu_configuration(
        self, files: dict[str, dict[str, JsonValue]]
    ) -> None:
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w") as archive:
            for name, value in files.items():
                content = json.dumps(value).encode("utf-8")
                entry = tarfile.TarInfo(name)
                entry.size = len(content)
                entry.mode = 0o644
                archive.addfile(entry, io.BytesIO(content))

        await _run(
            (
                "docker",
                "run",
                "--rm",
                "--interactive",
                "--volume",
                f"{self._config_volume}-application:/application",
                CONFIGURATION_IMAGE,
                "tar",
                "-xf",
                "-",
                "-C",
                "/application",
            ),
            input_bytes=output.getvalue(),
        )

    async def cpu_vision_container_ids(
        self, services: tuple[str, ...] = VISION_CPU_SERVICES
    ) -> tuple[str, ...]:
        """Resolve each exact container ID owned by the selected CPU fixture."""
        containers: list[str] = []
        for service in services:
            result = await _run(
                (*self._command, "ps", "--all", "--quiet", service),
                environment=self._environment,
            )
            identifier = result.strip()
            if not 12 <= len(identifier) <= 64 or not all(
                character in "0123456789abcdef" for character in identifier
            ):
                raise ValueError(
                    f"Expected one isolated CPU container for {service}"
                )
            containers.append(identifier)
        return tuple(containers)

    async def assert_cpu_vision_stable(
        self, settings: VisionCpuConfiguration | None = None
    ) -> None:
        """Verify exact cgroup limits and reject hidden Vision restarts."""
        services = (
            VISION_CPU_SERVICES if settings is None else settings.services
        )
        await self._assert_cpu_services_stable(services, settings)

    async def _assert_cpu_services_stable(
        self, services: tuple[str, ...], settings: VisionCpuConfiguration | None
    ) -> None:
        containers = await self.cpu_vision_container_ids(services)
        for service, container in zip(services, containers, strict=True):
            actual = await _run(
                (
                    "docker",
                    "inspect",
                    "--format",
                    "{{.State.Status}} {{.RestartCount}} {{.HostConfig.NanoCpus}} {{.HostConfig.Memory}}",
                    container.strip(),
                ),
            )
            cpus, memory = (
                (3, 4 << 30) if settings is None else settings.limits(service)
            )
            assert actual.strip() == f"running 0 {cpus * 10**9} {memory}", (
                f"Unexpected CPU qualification runtime state for {service}: {actual}"
            )

    async def logs(self) -> str:
        """Returns bounded service state and logs for a failed test."""
        vision_services = (
            *VISION_CPU_SERVICES,
            "vision-cpu-command-worker",
            "vision-cpu-causal-worker",
            "vision-authz-relay",
        )
        state = await _run(
            (*self._command, "ps", "--all"),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        infrastructure_logs = await _run(
            (*self._command, "logs", "--no-color", "--tail", "100"),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        application_logs = await _run(
            (
                *self._command,
                "logs",
                "--no-color",
                "--tail",
                "300",
                "gateway",
                "scribe",
                "registry",
                "intake",
                *vision_services,
            ),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        application_logs += await _run(
            (*self._command, "logs", "--no-color", "--tail", "100", "mcp"),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        pipeline_state = await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                "postgres",
                "psql",
                "--username",
                "postgres",
                "--dbname",
                "galadril_dev",
                "--tuples-only",
                "--command",
                """
                SELECT json_build_object(
                  'executions', COALESCE((
                    SELECT json_agg(row_to_json(execution))
                    FROM (
                      SELECT step, status, COUNT(*) AS count
                      FROM pipeline_executions
                      WHERE tenant_id = 'debug_tenant'
                      GROUP BY step, status
                      ORDER BY step, status
                    ) AS execution
                  ), '[]'::json),
                  'failed_executions', COALESCE((
                    SELECT json_agg(row_to_json(failure))
                    FROM (
                      SELECT step, attempt, error
                      FROM pipeline_executions
                      WHERE tenant_id = 'debug_tenant'
                        AND status = 'failed'
                      ORDER BY updated_at DESC
                      LIMIT 5
                    ) AS failure
                  ), '[]'::json),
                  'entity_count', (
                    SELECT COUNT(*) FROM entity_states
                    WHERE tenant_id = 'debug_tenant'
                  ),
                  'retail_state_count', (
                    SELECT COUNT(*) FROM entity_states
                    WHERE tenant_id = 'debug_tenant'
                      AND state_value->>'label' = 'retail-customer'
                  ),
                  'outbox_count', (
                    SELECT COUNT(*) FROM authz_outbox
                    WHERE tenant_id = 'debug_tenant'
                  ),
                  'outbox_rows', COALESCE((
                    SELECT json_agg(row_to_json(outbox_row))
                    FROM (
                      SELECT id, object_id, attempts, next_retry_at, updated_at
                      FROM authz_outbox
                      WHERE tenant_id = 'debug_tenant'
                      ORDER BY id
                    ) AS outbox_row
                  ), '[]'::json),
                  'maintenance_role', (
                    SELECT json_build_object(
                      'rolbypassrls', rolbypassrls,
                      'can_select', has_table_privilege(
                        'galadril_maintenance', 'authz_outbox', 'SELECT'
                      ),
                      'can_update', has_table_privilege(
                        'galadril_maintenance', 'authz_outbox', 'UPDATE'
                      ),
                      'can_delete', has_table_privilege(
                        'galadril_maintenance', 'authz_outbox', 'DELETE'
                      )
                    )
                    FROM pg_roles
                    WHERE rolname = 'galadril_maintenance'
                  ),
                  'maintenance_sessions', COALESCE((
                    SELECT json_agg(row_to_json(session))
                    FROM (
                      SELECT application_name, state, wait_event_type, wait_event
                      FROM pg_stat_activity
                      WHERE usename = 'galadril_maintenance'
                      ORDER BY pid
                    ) AS session
                  ), '[]'::json)
                );
                """,
            ),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        ray_logs = await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                vision_services[-1],
                "/bin/sh",
                "-c",
                "for file in /tmp/ray/session_latest/logs/worker-*.err "
                "/tmp/ray/session_latest/logs/worker-*.out "
                "/tmp/ray/session_latest/logs/raylet.err; do "
                'if [ -f "$file" ]; then '
                "printf '\\n==> %s <==\\n' \"$file\"; "
                'tail -n 120 "$file"; fi; done',
            ),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        consumer_offsets = await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                "redpanda",
                "rpk",
                "group",
                "describe",
                "galadril-e2e",
                "galadril-e2e-ingress",
                "galadril-e2e-cpu",
                "galadril-e2e-gpu",
                "galadril-e2e-causal",
            ),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        collector_logs = await _run(
            (
                *self._command,
                "logs",
                "--no-color",
                "--tail",
                "12000",
                "otel-collector",
            ),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        infrastructure_logs += "\n".join(collector_logs.splitlines()[-1000:])
        failure_events = await self.pipeline_failure_events()
        return (
            f"\nVision durable pipeline state:\n{pipeline_state}"
            f"\nPipeline failure events:\n{json.dumps(failure_events, indent=2)}"
            f"\nDocker Compose state:\n{state}"
            f"\nDocker Compose infrastructure logs:\n{infrastructure_logs}"
            f"\nDocker Compose application logs:\n{application_logs}"
            f"\nVision Ray worker logs:\n{ray_logs}"
            f"\nIntake and Vision consumer offsets:\n{consumer_offsets}"
        )

    async def _read_intake_metrics[T](
        self, parse: Callable[[Iterable[str], str], T]
    ) -> T:
        engine = os.environ["GALADRIL_E2E_INTAKE"]

        async def measured() -> T | None:
            with TemporaryDirectory() as temporary:
                path = Path(temporary) / "metrics.jsonl"
                if not await self._copy_collector_log(path, intake=True):
                    return None

                def snapshot() -> T:
                    with path.open(encoding="utf-8") as lines:
                        return parse(lines, engine)

                return await asyncio.to_thread(snapshot)

        return await eventually(
            measured,
            timeout_seconds=60.0,
            description="Intake OTLP metrics",
        )

    async def intake_checkpoint(self) -> IntakeCheckpoint:
        """Save the current operation counts before inducing a failure."""
        return await self._read_intake_metrics(IntakeCheckpoint.capture)

    async def require_intake_metrics(
        self,
        signal: Signal | None = None,
        *,
        checkpoint: IntakeCheckpoint | None = None,
    ) -> None:
        """Wait for validated Intake samples from the real OTLP Collector."""

        def measured(lines: Iterable[str], engine: str) -> bool:
            required = {signal} if signal else expected_signals()
            observed = intake_signals(
                lines,
                engine,
                checkpoint.since if checkpoint else 0,
                baseline=checkpoint.counts if checkpoint else None,
            )
            if missing := required - observed:
                raise AssertionError(
                    f"Missing Intake metrics {sorted(missing)}"
                )
            return True

        await self._read_intake_metrics(measured)

    async def _copy_collector_log(
        self, log_path: Path, *, intake: bool = False, checked: bool = False
    ) -> bool:
        stream = "intake" if intake else "logs"
        await _run(
            (
                *self._command,
                "cp",
                f"otel-collector:/tmp/galadril-e2e-{stream}.jsonl",
                str(log_path),
            ),
            environment=self._environment,
            check=checked,
            timeout_seconds=90.0,
        )
        return log_path.is_file()

    async def pipeline_failure_events(self) -> list[PipelineFailureEvent]:
        """Reads the bounded Collector file for correlated pipeline events."""
        events, _ = await self._failure_snapshot(None)
        return events

    async def resolution_denial(self, failure: Failure) -> str | None:
        """Join this one-row refusal to its worker span and terminal trace."""
        self._trial_failure = failure
        events, decision = await self._failure_snapshot(failure)
        return decision if resolution_trace_matches(events, failure) else None

    async def trial_denial(self, failure: Failure) -> str | None:
        """Track the terminal row and return its current Gateway evidence."""
        self._trial_failure = failure
        _, decision = await self._failure_snapshot(failure)
        return decision

    async def _failure_snapshot(
        self, failure: Failure | None
    ) -> tuple[list[PipelineFailureEvent], str | None]:
        """Read events and any correlated decision from the same frozen copy."""
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "otlp.jsonl"
            if not await self._copy_collector_log(path):
                return [], None

            def read() -> tuple[list[PipelineFailureEvent], str | None]:
                with path.open(encoding="utf-8") as logs:
                    events = _pipeline_failure_events(logs)
                    if failure is None:
                        if self._scientific:
                            denials = {
                                e["occurrence_id"]
                                for e in events
                                if e["event"] == EVENT_GOL_WORKER_FAILED
                                and e["code"] == ErrorCode.ACCESS_DENIED
                            }
                            if len(denials) == 1:
                                logs.seek(0)
                                return events, _gateway_occurrence(
                                    logs, denials.pop()
                                )
                        return events, None
                    logs.seek(0)
                    return events, _trial_denial(logs, failure)

            return await asyncio.to_thread(read)

    async def set_intake_running(self, *, running: bool) -> None:
        """Interrupt or resume only the fixture consumer, preserving offsets."""
        await _run(
            (*self._command, "start" if running else "stop", "intake"),
            environment=self._environment,
            timeout_seconds=60.0,
        )
        state = await self.intake_process_state()
        if state.get("status") != ("running" if running else "exited"):
            raise AssertionError(
                "Unexpected Intake state after lifecycle change"
            )

    async def intake_process_state(self) -> dict[str, object]:
        """Reads this project's Intake process state and restart evidence."""
        identifier = await _run(
            (*self._command, "ps", "--all", "--quiet", "intake"),
            environment=self._environment,
            timeout_seconds=10.0,
        )
        if not identifier.strip():
            return {}
        output = await _run(
            (
                "docker",
                "inspect",
                "--format",
                "{{.State.Status}} {{.State.ExitCode}} {{.RestartCount}} {{.State.OOMKilled}}",
                identifier.strip(),
            ),
            timeout_seconds=10.0,
        )
        status, code, restarts, oom = output.split()
        return {
            "status": status
            if status
            in {
                "created",
                "running",
                "paused",
                "restarting",
                "removing",
                "exited",
                "dead",
            }
            else "unknown",
            "exit_code": int(code),
            "restart_count": int(restarts),
            "oom_killed": oom == "true",
        }

    async def intake_group_state(self) -> dict[str, int]:
        """Reads this project's Intake notification partition and committed offset."""
        output = await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                "redpanda",
                "rpk",
                "group",
                "describe",
                _INTAKE_GROUP,
                "--format",
                "json",
            ),
            environment=self._environment,
            timeout_seconds=10.0,
        )
        return intake_group_progress(output)

    async def _intake_error_stages(self) -> dict[str, int]:
        async with asyncio.timeout(10.0):
            checkpoint = await self.intake_checkpoint()
            return checkpoint.failure_stages()

    async def intake_smoke_diagnostics(self) -> dict[str, object]:
        """Returns a bounded Intake failure summary for the one-record smoke."""
        keys = ("consumer", "container", "error_stages")
        values = await asyncio.gather(
            self.intake_group_state(),
            self.intake_process_state(),
            self._intake_error_stages(),
            return_exceptions=True,
        )
        return {
            key: value
            for key, value in zip(keys, values, strict=True)
            if not isinstance(value, BaseException)
        }

    async def _postgres_diagnostics(self, filename: str) -> object:
        """Reads bounded summaries without serializing SQL text or parameters."""
        statement = (
            (
                SCIENCE_EXECUTION_PROGRESS
                if self._scientific
                else _PIPELINE_EXECUTION_PROGRESS
            )
            if filename == "pipeline"
            else _RESOLUTION_OCCURRENCE
            if filename == "resolution"
            else runfile(f"database/diagnostics/{filename}.sql").read_text(
                encoding="utf-8"
            )
        )
        if filename == "statements":
            query = statement.rstrip().removesuffix(";")
            statement = (
                "SELECT coalesce(json_agg(ranked ORDER BY total_rank), '[]'::json) "
                f"FROM (\n{query}\n) AS ranked"
            )
        output = await _run(
            (
                *self._command,
                "exec",
                "--no-TTY",
                "postgres",
                "psql",
                "--username=postgres",
                "--dbname=galadril_dev",
                "--no-psqlrc",
                "--no-align",
                "--tuples-only",
                "--set=ON_ERROR_STOP=1",
                "--command",
                statement,
            ),
            environment=self._environment,
            timeout_seconds=10.0,
        )
        return _JSON.validate_json(output)

    async def _resolution_evidence(self) -> str:
        """Take one delayed diagnostic copy after failure, never replay work."""
        async with asyncio.timeout(10.0):
            occurrence = await self._postgres_diagnostics("resolution")
            if not isinstance(occurrence, str) or not re.fullmatch(
                "[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", occurrence
            ):
                return "ledger_missing"
            # Allow the Rust log processor (5 s) and collector (1 s) to flush.
            await asyncio.sleep(6.0)
            with TemporaryDirectory() as temporary:
                path = Path(temporary) / "otlp.jsonl"
                try:
                    copied = await self._copy_collector_log(path, checked=True)
                except CommandFailure:
                    return "collector_missing"
                if not copied:
                    return "collector_missing"
                return await asyncio.to_thread(
                    _resolution_snapshot, path, occurrence
                )

    async def failure_artifact(self) -> dict[str, object]:
        """Collects operational failure identifiers and bounded SQL data before teardown."""
        keys = ("postgres", "dominant_statements", "pipeline")
        evidence, snapshot, statements, pipeline = await asyncio.gather(
            self._failure_snapshot(self._trial_failure),
            self._postgres_diagnostics("snapshot"),
            self._postgres_diagnostics("statements"),
            self._postgres_diagnostics("pipeline"),
            return_exceptions=True,
        )
        values: tuple[object, ...] = (snapshot, statements, pipeline)
        artifact = {
            key: value
            for key, value in zip(keys, values, strict=True)
            if not isinstance(value, BaseException)
        }
        if not isinstance(evidence, BaseException):
            events, decision = evidence
            artifact["failure_events"] = events
            if decision is not None:
                artifact["trial_decision"] = decision
        if not self._scientific and is_json_object(pipeline):
            failed = [
                row.get("count")
                for row in iter_json_objects(pipeline.get("executions"))
                if row.get("step") == "resolve"
                and row.get("status") == "failed"
            ]
            if failed:
                summary = "ambiguous_ledger"
                if (
                    len(failed) == 1
                    and type(failed[0]) is int
                    and failed[0] == 1
                ):
                    try:
                        summary = await self._resolution_evidence()
                    except Exception:
                        # Diagnostics must not replace the original failure.
                        summary = "probe_failed"
                artifact["resolution_evidence"] = summary
        return artifact

    async def close(self) -> None:
        """Removes containers, networks, and volumes created by this test."""
        await _run(
            (
                *self._command,
                "down",
                "--timeout",
                "5",
                "--volumes",
                "--remove-orphans",
            ),
            environment=self._environment,
            check=False,
            timeout_seconds=90.0,
        )
        await _run(
            (
                "docker",
                "volume",
                "rm",
                "--force",
                *(
                    f"{self._config_volume}-{category}"
                    for category in (
                        *_CONFIG_CATEGORIES,
                        *_MODEL_VOLUMES,
                        *(_SCIENCE_VOLUMES if self._scientific else ()),
                        "operator",
                        "workload",
                    )
                ),
            ),
            check=False,
            timeout_seconds=90.0,
        )


@asynccontextmanager
async def pipeline_environment(
    *,
    scientific_seed: ScientificSeed | None = None,
    scribe_plugins: tuple[str, ...] = (),
    approved_catalog: bytes | None = None,
    qualification_key: Path | Literal["lexical"] | None = None,
    synthetic_legal: bool = False,
) -> AsyncGenerator[ComposeEnvironment, None]:
    """Yields one environment and emits diagnostics before teardown."""
    environment = ComposeEnvironment(
        scribe_plugins=scribe_plugins,
        approved_catalog=approved_catalog,
        qualification_key=qualification_key,
        synthetic_legal=synthetic_legal,
    )
    if (scientific_seed is not None) != (
        os.getenv("GALADRIL_E2E_SCIENTIFIC") == "1"
    ):
        raise ValueError(
            "Scientific fixture requires an isolated policy seeder"
        )
    output = os.environ.get("TEST_UNDECLARED_OUTPUTS_DIR")
    primary_error: BaseException | None = None
    phases: dict[str, float] = {}
    started = monotonic()
    try:
        for name, run in (
            ("load_images", environment.load_images),
            ("prepare_configuration", environment.prepare_configuration),
            ("start_core", environment.start_core),
        ):
            phase_started = monotonic()
            try:
                await run()
                if (
                    name == "prepare_configuration"
                    and scientific_seed is not None
                ):
                    await scientific_seed(environment.scientific_volume)
            finally:
                phases[name] = monotonic() - phase_started
        phase_started = monotonic()
        try:
            yield environment
        finally:
            phases["scenario"] = monotonic() - phase_started
            if isinstance(qualification_key, Path):
                with suppress(Exception):
                    (container,) = await environment.cpu_vision_container_ids(
                        ("scribe",)
                    )
                    logs = await _run(
                        ("docker", "logs", "--tail", "350", container),
                        check=False,
                        timeout_seconds=5,
                    )
                    for sample in context_samples(logs):
                        print(f"E2E stage: ctx {sample}", flush=True)
    except BaseException as error:
        primary_error = error
        if output:
            error.add_note(
                "Structured diagnostics are available in integration-performance.json"
            )
        else:
            try:
                diagnostics = await environment.logs()
            except Exception as diagnostic_error:
                error.add_note(
                    f"Unable to collect Docker Compose diagnostics: {diagnostic_error}"
                )
            else:
                error.add_note(diagnostics)
        raise
    finally:
        if output:
            failure_artifact: dict[str, object] = {}
            if primary_error is not None:
                try:
                    failure_artifact = await environment.failure_artifact()
                except Exception:
                    print("Unable to collect incident diagnostics", flush=True)
            try:
                (Path(output) / "integration-performance.json").write_text(
                    json.dumps(
                        {
                            "schema_version": 1,
                            "outcome": "failed"
                            if primary_error is not None
                            else "passed",
                            "phases_seconds": phases,
                            "elapsed_seconds": sum(phases.values()),
                            "wall_seconds_before_teardown": monotonic()
                            - started,
                            "diagnostics": failure_artifact,
                        },
                        sort_keys=True,
                    )
                    + "\n",
                    encoding="utf-8",
                )
            except OSError:
                print(
                    "Unable to publish integration performance diagnostics",
                    flush=True,
                )
        try:
            await environment.close()
        except Exception as cleanup_error:
            if primary_error is None:
                raise
            primary_error.add_note(
                "Unable to clean up Docker Compose environment: "
                f"{cleanup_error}"
            )
