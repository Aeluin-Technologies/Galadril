"""Validate the pinned M stream locally and release only verified counts."""

import hashlib
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from statistics import median
from typing import BinaryIO, Literal

from pydantic import BaseModel, ConfigDict

LIMIT = 64 * 1024 * 1024
CHUNK = 256 * 1024
SPACE = b" \t\r\n"


@dataclass(frozen=True)
class Release:
    """Independent byte and array commitments for one release."""

    size: int
    digest: str
    rows: int


PIN = Release(
    2737100077,
    "9d79e5524794a2e6900a3aa9cb7d9152c5a3e8319c9a87c25494ba1eacee495f",
    500,
)


class Turn(BaseModel):
    """Private turn data retained only during validation."""

    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    role: Literal["user", "assistant"]
    content: str
    has_answer: bool | None = None


class History(BaseModel):
    """Private grader schema matching the S coordinator."""

    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    question_id: str
    question_type: str
    question: str
    question_date: str
    answer: str | float | int
    answer_session_ids: list[str]
    haystack_dates: list[str]
    haystack_session_ids: list[str]
    haystack_sessions: list[list[Turn]]


class Frame:
    """Frame a nonempty array. Pydantic validates each object's contents."""

    def __init__(self, limit: int = LIMIT) -> None:
        self.limit = limit
        self.separator = b"["
        self.waiting = bytearray()
        self.depth = 0
        self.quoted = False
        self.escape = False

    def _append(self, data: bytes) -> None:
        if len(data) > self.limit - len(self.waiting):
            raise ValueError("Oversized frame")
        self.waiting.extend(data)

    def feed(self, chunk: bytes) -> list[bytes]:
        """Emit complete objects while retaining at most one partial frame."""
        if not chunk:
            return []
        start = 0
        result: list[bytes] = []
        escaped_at = 0 if self.escape else -1
        for match in re.finditer(rb'["{}\\]', chunk):
            i = match.start()
            sym = chunk[i]
            if i == escaped_at:
                continue
            if self.depth == 0:
                self._append(chunk[start:i])
                if sym != 123 or self.waiting.strip(SPACE) != self.separator:
                    raise ValueError("Invalid array separator")
                self.separator = b","
                self.waiting.clear()
                start = i
                self.depth = 1
            elif sym == 92:
                escaped_at = i + 1
            elif sym == 34:
                self.quoted = not self.quoted
            elif not self.quoted:
                self.depth += 1 if sym == 123 else -1
                if self.depth == 0:
                    self._append(chunk[start : i + 1])
                    result.append(bytes(self.waiting))
                    self.waiting.clear()
                    start = i + 1
        self.escape = escaped_at == len(chunk)
        self._append(chunk[start:])
        return result

    def finish(self) -> None:
        """Reject empty, incomplete and trailing content."""
        if (
            self.depth
            or self.quoted
            or self.separator != b","
            or self.waiting.strip(SPACE) != b"]"
        ):
            raise ValueError("Incomplete array")


@dataclass
class Counts:
    """Aggregate only shape, timing and reference quality indicators."""

    sizes: list[int] = field(default_factory=list)
    lengths: list[int] = field(default_factory=list)
    abstentions: int = 0
    duplicate: int = 0
    dup_gold: int = 0
    unsorted: int = 0
    future: int = 0
    day_back: int = 0
    late_day: int = 0
    late_gold: int = 0
    empty: int = 0

    def add(self, raw: bytes) -> None:
        """Validate one frame without retaining content or identifiers."""
        h = History.model_validate_json(raw)
        n = len(h.haystack_sessions)
        ids = h.haystack_session_ids
        if not n or n != len(h.haystack_dates) or n != len(ids):
            raise ValueError("Session alignment")
        evidence = set(h.answer_session_ids)
        abstains = h.question_id.endswith("_abs")
        if not abstains and (not evidence or not evidence.issubset(ids)):
            raise ValueError("Reference mismatch")
        fmt = "%Y/%m/%d (%a) %H:%M"
        dates = [datetime.strptime(d, fmt) for d in h.haystack_dates]
        qt = datetime.strptime(h.question_date, fmt)
        days = [d.date() for d in dates]
        self.unsorted += int(dates != sorted(dates))
        self.future += int(max(dates) > qt)
        self.day_back += int(days != sorted(days))
        self.late_day += int(max(days) > qt.date())
        self.late_gold += int(
            any(
                k in evidence and d > qt
                for k, d in zip(ids, dates, strict=True)
            )
        )
        self.empty += int(any(not row for row in h.haystack_sessions))
        self.duplicate += int(len(set(ids)) != n)
        self.dup_gold += int(any(ids.count(k) > 1 for k in evidence))
        self.abstentions += int(abstains)
        self.sizes.append(n)
        self.lengths.append(len(raw))

    def report(self, pin: Release, elapsed: float) -> str:
        """Summarize the two independent capacity guards after verification."""
        sizes = self.sizes
        return f"""LongMemEval M cleaned, streaming preflight only. No ranking or inference.
bytes {pin.size} SHA256 {pin.digest}
histories {len(sizes)} answerable {len(sizes) - self.abstentions} abstention {self.abstentions}
sessions min/median/max {min(sizes)} {median(sizes)} {max(sizes)} total {sum(sizes)}
object bytes min/max {min(self.lengths)} {max(self.lengths)}
worker rejects (n>128) {sum(n > 128 for n in sizes)}
index impossible before tokens (1025*n>150000) {sum(n * 1025 > 150000 for n in sizes)}
minimum occupied across histories before tokens {1025 * min(sizes)}
unsorted-time {self.unsorted} future-time {self.future} late-evidence {self.late_gold} unsorted-day {self.day_back} later-day {self.late_day}
duplicate-session-ID histories {self.duplicate} ambiguous-evidence-ID histories {self.dup_gold} any-empty-session histories {self.empty}
elapsed seconds {elapsed:.3f}
"""


def inspect_stream(source: BinaryIO, pin: Release) -> str:
    """Return no result until the schema, document count and exact bytes match."""
    start = time.monotonic()
    parser = Frame()
    digest = hashlib.sha256()
    used = 0
    counts = Counts()
    while chunk := source.read(CHUNK):
        used += len(chunk)
        if used > pin.size:
            raise ValueError("Extra bytes")
        digest.update(chunk)
        for raw in parser.feed(chunk):
            if len(counts.sizes) >= pin.rows:
                raise ValueError("Extra histories")
            counts.add(raw)
    parser.finish()
    if (
        used != pin.size
        or digest.hexdigest() != pin.digest
        or len(counts.sizes) != pin.rows
    ):
        raise ValueError("Integrity")
    return counts.report(pin, time.monotonic() - start)


def main(source: BinaryIO) -> int:
    """Keep validation errors private even when the stream is malformed."""
    try:
        report = inspect_stream(source, PIN)
    except (ValueError, OSError, OverflowError, MemoryError):
        print("M preflight failed", file=sys.stderr)
        return 1
    print(report, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin.buffer))
