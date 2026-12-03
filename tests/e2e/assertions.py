"""Polling and cross-service assertion helpers for pipeline E2E tests."""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from typing import TypeGuard, TypeIs

from galadril_pipeline.telemetry_contract import (
    SPAN_VISION_STEP_DISPATCH,
    SPAN_VISION_STEP_EXECUTE,
)
from pydantic import ConfigDict, JsonValue, TypeAdapter, ValidationError

_JSON = TypeAdapter(JsonValue, config=ConfigDict(hide_input_in_errors=True))
_SPAN_NAME = re.compile(r"[a-zA-Z][a-zA-Z0-9._/-]{0,95}", re.ASCII)


async def eventually[T](
    operation: Callable[[], Awaitable[T | None]],
    *,
    timeout_seconds: float,
    description: str,
    abort_on: tuple[type[Exception], ...] = (),
) -> T:
    """Waits past None and False readiness observations before the deadline."""
    deadline = time.monotonic() + timeout_seconds
    last_error: Exception | None = None
    while (remaining := deadline - time.monotonic()) > 0:
        timeout = asyncio.timeout(remaining)
        try:
            async with timeout:
                result = await operation()
            # Empty pages and zero counts can be completed observations.
            if result is not None and result is not False:
                return result
        except abort_on:
            raise
        except TimeoutError as error:
            if timeout.expired() and last_error is not None:
                break
            last_error = error
            if timeout.expired():
                break
        except Exception as error:
            last_error = error
        remaining = deadline - time.monotonic()
        if remaining > 0:
            await asyncio.sleep(min(0.5, remaining))
    suffix = (
        f"; last error: {str(last_error) or type(last_error).__name__}"
        if last_error is not None
        else ""
    )
    raise AssertionError(f"Timed out waiting for {description}{suffix}")


def _is_dict(value: object) -> TypeIs[dict[object, object]]:
    return isinstance(value, dict)


def is_json_object(value: object) -> TypeGuard[dict[str, object]]:
    """Narrow a decoded object after checking its keys."""
    return _is_dict(value) and all(isinstance(key, str) for key in value)


def _is_array(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, list)


def iter_json_objects(value: object) -> Iterator[dict[str, object]]:
    """Yield the well-formed objects in a decoded JSON array."""
    if _is_array(value):
        for item in value:
            if is_json_object(item):
                yield item


def require_mapping(value: object, label: str) -> dict[str, object]:
    """Narrows one decoded JSON value to an object with a useful failure."""
    if not _is_dict(value):
        raise AssertionError(f"{label} must be an object, got {type(value)}")
    if not is_json_object(value):
        raise AssertionError(f"{label} contains a non-string key")
    return value


def require_json_object(raw: str | bytes, label: str) -> dict[str, object]:
    """Decode a transport body as a JSON object without reporting its data."""
    try:
        value = _JSON.validate_json(raw)
    except ValidationError:
        raise AssertionError(f"{label} is not valid JSON") from None
    return require_mapping(value, label)


def require_sequence(value: object, label: str) -> Sequence[object]:
    """Narrows one decoded JSON value to a non-string sequence."""
    if not _is_array(value):
        raise AssertionError(f"{label} must be an array, got {type(value)}")
    return value


def _tempo_batches(
    trace: Mapping[str, object],
) -> Iterator[dict[str, object]]:
    """Prefer Tempo's legacy envelope when it contains decoded objects."""
    for key in ("batches", "resourceSpans"):
        batches = iter_json_objects(trace.get(key))
        first = next(batches, None)
        if first is not None:
            yield first
            yield from batches
            return


def _attribute_strings(owner: Mapping[str, object], key: str) -> Iterator[str]:
    """Read one string attribute without coercing other OTLP value kinds."""
    for attribute in iter_json_objects(owner.get("attributes")):
        if attribute.get("key") != key:
            continue
        value = attribute.get("value")
        if is_json_object(value) and isinstance(
            text := value.get("stringValue"), str
        ):
            yield text


def tempo_service_names(trace: Mapping[str, object]) -> set[str]:
    """Collects OTLP service names from one Tempo trace response."""
    names: set[str] = set()
    for batch in _tempo_batches(trace):
        resource = batch.get("resource")
        if is_json_object(resource):
            names.update(_attribute_strings(resource, "service.name"))
    return names


def complete_tempo_trace(
    trace: dict[str, object] | None, required_services: frozenset[str]
) -> dict[str, object] | None:
    """Waits for all service spans in an asynchronously exported trace."""
    if trace is None or not required_services.issubset(
        tempo_service_names(trace)
    ):
        return None
    return trace


def tempo_spans(trace: Mapping[str, object]) -> tuple[dict[str, object], ...]:
    """Collects emitted spans from an OTLP-backed Tempo response."""
    return tuple(
        span
        for batch in _tempo_batches(trace)
        for scope in iter_json_objects(batch.get("scopeSpans"))
        for span in iter_json_objects(scope.get("spans"))
    )


def require_tempo_ray_spans(
    trace: Mapping[str, object], expected_commands: frozenset[str]
) -> None:
    """Requires a directly linked dispatch and execution per Kafka command."""
    dispatches: set[tuple[str, str]] = set()
    executions: list[tuple[str, object]] = []
    for span in tempo_spans(trace):
        name = span.get("name")
        if name not in (SPAN_VISION_STEP_DISPATCH, SPAN_VISION_STEP_EXECUTE):
            continue
        command = next(_attribute_strings(span, "messaging.message.id"), None)
        if command is None or command not in expected_commands:
            continue
        if name == SPAN_VISION_STEP_DISPATCH:
            span_id = span.get("spanId")
            if isinstance(span_id, str) and span_id:
                dispatches.add((command, span_id))
        else:
            executions.append((command, span.get("parentSpanId")))

    matched: set[str] = set()
    orphaned = 0
    for command, parent in executions:
        if isinstance(parent, str) and (command, parent) in dispatches:
            matched.add(command)
        else:
            orphaned += 1
    if expected_commands.difference(matched) or orphaned:
        raise AssertionError(
            f"Tempo matched {len(matched)} of {len(expected_commands)} commands "
            f"to a Ray span pair. {orphaned} execution spans lack their dispatch parent."
        )


def tempo_error_spans(trace: Mapping[str, object]) -> tuple[str, ...]:
    """Reports span names without releasing messages, attributes or events."""
    names: set[str] = set()
    for span in tempo_spans(trace):
        status, name = span.get("status"), span.get("name")
        if (
            is_json_object(status)
            and status.get("code") in (2, "STATUS_CODE_ERROR")
            and isinstance(name, str)
            and _SPAN_NAME.fullmatch(name)
        ):
            names.add(name)
    return tuple(sorted(names)[:24])
