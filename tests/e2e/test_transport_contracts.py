"""Contract checks for serialized Tempo traces and Collector diagnostics."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

import environment
import pytest
from assertions import (
    require_mapping,
    require_sequence,
    require_tempo_ray_spans,
    tempo_error_spans,
    tempo_service_names,
    tempo_spans,
)
from environment import ComposeEnvironment
from galadril_pipeline.telemetry_contract import (
    EVENT_GOL_WORKER_FAILED,
    EVENT_VISION_STEP_FAILED,
    SPAN_VISION_STEP_DISPATCH,
    SPAN_VISION_STEP_EXECUTE,
    ErrorCode,
    VisionPhase,
)


@pytest.mark.parametrize("legacy", [None, [], {"unexpected": True}, "invalid"])
def test_tempo_accepts_otlp_resource_spans_when_legacy_envelope_is_not_usable(
    legacy: object,
) -> None:
    valid_span = {"name": "ray.dispatch", "status": {"code": 2}}
    trace: dict[str, object] = {
        "batches": legacy,
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        False,
                        {"key": "service.name", "value": []},
                        {
                            "key": "service.name",
                            "value": {"stringValue": "vision"},
                        },
                    ]
                },
                "scopeSpans": [
                    {"spans": [True, valid_span, {42: "non-JSON key"}]}
                ],
            }
        ],
    }

    assert tempo_service_names(trace) == {"vision"}
    assert tempo_spans(trace) == (valid_span,)
    assert tempo_error_spans(trace) == ("ray.dispatch",)


def test_tempo_an_orphan_for_the_right_command_is_still_a_failed_oracle() -> (
    None
):
    attributes = [
        {"key": "messaging.message.id", "value": {"stringValue": "fixture"}}
    ]
    linked = {
        "name": SPAN_VISION_STEP_EXECUTE,
        "parentSpanId": "parent",
        "attributes": attributes,
    }
    unrelated = {**linked, "parentSpanId": "different"}
    spans = [
        {
            "name": SPAN_VISION_STEP_DISPATCH,
            "spanId": "parent",
            "attributes": attributes,
        },
        linked,
        unrelated,
    ]
    trace = {"resourceSpans": [{"scopeSpans": [{"spans": spans}]}]}

    with pytest.raises(AssertionError, match="1 execution spans lack"):
        require_tempo_ray_spans(trace, frozenset({"fixture"}))
    spans.remove(unrelated)
    require_tempo_ray_spans(trace, frozenset({"fixture"}))


def test_json_assertions_preserve_valid_objects_and_reject_wrong_container_kinds() -> (
    None
):
    payload: dict[str, object] = {"value": [1]}
    assert require_mapping(payload, "payload") is payload
    assert require_sequence(payload["value"], "value") == [1]

    with pytest.raises(AssertionError, match="non-string key"):
        require_mapping({1: ""}, "payload")
    with pytest.raises(AssertionError, match="must be an array"):
        require_sequence("text", "payload")


def _event(
    occurrence: int,
    attempt: object,
    *,
    event: str = EVENT_VISION_STEP_FAILED,
) -> dict[str, object]:
    attrs = {
        "galadril.error.code": {"stringValue": "access_denied"},
        "galadril.error.occurrence_id": {
            "stringValue": str(UUID(int=occurrence))
        },
        "galadril.vision.phase": {"stringValue": "handler"},
        "galadril.pipeline.attempt": {"intValue": attempt},
        "galadril.vision.retry_scheduled": {"boolValue": False},
        "ignored.principal": {"stringValue": "private actor"},
    }
    return {
        "eventName": event,
        "traceId": "ab" * 16,
        "body": {"stringValue": "private log body"},
        "attributes": [
            {"key": key, "value": value} for key, value in attrs.items()
        ],
    }


def _collector_output(
    monkeypatch: pytest.MonkeyPatch, events: Sequence[str]
) -> None:
    async def copy_log(command: Sequence[str], **_unused: object) -> str:
        assert command[-2] == "otel-collector:/tmp/galadril-e2e-logs.jsonl"
        Path(command[-1]).write_text("\n".join(events), encoding="utf-8")
        return ""

    monkeypatch.setattr(environment, "_run", copy_log)
    monkeypatch.setattr(environment, "runfile", Path)


def _envelope(*records: object) -> str:
    return json.dumps(
        {"resourceLogs": [{"scopeLogs": [{"logRecords": list(records)}]}]}
    )


def test_collector_malformed_siblings_do_not_hide_valid_structured_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _collector_output(
        monkeypatch,
        [
            "[]",
            '{"resourceLogs": {"wrong": true}}',
            _envelope(None, _event(1, True), _event(2, 1.5), _event(3, "7")),
            "partial {",
        ],
    )

    assert asyncio.run(ComposeEnvironment().pipeline_failure_events()) == [
        {
            "event": EVENT_VISION_STEP_FAILED,
            "code": ErrorCode.ACCESS_DENIED,
            "occurrence_id": str(UUID(int=3)),
            "trace_id": "ab" * 16,
            "phase": VisionPhase.HANDLER,
            "attempt": 7,
            "retry_scheduled": False,
        }
    ]


def test_collector_retains_only_the_most_recent_24_catalog_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        _event(index, 1, event=EVENT_GOL_WORKER_FAILED)
        for index in range(1, 31)
    ]
    _collector_output(monkeypatch, [_envelope(*records)])

    result = asyncio.run(ComposeEnvironment().pipeline_failure_events())

    assert [record["occurrence_id"] for record in result] == [
        str(UUID(int=index)) for index in range(7, 31)
    ]
    assert all(
        set(record) == {"event", "code", "occurrence_id", "trace_id"}
        for record in result
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
