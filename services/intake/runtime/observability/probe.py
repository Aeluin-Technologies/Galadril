"""Verify live Intake signals via Grafana on the private OCI test network."""

import base64
import math
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Literal
from urllib.parse import urlencode

from pydantic import AliasChoices, BaseModel, Field, ValidationError

_ENGINE = "galadril_intake_engine"
_OPERATION = "galadril_intake_operation"
_OPERATION_COUNT = "galadril_intake_operation_duration_seconds_count"
_OUTCOME = "galadril_intake_outcome"
_FAMILY = "galadril_intake_family"
_STATE = "galadril_intake_state"
_EVENT = "galadril_intake_event"
_SNAPSHOTS = {"industrial", "edge", "earth", "transport", "finance", "plugin"}
_LABELS = {
    "__name__",
    "job",
    "instance",
    "le",
    "service_name",
    "service_version",
    "service_instance_id",
    "deployment_environment_name",
    "telemetry_sdk_language",
    "telemetry_sdk_name",
    "telemetry_sdk_version",
    "otel_scope_name",
    "otel_scope_version",
    "otel_scope_schema_url",
    _ENGINE,
    _OPERATION,
    _OUTCOME,
}
_TRACE = "11" * 16
_INGEST = "galadril.intake.observation.ingest"
_PROCESS = "kafka.message.process"
_OBJECT = "intake.process_object"
_INSTRUMENTS = (
    "galadril_intake_(operation|route)_duration_seconds_(bucket|sum|count)"
    "|galadril_intake_heap_(used|committed)_bytes"
    "|messaging_process_(count_total|duration_seconds_(bucket|sum|count))"
    "|target_info|otel_scope_info"
)
_CONNECTORS = (
    "galadril_intake_connector_(duration_seconds_(bucket|sum|count)"
    "|routes|events_total)|galadril_intake_heap_(used|committed)_bytes"
    "|target_info|otel_scope_info"
)


class _Target(BaseModel):
    expr: str = ""
    refId: str
    datasource: dict[str, str] | None = None


class _Panel(BaseModel):
    id: int
    datasource: dict[str, str] | None = None
    targets: tuple[_Target, ...] = ()


class _Dashboard(BaseModel):
    uid: Literal["galadril-intake"]
    panels: tuple[_Panel, ...]


class _Provisioned(BaseModel):
    dashboard: _Dashboard


class MetricSample(BaseModel):
    """One instant vector element from Mimir."""

    metric: dict[str, str]
    value: tuple[float, float]


class _Vector(BaseModel):
    resultType: Literal["vector"]
    result: tuple[MetricSample, ...]


class _Response(BaseModel):
    status: Literal["success"]
    data: _Vector


class _Stream(BaseModel):
    values: tuple[tuple[str, str], ...]


class _Streams(BaseModel):
    resultType: Literal["streams"]
    result: tuple[_Stream, ...]


class _Logs(BaseModel):
    status: Literal["success"]
    data: _Streams


class TraceSpan(BaseModel):
    """Parentage of one span returned by Tempo."""

    name: str
    spanId: str
    parentSpanId: str = ""
    traceId: str


class _Scope(BaseModel):
    spans: tuple[TraceSpan, ...]


class _Attribute(BaseModel):
    key: str
    value: dict[str, object]


class _Resource(BaseModel):
    attributes: tuple[_Attribute, ...]


class _Batch(BaseModel):
    scopeSpans: tuple[_Scope, ...]
    resource: _Resource


class _Trace(BaseModel):
    batches: tuple[_Batch, ...] = Field(
        validation_alias=AliasChoices("batches", "resourceSpans")
    )


class TraceHit(BaseModel):
    """Validated trace identity and root name."""

    traceID: str = Field(pattern=r"^[a-fA-F0-9]{1,32}$")
    rootTraceName: str = ""


class SearchResult(BaseModel):
    """Bounded search result for a single isolated fixture."""

    traces: tuple[TraceHit, ...] = ()


