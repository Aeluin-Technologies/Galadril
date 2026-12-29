"""Bind two isolated executions to the original, fully disclosed cohorts."""

import re
from dataclasses import dataclass
from hashlib import sha256

from pydantic import TypeAdapter
from science.cooperation.axes import EXPERIMENT
from science.cooperation.isolation import MAX_BYTES, Panel, unpack
from science.cooperation.projection import Projected

type Choices = dict[str, tuple[float, ...]]
type Responses = tuple[tuple[str, tuple[float, ...]], ...]

_FRAME = TypeAdapter(Projected)
_ROW = TypeAdapter(tuple[str, Choices])


@dataclass(frozen=True, slots=True)
class Cohort:
    """Independent expected SHA-256 commitments, supplied outside both actions.

    A digest authenticates nothing on its own. The custodian must verify the
    signed source, inputs and receipts before binding the response packet.
    """

    count: int
    frames: str
    scores: str
    packet: str


def _check(raw: bytes, digest: str) -> None:
    if not 0 < len(raw) <= MAX_BYTES or sha256(raw).hexdigest() != digest:
        raise ValueError("Unexpected release bytes")


def projections(raw: bytes, count: int, digest: str) -> tuple[bytes, ...]:
    """Accept only the committed, ordered blind frames before any solve.

    Raises:
        ValueError: Missing, duplicate, noncanonical or augmented input.
    """
    _check(raw, digest)
    if (
        type(count) is not int
        or not 1 <= count <= 200
        or raw.count(b"\n") != count
    ):
        raise ValueError("Unexpected projection count")
    frames = tuple(raw.split(b"\n"))
    if frames[-1] or len(set(frames[:-1])) != count:
        raise ValueError("Incomplete or repeated projection")
    for frame in frames[:-1]:
        if (
            not 0 < len(frame) < 65536
            or _FRAME.dump_json(_FRAME.validate_json(frame, strict=True))
            != frame
        ):
            raise ValueError("Noncanonical projection")
    return frames[:-1]


def encode_scores(
    sources: tuple[str, ...], views: tuple[Choices, ...]
) -> bytes:
    """Seal every selector in source order without any observed response.

    Raises:
        ValueError: Missing scores, malformed vectors or incomplete evidence.
    """
    if not 1 <= len(sources) <= 200 or len(set(sources)) != len(sources):
        raise ValueError("Invalid source roster")
    rows: list[bytes] = []
    for source, scores in zip(sources, views, strict=True):
        if (
            not re.fullmatch("[0-9a-f]{64}", source)
            or set(scores) != set(EXPERIMENT)
            or any(
                len(row) != 24
                or any(type(p) is not float or not 0 <= p <= 1 for p in row)
                for row in scores.values()
            )
        ):
            raise ValueError("Incomplete or invalid score roster")
        ordered = dict(sorted(scores.items()))
        rows.append(_ROW.dump_json((source, ordered)) + b"\n")
    return b"".join(rows)


def join(
    cohort: Cohort, raw: bytes, scores: bytes, replies: Responses
) -> bytes:
    """Join verified evidence to observed responses in external custody only.

    The caller must attest the blind action before opening replies. The
    two workers have no authority to open any original response archive.

    Raises:
        ValueError: A reply, projection, score or final packet has changed.
    """
    frames = projections(raw, cohort.count, cohort.frames)
    _check(scores, cohort.scores)
    panels: list[Panel] = []
    for frame, line, (key, outcomes) in zip(
        frames, scores.splitlines(), replies, strict=True
    ):
        source, row = _ROW.validate_json(line, strict=True)
        if key != source:
            raise ValueError("Transplanted observed response")
        panels.append(Panel(source, row, outcomes, frame))
    packet = b"".join(p.wire + b"\n" for p in panels)
    verify_packet(cohort, packet)
    return packet


def verify_packet(cohort: Cohort, raw: bytes) -> tuple[Panel, ...]:
    """Check all three commitments before the first provider call.

    Raises:
        ValueError: Missing projection, changed data or incomplete selector.
    """
    _check(raw, cohort.packet)
    panels = unpack(raw, EXPERIMENT[0])
    if len(panels) != cohort.count or any(p.projection is None for p in panels):
        raise ValueError("Expected complete projected cohort")
    frames = b"".join(
        p.projection + b"\n" for p in panels if p.projection is not None
    )
    projections(frames, cohort.count, cohort.frames)
    _check(
        encode_scores(
            tuple(p.source for p in panels), tuple(p.scores for p in panels)
        ),
        cohort.scores,
    )
    return panels
