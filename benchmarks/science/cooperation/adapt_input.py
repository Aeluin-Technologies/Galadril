"""Decode one blind, fixed-width split-register record without opening outcomes."""

import re
from dataclasses import dataclass
from hashlib import sha256

from science.allocation.panel import Pair, Row
from science.cooperation.projection import Projected

RECORD_BYTES = 1039
_HEADER_BYTES = 31
_PAIR_BYTES = 7
_DOMAINS = (8, 16, 32, 8, 16, 32, 32)


@dataclass(frozen=True, slots=True)
class Frame:
    """One opaque environment and its first twelve audited orientations.

    The nested projection keeps only the two historical counts and the
    measurements. Its last twelve triads have no orientation field on the wire.
    """

    uid: str
    audits: tuple[int, ...]
    projection: Projected

    def __post_init__(self) -> None:
        if (
            type(self.uid) is not str
            or not re.fullmatch("[0-9a-f]{32}", self.uid)
            or type(self.audits) is not tuple
            or len(self.audits) != 12
            or any(
                type(bit) is not int or bit not in (0, 1) for bit in self.audits
            )
            or type(self.projection) is not Projected
        ):
            raise ValueError("Invalid blind audit frame")


def _row(raw: bytes, prefix: bytes, source: int, triad: int) -> Row:
    first = _HEADER_BYTES + (24 * source + triad) * 3 * _PAIR_BYTES

    def pair(index: int) -> Pair:
        offset = first + index * _PAIR_BYTES
        codes = raw[offset : offset + _PAIR_BYTES]
        if any(
            value >= size for value, size in zip(codes, _DOMAINS, strict=True)
        ):
            raise ValueError("Invalid register field")
        a, b, c, d, e, f, g = codes
        alias = sha256(prefix + bytes((source, triad, index))).hexdigest()
        return Pair(alias, (a, b, c), (d, e, f, g))

    return pair(0), pair(1), pair(2)


def decode(raw: bytes) -> Frame:
    """Decode one complete record in source, triad and 01/02/12 pair order.

    Preserve both physical receipt columns for later role selection. The
    custodian checks batch sizes and unique environment IDs across batches.

    Args:
        raw: Exactly 1,039 bytes including the 16-byte opaque identifier.

    Returns:
        The first twelve orientation labels alongside a validated projection.

    Raises:
        ValueError: Invalid framing, layout, counts, labels or measurements.
    """
    if type(raw) is not bytes or len(raw) != RECORD_BYTES:
        raise ValueError("Expected one fixed-width register record")
    uid = raw[:16]
    layout, left, right = raw[16:19]
    labels = tuple(raw[19:_HEADER_BYTES])
    if layout > 1 or left > 32 or right > 32:
        raise ValueError("Invalid register layout or historical count")
    prefix = b"paired-v1" + uid

    def roster(source: int) -> tuple[Row, ...]:
        return tuple(_row(raw, prefix, source, triad) for triad in range(24))

    projection = Projected(layout, (roster(0), roster(1)), (left, right))
    return Frame(uid.hex(), labels, projection)