def _get(path: str) -> bytes:
    # Feed the ephemeral Basic auth credential to curl over stdin. Keep
    # credentials and raw bodies out of both process arguments and failures.
    password = os.environ["GF_SECURITY_ADMIN_PASSWORD"]
    reply = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            sys.argv[1],
            "curl",
            "--noproxy",
            "*",
            "--max-time",
            "4",
            "--max-filesize",
            "4194304",
            "-s",
            "--write-out",
            "%{response_code}",
            "--config",
            "-",
            "-H",
            "Accept: application/json",
            f"http://grafana:3000/api/{path}",
        ],
        input=f'user = "admin:{password}"\n'.encode(),
        stdout=subprocess.PIPE,
        timeout=8,
        check=True,
    )
    body, status = reply.stdout[:-3], int(reply.stdout[-3:])
    if status != 200:
        route = path.partition("?")[0].partition("/traces/")[0]
        raise TimeoutError(f"Grafana {route} returned HTTP {status}")
    check_body(body)
    return body


def check_body(body: bytes) -> None:
    """Reject sensitive canaries before parsing any Grafana response."""
    if b"retired.txt" in body:
        raise SystemExit("Object path in telemetry")
    if b"must-not-reach-tempo" in body:
        raise SystemExit("Private header in telemetry")
    if any(
        marker in body
        for marker in (
            b"private-source-",
            b"private-feed-canary",
            b"x-acquisition-proof",
            b"lab/raw/default/",
            b"delegation-",
            b"original-",
            b"renewed-",
            b"item-0-a,alpha",
        )
    ):
        raise SystemExit("Private acquisition input in telemetry")


def _query(expression: str) -> tuple[MetricSample, ...]:
    params = urlencode({"query": expression.replace("$__rate_interval", "2m")})
    data = _get(f"datasources/proxy/uid/mimir/api/v1/query?{params}")
    return _Response.model_validate_json(data).data.result


def _check_panels(
    engine: str, *, acquire: bool = False, admitted: bool = False
) -> None:
    data = _get("dashboards/uid/galadril-intake")
    dashboard = _Provisioned.model_validate_json(data).dashboard
    messaging = {13, 16}
    # A missing object cannot issue permits or produce frames. An isolated
    # acquisition worker cannot produce any Bronze messaging or route data.
    idle = {13, 16, 25} if acquire else {30, 31, 32, 33, 36}
    required = (
        {40, 41, 42, 43, 45, 46, 47, 48}
        if acquire
        else messaging | {25, 26, 27, 28, 35, 37, 38}
    ) | idle
    if admitted:
        required = {30, 31, 32, 33, 36}
        idle = set[int]()
    for panel in dashboard.panels:
        if panel.id not in required:
            continue
        if not panel.datasource or panel.datasource.get("uid") != "mimir":
            raise SystemExit(f"Wrong datasource on panel {panel.id}")
        expected = {"A", "B"} if panel.id == 37 else {"A"}
        for target in panel.targets:
            if not target.expr or (
                target.datasource and target.datasource.get("uid") != "mimir"
            ):
                raise SystemExit(f"Invalid panel target {panel.id}")
            samples = _query(target.expr)
            if admitted:
                _permit_panel(panel.id, engine, samples)
            if acquire and panel.id in {41, 42, 43, 47}:
                families = {
                    item.metric.get(_FAMILY)
                    for item in samples
                    if item.metric.get(_ENGINE) == engine
                    and math.isfinite(item.value[1])
                    and item.value[1] > 0
                }
                if families != _SNAPSHOTS | {"infrastructure"}:
                    raise TimeoutError(f"missing family on panel {panel.id}")
            if panel.id in idle:
                if samples:
                    raise SystemExit(f"Unexpected data on panel {panel.id}")
                expected.discard(target.refId)
                continue
            if any(
                (panel.id in messaging or sample.metric.get(_ENGINE) == engine)
                and math.isfinite(sample.value[1])
                and (
                    sample.value[1] == 0
                    if panel.id == 40
                    else sample.value[1] > 0
                )
                for sample in samples
            ):
                expected.discard(target.refId)
        if expected:
            raise TimeoutError(f"waiting for panel {panel.id}")
        required.remove(panel.id)
    if required:
        raise SystemExit(f"Missing provisioned panels {sorted(required)}")


