"""Bounded OTLP evidence for the Intake bridge and the Rust broker owner."""

from __future__ import annotations

import base64
import math
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from time import time_ns

from assertions import (
    iter_json_objects,
    require_json_object,
    require_mapping,
    require_sequence,
)

_PREFIX = "galadril.intake."
_SUCCESS = frozenset(
    {
        "binding",
        "notification",
        "inspect",
        "read",
        "resolve",
        "prepare",
        "reserve",
        "complete",
        "transfer",
        "publish",
        "commit",
    }
)
_OUTCOMES = {"success", "denied", "rejected", "absent", "retry", "error"}
_MESSAGING = {"messaging.process.count", "messaging.process.duration"}
_GAUGES = {"heap.used", "heap.committed"}
_CAMEL_METRICS = {
    _PREFIX + name
    for name in _GAUGES | {"operation.duration", "route.duration"}
}
_ROUTE = _PREFIX + "observation.ingest"
_SPANS = {_ROUTE, "kafka.message.process", "intake.process_object"}
_SERVICE = "galadril-intake"
type Signal = tuple[str, str]
type _Series = tuple[str, int, str, Signal]


@dataclass(frozen=True, repr=False)
class IntakeCheckpoint:
    """Retain cumulative operation counts even when the Collector rotates."""

    since: int
    counts: Mapping[_Series, int]

    @classmethod
    def capture(cls, lines: Iterable[str], engine: str) -> IntakeCheckpoint:
        """Save the pre-incident high watermarks before taking the timestamp."""
        counts: dict[_Series, int] = {}
        for sample in _samples(lines, engine):
            sample.record(counts)
        if not counts:
            raise AssertionError("Missing baseline Intake operation metrics")
        return cls(time_ns(), counts)

    def failure_stages(self) -> dict[str, int]:
        """Aggregate validated non-success counts without exposing identities."""
        stages: Counter[str] = Counter()
        for (_, _, _, (operation, outcome)), count in self.counts.items():
            if outcome not in ("success", "absent"):
                stages[f"{operation}.{outcome}"] += count
        return dict(stages)


@dataclass(frozen=True, repr=False)
class _Sample:
    signal: Signal
    end: int
    series: _Series | None = None
    count: int = 0

    def record(self, counts: dict[_Series, int]) -> None:
        if self.series is not None:
            counts[self.series] = max(counts.get(self.series, 0), self.count)


def expected_signals() -> set[Signal]:
    """Require each success once, independent of cumulative re-exports."""
    signals = {(name, "success") for name in _MESSAGING}
    signals.update((name, "success") for name in _SUCCESS | {"route"})
    signals.update((name, "sample") for name in _GAUGES)
    return signals


def _objects(value: object) -> Iterator[dict[str, object]]:
    for item in require_sequence(value, "OTLP records"):
        yield require_mapping(item, "OTLP record")


def _attributes(
    owner: Mapping[str, object], keys: set[str] | None = None
) -> dict[str, str]:
    attributes: dict[str, str] = {}
    for pair in _objects(owner.get("attributes")):
        name = pair.get("key")
        if not isinstance(name, str) or name in attributes:
            raise AssertionError("Invalid or duplicate OTLP attribute")
        if keys is not None and name not in keys:
            continue
        value = require_mapping(pair.get("value"), "OTLP value")
        text = value.get("stringValue")
        if len(value) != 1 or not isinstance(text, str) or not text.strip():
            raise AssertionError("Expected a non-empty OTLP string")
        attributes[name] = text
    return attributes


def _require_resource(resource: Mapping[str, object], language: str) -> str:
    expected = {
        "service.name": _SERVICE,
        "telemetry.sdk.language": language,
        "deployment.environment.name": "test",
    }
    keys = set(expected) | {"service.version", "service.instance.id"}
    attributes = _attributes(resource, keys)
    if missing := keys - attributes.keys():
        raise AssertionError(
            f"Missing Intake resource fields {sorted(missing)}"
        )
    for key, value in expected.items():
        if attributes[key] != value:
            raise AssertionError(f"Incorrect Intake {key}, expected {value}")
    return attributes["service.instance.id"]


def _natural(value: object) -> int:
    if isinstance(value, str) and re.fullmatch("[0-9]{1,20}", value):
        return int(value)
    if type(value) is int and value >= 0:
        return value
    raise AssertionError("Invalid OTLP unsigned integer")


