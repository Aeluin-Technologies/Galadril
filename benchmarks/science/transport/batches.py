"""Ordered snapshots with reversible transport encodings."""

import csv
import hashlib
import io
import json
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from science.contracts import Observation, csv_bytes

LIMIT = 8_388_608


def _frame(row: Observation, envelope: bool) -> tuple[bytes, bytes]:
    if len(row.timestamp) + sum(len(cell) for _, cell in row.values) > LIMIT:
        raise ValueError("Oversize observation")
    if envelope:
        content = json.dumps(
            {
                "index": row.index,
                "timestamp": row.timestamp,
                **dict(row.values),
            },
            separators=(",", ":"),
        )
        output = io.StringIO(newline="")
        csv.writer(output, lineterminator="\n").writerow((content, "utf-8"))
        return b"content,encoding\n", output.getvalue().encode()
    header, _, body = csv_bytes([row]).partition(b"\n")
    return header + b"\n", body


def _frames(
    rows: Iterable[Observation], envelope: bool
) -> Iterator[tuple[Observation, bytes, bytes]]:
    expected: int | None = None
    layout: tuple[str, ...] | None = None
    for row in rows:
        channels = tuple(name for name, _ in row.values)
        if expected is not None and (
            expected != row.index or layout != channels
        ):
            raise ValueError("Discontinuous sequence or changed schema")
        expected, layout = row.index + 1, channels
        yield row, *_frame(row, envelope)


@dataclass(frozen=True, slots=True)
class Chunk:
    """Immutable observation snapshot. Identity is over the actual wire bytes."""

    rows: tuple[Observation, ...] = field(repr=False)
    envelope: bool = False
    payload: bytes = field(init=False, repr=False)
    sha256: str = field(init=False)

    def __post_init__(self) -> None:
        if not self.rows:
            raise ValueError("Empty snapshot")
        payload = bytearray()
        for _, header, body in _frames(self.rows, self.envelope):
            if not payload:
                payload.extend(header)
            if len(payload) + len(body) > LIMIT:
                raise ValueError("Snapshot exceeds Intake maximum")
            payload.extend(body)
        object.__setattr__(self, "payload", bytes(payload))
        object.__setattr__(self, "sha256", hashlib.sha256(payload).hexdigest())


def chunks(
    rows: Iterable[Observation],
    *,
    max_bytes: int = 1048576,
    max_rows: int = 1024,
    envelope: bool = False,
) -> Iterator[Chunk]:
    """Pack whole observations from a single split and recording in order."""
    if not 1 <= max_bytes <= LIMIT or not 1 <= max_rows <= 65536:
        raise ValueError("Invalid snapshot limits")
    pending: list[Observation] = []
    size = 0
    for row, header, body in _frames(rows, envelope):
        if len(header) + len(body) > max_bytes:
            raise ValueError("Observation exceeds snapshot budget")
        if pending and (
            len(pending) == max_rows or size + len(body) > max_bytes
        ):
            yield Chunk(tuple(pending), envelope)
            pending.clear()
        if not pending:
            size = len(header)
        pending.append(row)
        size += len(body)
    if pending:
        yield Chunk(tuple(pending), envelope)


def opcua_snapshot(row: Observation) -> bytes:
    """Encode an eligible sample for an isolated OPC UA collector fixture.

    Keep the source timestamp in the offline ledger keyed by sequence.
    Never coerce floating point, Boolean, missing or multivariate values.
    """
    cells = [(channel, cell) for channel, cell in row.values if cell]
    if len(cells) != 1 or row.index >= 2**63:
        raise ValueError("Expected one indexed collector update")
    channel, text = cells[0]
    if not re.fullmatch(r"0|-?[1-9][0-9]{0,9}", text):
        raise ValueError("Collector requires a canonical integer")
    value = int(text)
    if not -(2**31) <= value < 2**31:
        raise ValueError("Collector integer out of range")
    return json.dumps(
        {
            "driver": "opcua",
            "operation": "read-value-good",
            "channel": channel,
            "sequence": row.index,
            "value": value,
        },
        separators=(",", ":"),
    ).encode()