def _permit_panel(
    panel: int, engine: str, samples: tuple[MetricSample, ...]
) -> None:
    positive = [
        row.metric
        for row in samples
        if row.metric.get(_ENGINE) == engine
        and math.isfinite(row.value[1])
        and row.value[1] > 0
    ]
    permits = {"read", "reserve", "complete", "reject"}
    if panel in (30, 31) and not permits <= {
        row.get(_OPERATION) for row in positive
    }:
        raise TimeoutError(f"waiting for permit operations on panel {panel}")
    outcomes = {(r.get(_OPERATION), r.get(_OUTCOME)) for r in positive}
    refusals = {("read", "denied"), ("prepare", "rejected")}
    if panel == 32 and not refusals <= outcomes:
        raise TimeoutError("waiting for denied and malformed objects")
    if panel == 33 and ("read", "retry") not in outcomes:
        raise TimeoutError("waiting for unconfirmed permit")


def _series(
    engine: str, *, acquire: bool, replicas: int = 2
) -> tuple[MetricSample, ...]:
    instruments = _CONNECTORS if acquire else _INSTRUMENTS
    allowed = (
        (_LABELS - {_OPERATION}) | {_STATE, _FAMILY, _EVENT}
        if acquire
        else _LABELS
    )
    unexpected = _query(
        '{service_name="galadril-intake",__name__!~"' + instruments + '"}'
    )
    if unexpected:
        raise SystemExit(f"{len(unexpected)} unexpected Intake series")
    samples = _query('{__name__=~"galadril_intake_.+"}')
    instances: set[str] = set()
    for sample in samples:
        labels = sample.metric
        extra = labels.keys() - allowed
        if extra:
            raise SystemExit(f"{len(extra)} unapproved metric labels")
        if (
            labels.get("service_name") != "galadril-intake"
            or labels.get("deployment_environment_name") != "test"
            or not labels.get("service_version")
            or not labels.get("service_instance_id")
            or labels.get("telemetry_sdk_language") != "java"
            or labels.get(_ENGINE) != engine
        ):
            raise SystemExit("Invalid Intake resource or engine")
        instances.add(labels["service_instance_id"])
    if len(instances) > (1 if acquire else replicas):
        raise SystemExit("Excess Intake instances")
    return samples


def admission_counts(
    samples: tuple[MetricSample, ...],
) -> dict[tuple[str, str], float]:
    """Require one cumulative sample per operation and outcome."""
    counts: dict[tuple[str, str], float] = {}
    for row in samples:
        labels = row.metric
        if (
            labels.get("service_instance_id") != "bronze-load"
            or labels["__name__"] != _OPERATION_COUNT
        ):
            continue
        key = labels.get(_OPERATION, ""), labels.get(_OUTCOME, "")
        if not all(key) or key in counts:
            raise SystemExit("Invalid or duplicate admission series")
        counts[key] = row.value[1]
    return counts


def _check_admitted(engine: str) -> None:
    counts = admission_counts(_series(engine, acquire=False, replicas=3))
    expected = {
        ("read", "success"): 42,
        ("read", "retry"): 1,
        ("prepare", "rejected"): 2,
        ("reject", "success"): 2,
        ("complete", "success"): 40,
        ("transfer", "success"): 80,
        ("publish", "success"): 80,
        ("commit", "success"): 44,
    }
    for key, value in expected.items():
        if counts.get(key) != value:
            raise TimeoutError(f"waiting for {value} {key[0]} {key[1]} samples")
    _check_panels(engine, admitted=True)
    # First warm-up group in admission.sh: granted, denied and malformed.
    for trace_id in ("33" * 16, "44" * 16, "55" * 16):
        _check_trace(trace_id)
    query = (
        '{service_name="galadril-intake",deployment_environment_name="test"}'
        ' |= "Intake notification unsettled"'
    )
    params = urlencode({"query": query, "limit": 10})
    data = _get(f"datasources/proxy/uid/loki/loki/api/v1/query_range?{params}")
    logs = _Logs.model_validate_json(data)
    if not any(
        "Intake notification unsettled" in body
        for stream in logs.data.result
        for _, body in stream.values
    ):
        raise TimeoutError("waiting for the unsettled notification in Loki")