def _number(value: object) -> float:
    if type(value) is int and 0 <= value < 2**64:
        return float(value)
    if type(value) is float and math.isfinite(value) and value >= 0:
        return value
    raise AssertionError("Invalid OTLP measurement")


def _require_sample(point: Mapping[str, object], kind: str) -> None:
    if kind == "histogram":
        count = _natural(point.get("count"))
        buckets = require_sequence(point.get("bucketCounts"), "OTLP buckets")
        bounds = [
            _number(value)
            for value in require_sequence(
                point.get("explicitBounds", []), "OTLP bounds"
            )
        ]
        _number(point.get("sum"))
        if (
            count > 0
            and sorted(set(bounds)) == bounds
            and len(buckets) == len(bounds) + 1
            and sum(map(_natural, buckets)) == count
        ):
            return
    elif "asInt" in point and "asDouble" not in point:
        if _natural(point["asInt"]) > 0:
            return
    elif "asInt" not in point and _number(point.get("asDouble")) > 0:
        return
    raise AssertionError("Empty or inconsistent Intake measurement")


def _require_dimensions(name: str, tags: Mapping[str, str]) -> None:
    expected = {_PREFIX + "engine"}
    if name not in _GAUGES:
        expected.add(_PREFIX + "outcome")
    if name == "operation.duration":
        expected.add(_PREFIX + "operation")
    if missing := expected - tags.keys():
        raise AssertionError(f"Missing {name} attributes {sorted(missing)}")
    if extra := tags.keys() - expected:
        raise AssertionError(f"Unexpected {name} attribute keys ({len(extra)})")


def _signal(name: str, tags: Mapping[str, str], engine: str) -> Signal:
    if name in _MESSAGING:
        status = tags.get("messaging.process.status", "")
        if len(tags) != 1 or status not in {"success", "error"}:
            raise AssertionError("Invalid messaging dimensions")
        return name, status

    _require_dimensions(name, tags)
    if tags[_PREFIX + "engine"] != engine:
        raise AssertionError("Incorrect Intake engine")
    if name in _GAUGES:
        return name, "sample"
    outcome = tags[_PREFIX + "outcome"]
    if outcome not in _OUTCOMES:
        raise AssertionError(f"Invalid {name} outcome")
    if name == "route.duration":
        return "route", outcome
    operation = tags[_PREFIX + "operation"]
    if operation not in _SUCCESS | {"reject"}:
        raise AssertionError("Unexpected Intake operation")
    return operation, outcome


def _points(
    metric: Mapping[str, object],
    name: str,
    engine: str,
    instance: str,
) -> Iterator[_Sample]:
    kind, unit = "histogram", "s"
    if name in _GAUGES:
        kind, unit = "gauge", "By"
    elif name == "messaging.process.count":
        kind, unit = "sum", ""
    data = require_mapping(metric.get(kind), f"Intake {name} {kind}")
    if metric.get("unit", "") != unit:
        raise AssertionError(f"Invalid {name} unit, expected {unit!r}")
    if kind == "sum" and data.get("isMonotonic") is not True:
        raise AssertionError("Non-monotonic messaging counter")
    for point in _objects(data.get("dataPoints")):
        signal = _signal(name, _attributes(point), engine)
        _require_sample(point, kind)
        end = _natural(point.get("timeUnixNano"))
        if name != "operation.duration":
            yield _Sample(signal, end)
            continue
        start = _natural(point.get("startTimeUnixNano"))
        if not 0 < start <= end:
            raise AssertionError("Invalid Intake operation collection window")
        series = (instance, start, engine, signal)
        yield _Sample(signal, end, series, _natural(point.get("count")))


def _instrument(
    resource: Mapping[str, object],
    scope: Mapping[str, object],
    name: object,
    engine: str,
) -> tuple[str, str]:
    if isinstance(name, str):
        if name in _MESSAGING:
            instance = _require_resource(resource, "rust")
            owner = require_mapping(scope.get("scope"), "OTLP scope")
            if owner.get("name") != "galadril.intake.kafka":
                raise AssertionError("Unexpected messaging producer")
            return name, instance
        if name in _CAMEL_METRICS and engine in {"jvm", "native"}:
            instance = _require_resource(resource, "java")
            return name.removeprefix(_PREFIX), instance
    raise AssertionError("Unexpected Intake metric")


def _samples(lines: Iterable[str], engine: str) -> Iterator[_Sample]:
    for line in lines:
        payload = require_json_object(line, "Collector metrics")
        for batch in _objects(payload.get("resourceMetrics", [])):
            resource = require_mapping(batch.get("resource"), "OTLP resource")
            for scope in _objects(batch.get("scopeMetrics")):
                for metric in _objects(scope.get("metrics")):
                    name, instance = _instrument(
                        resource, scope, metric.get("name"), engine
                    )
                    yield from _points(metric, name, engine, instance)


