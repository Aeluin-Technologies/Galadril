"""Version 1 bounded UTF-8 stdio execution protocol for Vision."""

from __future__ import annotations

import json
import math
import os
import sys
from collections.abc import Callable, Generator
from contextlib import contextmanager
from typing import Annotated, BinaryIO, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

DEFAULT_FRAME_BYTES = 1024 * 1024

type Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9._:/-]{1,128}$")]
type VersionOne = Annotated[int, Field(ge=1, le=1)]
type UInt64 = Annotated[int, Field(ge=0, le=2**64 - 1)]
type PositiveUInt64 = Annotated[int, Field(gt=0, le=2**64 - 1)]
type ErrorCode = Literal[
    "invalid_request",
    "unknown_profile",
    "unknown_worker",
    "worker_exists",
    "worker_busy",
    "invalid_state",
    "worker_failure",
    "termination_unconfirmed",
    "unavailable",
]


class _Message(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")


class Resources(_Message):
    """Reservations requested by Vision in integer resource units."""

    cpu_millis: PositiveUInt64
    memory_bytes: PositiveUInt64
    gpu_millis: UInt64
    vram_bytes: UInt64


class _WorkerOperation(_Message):
    worker: Identifier


class Start(_WorkerOperation):
    """Provision one worker from a trusted profile."""

    type: Literal["start"]
    profile: Identifier
    resources: Resources


class StartRecoverable(_WorkerOperation):
    """Provision one named generation recorded in the recovery journal."""

    type: Literal["start_recoverable"]
    nonce: Identifier
    profile: Identifier
    resources: Resources


class RayActorIdentity(_Message):
    """Identity assigned by Ray to the concrete actor and originating cluster."""

    session: Identifier
    job: Identifier
    actor: Identifier


class Inspect(_WorkerOperation):
    """Discover an actor only if its creation nonce matches the prepared claim."""

    type: Literal["inspect"]
    nonce: Identifier


class Reconcile(_WorkerOperation):
    """Retire an exact previously journaled actor without accepting new work."""

    type: Literal["reconcile"]
    nonce: Identifier
    identity: RayActorIdentity


class Load(_WorkerOperation):
    """Load one identified model into a worker."""

    type: Literal["load"]
    model: Identifier


class Execute(_WorkerOperation):
    """Run an admitted operation on the designated worker."""

    type: Literal["execute"]
    entrypoint: Identifier
    input: dict[str, JsonValue]


class BeginExecution(_WorkerOperation):
    """Submit one execution to the generation without waiting for completion."""

    type: Literal["begin_execution"]
    entrypoint: Identifier
    input: dict[str, JsonValue]


class PollExecution(_WorkerOperation):
    """Collect the only execution in flight for this generation."""

    type: Literal["poll_execution"]


class Destroy(_WorkerOperation):
    """Drain and terminate a worker."""

    type: Literal["destroy"]


class Status(_WorkerOperation):
    """Inspect worker state without claiming ownership of unknown workers."""

    type: Literal["status"]


type Operation = Annotated[
    Start
    | StartRecoverable
    | Inspect
    | Reconcile
    | Load
    | Execute
    | BeginExecution
    | PollExecution
    | Destroy
    | Status,
    Field(discriminator="type"),
]


class _Header(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="ignore")

    version: VersionOne
    id: UInt64


class Request(_Header):
    """Correlate one typed operation with its response."""

    model_config = ConfigDict(extra="forbid")

    operation: Operation


class Ack(_Message):
    """Confirm completion of a lifecycle operation."""

    type: Literal["ack"] = "ack"


class Result(_Message):
    """Carry the scientific result of a completed invocation."""

    type: Literal["result"] = "result"
    output: dict[str, JsonValue]


class StatusResult(_Message):
    """Report observed worker state."""

    type: Literal["status"] = "status"
    state: Literal["absent", "ready", "unknown"]


class Pending(_Message):
    """The execution has yet to complete."""

    type: Literal["pending"] = "pending"


class IdentityResult(_Message):
    """Return positively identified Ray generation evidence."""

    type: Literal["identity"] = "identity"
    identity: RayActorIdentity


class Error(_Message):
    """Return a bounded error code without worker or payload details."""

    type: Literal["error"] = "error"
    code: ErrorCode


type Outcome = Annotated[
    Ack | Result | StatusResult | Pending | IdentityResult | Error,
    Field(discriminator="type"),
]


class Response(_Header):
    """Echo the accepted request identity and return a typed outcome."""

    model_config = ConfigDict(extra="forbid")

    outcome: Outcome


class WireError(Exception):
    """The framing or request identity failed and the session must close."""


def _reject_constant(_value: str) -> float:
    raise ValueError("Non-finite JSON number")


def _parse_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON number")
    return number


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    members = dict(pairs)
    if len(members) != len(pairs):
        raise ValueError("Repeated JSON object member")
    return members


_decode_json: Callable[..., object] = json.loads


def decode_json(frame: bytes) -> object:
    """Decode caller-bounded wire bytes, rejecting repeated keys and nonfinite numbers."""
    return _decode_json(
        frame.decode("utf-8"),
        parse_float=_parse_float,
        parse_constant=_reject_constant,
        object_pairs_hook=_unique_members,
    )


def _decode(frame: bytes) -> tuple[_Header, Operation | None]:
    try:
        record = decode_json(frame)
        header = _Header.model_validate(record)
    except (ValueError, RecursionError):
        raise WireError("Invalid execution request header") from None

    try:
        return header, Request.model_validate(record).operation
    except ValidationError:
        return header, None


def _encode(response: Response, max_frame_bytes: int) -> bytes:
    try:
        outcome: object = response.model_dump(mode="python")
        frame = json.dumps(
            outcome, ensure_ascii=False, allow_nan=False, separators=(",", ":")
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        frame = b""

    if not frame or len(frame) > max_frame_bytes:
        fallback = Response(
            version=response.version,
            id=response.id,
            outcome=Error(code="worker_failure"),
        )
        frame = fallback.model_dump_json().encode("utf-8")
        if len(frame) > max_frame_bytes:
            raise WireError("Execution response exceeds frame limit")

    return frame + b"\n"


def serve(
    source: BinaryIO,
    sink: BinaryIO,
    dispatch: Callable[[Operation], Outcome],
    *,
    max_frame_bytes: int = DEFAULT_FRAME_BYTES,
) -> None:
    """Process one execution operation at a time until the stream ends.

    A complete frame with a valid version and id can report an invalid body.
    Oversized frames, premature EOF, and invalid headers close the session
    without allocating or searching for an arbitrary next record.

    Args:
        source: Buffered stream of UTF-8 request frames.
        sink: Exclusive output stream for UTF-8 response frames.
        dispatch: Backend operation handler.
        max_frame_bytes: Maximum request or response bytes before the newline.

    Raises:
        WireError: The session cannot safely correlate or frame a response.
        ValueError: The configured frame limit is not positive.
    """
    if max_frame_bytes < 1:
        raise ValueError("Execution frame limit must be positive")

    while frame := source.readline(max_frame_bytes + 2):
        if not frame.endswith(b"\n") or len(frame) > max_frame_bytes + 1:
            raise WireError("Incomplete or oversized execution request")

        header, operation = _decode(frame)
        outcome = (
            Error(code="invalid_request")
            if operation is None
            else dispatch(operation)
        )
        response = Response(
            version=header.version, id=header.id, outcome=outcome
        )

        sink.write(_encode(response, max_frame_bytes))
        sink.flush()


@contextmanager
def protocol_stdout() -> Generator[BinaryIO]:
    """Reserve stdout for wire frames and send process logging to stderr.

    Call this before starting Ray or importing libraries that write to standard
    output. The duplicated protocol descriptor is not inherited by subprocesses.
    """
    stdout = sys.stdout.fileno()
    sys.stdout.flush()
    with os.fdopen(os.dup(stdout), "wb") as channel:
        os.dup2(sys.stderr.fileno(), stdout)
        try:
            yield channel
        finally:
            sys.stdout.flush()
            os.dup2(channel.fileno(), stdout)