def _check_series(engine: str, inspections: int) -> None:
    samples = _series(engine, acquire=False)
    observed = 0.0
    for sample in samples:
        labels = sample.metric
        # The fixture only decodes, inspects a retired object and commits.
        operation = labels.get(_OPERATION)
        allowed = {None, "binding", "notification", "inspect", "commit"}
        if operation not in allowed:
            raise SystemExit("Unexpected operation")
        if labels.get(_OUTCOME) not in {None, "success", "absent"}:
            raise SystemExit("Unexpected outcome")
        if (
            labels["__name__"] == _OPERATION_COUNT
            and operation == "inspect"
            and labels.get(_OUTCOME) == "absent"
        ):
            observed += sample.value[1]
    if observed > inspections:
        raise SystemExit("Duplicated inspection metrics")
    if observed != inspections:
        raise TimeoutError(
            f"received {observed:g} inspections in {len(samples)} series"
        )
    if inspections == 1 and not _query(
        'messaging_process_count_total{service_name="galadril-intake",'
        'telemetry_sdk_language="rust"} > 0'
    ):
        raise TimeoutError("waiting for Rust messaging baseline")


def _check_connectors(engine: str) -> None:
    # Each snapshot driver has one successful lease per revision. The HTTP
    # workload also exercises a probe, redirects, absence and two retries.
    outcomes = {
        ("infrastructure", "success"): 54,
        ("infrastructure", "retry"): 2,
        ("infrastructure", "rejected"): 1,
        ("infrastructure", "absent"): 1,
    }
    events = {
        ("infrastructure", "admitted"): 58,
        ("infrastructure", "delivered"): 53,
        ("infrastructure", "probe"): 1,
        ("infrastructure", "rejected"): 1,
        ("infrastructure", "failed"): 4,
        ("infrastructure", "reconnect"): 1,
        ("infrastructure", "saturated"): 32 + 7 + 32 + 5,
    }
    for family in _SNAPSHOTS:
        outcomes[family, "success"] = 2
        events[family, "admitted"] = 2
        events[family, "delivered"] = 2
    dimensions = {_EVENT, _STATE, _FAMILY, _OUTCOME}
    observed: dict[tuple[str, str], float] = {}
    attempts: dict[tuple[str, str], float] = {}
    states: dict[str, float] = {}
    for sample in _series(engine, acquire=True):
        labels = sample.metric
        value = sample.value[1]
        name = labels["__name__"]
        keys = labels.keys() & dimensions
        if name.startswith("galadril_intake_heap_"):
            if keys:
                raise SystemExit("Unexpected heap dimensions")
            continue
        if name == "galadril_intake_connector_routes":
            if keys != {_STATE} or labels[_STATE] in states:
                raise SystemExit("Invalid or duplicate route state")
            states[labels[_STATE]] = value
            continue
        if name == "galadril_intake_connector_events_total":
            event = labels.get(_FAMILY, ""), labels.get(_EVENT, "")
            if (
                keys != {_FAMILY, _EVENT}
                or event not in events
                or event in observed
            ):
                raise SystemExit("Invalid or duplicate connector event")
            observed[event] = value
            continue
        outcome = labels.get(_FAMILY, ""), labels.get(_OUTCOME, "")
        if keys != {_FAMILY, _OUTCOME} or outcome not in outcomes:
            raise SystemExit("Unexpected connector dimensions")
        if name == "galadril_intake_connector_duration_seconds_count":
            if outcome in attempts:
                raise SystemExit("Duplicate duration series")
            attempts[outcome] = value
    if states != dict.fromkeys(("active", "failed", "pending", "suspended"), 0):
        raise TimeoutError("waiting for route retirement")
    if attempts != outcomes or observed != events:
        delivered = sum(
            v for (_, key), v in observed.items() if key == "delivered"
        )
        raise TimeoutError(
            f"observed {sum(attempts.values()):g} attempts and "
            f"{delivered:g} deliveries in {len(observed)} event series"
        )
    peaks = _query(
        'max_over_time(galadril_intake_connector_routes{galadril_intake_state="active"}[5m])'
    )
    if len(peaks) != 1 or peaks[0].value[1] != 32:
        raise TimeoutError("waiting for the full route gauge")