def intake_signals(
    lines: Iterable[str],
    engine: str,
    since: int = 0,
    *,
    baseline: Mapping[_Series, int] | None = None,
) -> set[Signal]:
    """Accept new operations, regardless of export order or file rotation."""
    before: dict[_Series, int] = dict(baseline) if baseline is not None else {}
    after: dict[_Series, int] = {}
    observed: set[Signal] = set()
    for sample in _samples(lines, engine):
        if sample.end < since:
            sample.record(before)
        elif sample.series is not None:
            sample.record(after)
        else:
            observed.add(sample.signal)
    for series, count in after.items():
        if count > before.get(series, 0):
            observed.add(series[-1])
    return observed


def telemetry_id(value: object, size: int) -> str | None:
    """Normalize non-zero OTLP identifiers from protobuf or Tempo JSON."""
    if not isinstance(value, str):
        return None
    try:
        raw = (
            bytes.fromhex(value)
            if len(value) == size * 2
            else base64.b64decode(value, validate=True)
        )
    except ValueError:
        return None
    return raw.hex() if len(raw) == size and any(raw) else None


def _require_route(span: Mapping[str, object]) -> None:
    if span.get("kind") not in (1, "SPAN_KIND_INTERNAL"):
        raise AssertionError("Expected an internal Camel route span")
    for field in ("attributes", "events", "links"):
        if span.get(field):
            raise AssertionError(f"Unexpected Camel span {field}")
    status = require_mapping(span.get("status", {}), "Camel status")
    if status.get("message") or status.get("code") in (2, "STATUS_CODE_ERROR"):
        raise AssertionError("Unexpected Camel span status")


def _span_name(
    resource: Mapping[str, object], span: Mapping[str, object]
) -> str | None:
    name = span.get("name")
    if not isinstance(name, str) or name not in _SPANS | {
        "vision.ingress.kafka"
    }:
        return None
    service = _attributes(resource, {"service.name"}).get("service.name")
    if service == "galadril-vision" and name == "vision.ingress.kafka":
        return name
    if service == _SERVICE and name in _SPANS:
        _require_resource(resource, "java" if name == _ROUTE else "rust")
        if name == _ROUTE:
            _require_route(span)
        return name
    return None


def _links(
    trace: Mapping[str, object], trace_id: str
) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    seen: set[str] = set()
    batches = trace.get("batches") or trace.get("resourceSpans")
    for batch in iter_json_objects(batches):
        resource = require_mapping(batch.get("resource"), "Tempo resource")
        for scope in iter_json_objects(batch.get("scopeSpans")):
            for span in iter_json_objects(scope.get("spans")):
                name = _span_name(resource, span)
                if not name:
                    continue
                identity = telemetry_id(span.get("spanId"), 8)
                if (
                    not identity
                    or telemetry_id(span.get("traceId"), 16) != trace_id
                ):
                    raise AssertionError("Split or invalid Intake trace")
                if identity in seen:
                    raise AssertionError("Duplicate Intake handoff span ID")
                seen.add(identity)
                parent = telemetry_id(span.get("parentSpanId"), 8)
                result.setdefault(name, {})[identity] = parent or ""
    return result


def require_intake_trace(
    trace: Mapping[str, object], trace_id: str, parent: str = ""
) -> None:
    """Join the Bronze parent on the wire to the exact Vision ingress span."""
    links = _links(trace, trace_id)
    required = _SPANS | {"vision.ingress.kafka"}
    if missing := required - links.keys():
        raise AssertionError(f"Missing Intake trace spans {sorted(missing)}")
    candidates = set(links["vision.ingress.kafka"].values())
    if parent:
        if len(links[_ROUTE]) != 1:
            raise AssertionError("Expected one Camel span for the Bronze frame")
        candidates.intersection_update({parent})
        if not candidates:
            raise AssertionError("Vision ingress lost the Bronze Kafka parent")
    for name in ("intake.process_object", "kafka.message.process"):
        candidates = {
            upstream
            for identity, upstream in links[name].items()
            if identity in candidates
        }
        if not candidates:
            raise AssertionError(f"Disconnected Intake trace at {name}")
    if candidates.isdisjoint(links[_ROUTE]):
        raise AssertionError("Kafka consumer lost the Camel route parent")