def _matches(identifier: str, expected: str) -> bool:
    # Tempo versions serialize the OTLP byte fields as hex or base64.
    encoded = base64.b64encode(bytes.fromhex(expected)).decode()
    return identifier in {expected, encoded}


def _check_resource(resource: _Resource) -> None:
    labels = {
        pair.key: pair.value.get("stringValue") for pair in resource.attributes
    }
    if (
        labels.get("service.name") != "galadril-intake"
        or labels.get("deployment.environment.name") != "test"
        or not labels.get("service.version")
        or not labels.get("service.instance.id")
    ):
        raise SystemExit("Invalid Intake trace resource")


def _spans(trace_id: str) -> list[TraceSpan]:
    data = _get(f"datasources/proxy/uid/tempo/api/traces/{trace_id}")
    trace = _Trace.model_validate_json(data)
    for batch in trace.batches:
        _check_resource(batch.resource)
    return [
        span
        for batch in trace.batches
        for scope in batch.scopeSpans
        for span in scope.spans
    ]


def check_worker_traces() -> None:
    """Check all independent acquisition roots for unintended child spans."""
    name = "galadril.intake.connector.acquire"
    params = urlencode(
        {"q": '{ resource.service.name = "galadril-intake" }', "limit": 100}
    )
    data = _get(f"datasources/proxy/uid/tempo/api/search?{params}")
    traces = SearchResult.model_validate_json(data).traces
    ids = {hit.traceID.lower().zfill(32) for hit in traces}
    if len(ids) != 70:
        raise TimeoutError(f"received {len(ids)} worker traces")
    if any(hit.rootTraceName != name for hit in traces):
        raise SystemExit("Unexpected worker trace name")
    # Inspect all 70 responses, including events, with bounded Docker exec fanout.
    with ThreadPoolExecutor(max_workers=4) as pool:
        for spans in pool.map(_spans, sorted(ids)):
            if (
                len(spans) != 1
                or spans[0].name != name
                or spans[0].parentSpanId
            ):
                raise SystemExit("Duplicate or unexpected worker span")


def _check_trace(trace_id: str) -> None:
    spans = _spans(trace_id)
    names = [span.name for span in spans]
    if not {_INGEST, _PROCESS, _OBJECT}.issubset(names):
        raise TimeoutError(f"incomplete trace with {len(spans)} spans")
    if len(spans) != 3 or len({span.spanId for span in spans}) != 3:
        raise SystemExit("Unexpected or duplicate notification spans")
    ingest = spans[names.index(_INGEST)]
    consumer = spans[names.index(_PROCESS)]
    obj = spans[names.index(_OBJECT)]
    if (
        consumer.parentSpanId != ingest.spanId
        or obj.parentSpanId != consumer.spanId
        or not _matches(ingest.parentSpanId, "22" * 8)
    ):
        raise SystemExit("Broken producer to Intake to Rust ancestry")
    if not all(_matches(span.traceId, trace_id) for span in spans):
        raise SystemExit("Broken W3C trace")


def _main() -> None:
    engine, phase = sys.argv[2:]
    deadline = time.monotonic() + 150
    status = "waiting for Grafana"
    while time.monotonic() < deadline:
        try:
            if phase == "acquire":
                _check_connectors(engine)
                _check_panels(engine, acquire=True)
                check_worker_traces()
            elif phase == "admitted":
                _check_admitted(engine)
            else:
                _check_series(engine, 1 if phase == "before" else 6)
            if phase == "after":
                _check_panels(engine)
                _check_trace(_TRACE)
        except TimeoutError as error:
            status = str(error)
        except subprocess.SubprocessError:
            status = "Grafana request failed"
        except ValidationError:
            raise SystemExit("Invalid response schema from Grafana") from None
        else:
            print(f"{engine} {phase} telemetry passed")
            return
        time.sleep(3)
    raise SystemExit(status)


if __name__ == "__main__":
    _main()
