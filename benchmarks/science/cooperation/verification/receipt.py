"""Private scientific checks for the fixed, synthetic T1 population transfer.

Only this benchmark's pinned LI Postcard profile is admissible. A canonical
receipt can establish consistency with a separately sealed exchange. Neither
it nor the embedded revision digest authenticates the original grant.
"""

import re
import sys
from array import array
from hashlib import sha256
from io import BytesIO
from math import fsum, isclose, log, log1p
from struct import pack

from science.registers.cohorts import SUBJECTS, tape
from science.registers.triad_reader import Evidence, Request, decode

_MODEL = "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956"
_SCOPE = b"\x07tenantA\x08resolver\x04node\x04view\x05study"
_EDGES = ((0, 1), (0, 2), (1, 2))
_WORLDS = (
    b"\x03\0\0\0",
    b"\x03\0\0\1",
    b"\x03\0\1\0",
    b"\x03\0\1\1",
    b"\x03\0\1\2",
)


def _expect(stream: BytesIO, value: bytes) -> None:
    if stream.read(len(value)) != value:
        raise ValueError("Unexpected T1 field")


def _fixed(stream: BytesIO, length: int, expected: str) -> None:
    if sha256(stream.read(length)).hexdigest() != expected:
        raise ValueError("Unregistered T1 profile")


def _reference(kind: int, key: str) -> bytes:
    name = key.encode("ascii")
    return _SCOPE + bytes((kind, len(name))) + name + b"\x011"


def _seed(seed: int) -> bytes:
    value = bytearray()
    while seed >= 128:
        value.append(128 | (seed & 127))
        seed >>= 7
    value.append(seed)
    return bytes(value)


def _manifest(stream: BytesIO, request: Request) -> None:
    pin = request.anchor.pin
    _expect(stream, b"\x10li/population/v1\x01" + _reference(3, "view"))
    _expect(stream, _reference(4, f"pair-panel-{pin}"))
    # GOL definition, generation and review commitments from the frozen fixture.
    _fixed(
        stream,
        243,
        "9d1f6e4a457827154d62b50f119d07c4b8da40af18aea3de548a8bb45d4c6c3c",
    )
    _expect(stream, _reference(6, f"pair-run-{pin}"))
    _expect(stream, _reference(9, f"pair-question-{pin}"))
    _expect(stream, b"\x00\x00\xc8\x01\x03")
    for role in range(3):
        _expect(stream, _reference(0, f"r-{role}-{pin}"))
    # No existing assignments, Ewens-Pitman (1, 0), two chains, burn 32, keep 64.
    _fixed(
        stream,
        239,
        "8596afb3f92620c4dfec8c93dd601e1a00be01a251488f307eacbb2e0df7533b",
    )
    _expect(stream, _seed(request.anchor.seed))
    # Work and byte ceilings, assumptions, population, provider and score count.
    _fixed(
        stream,
        162,
        "ffde55b5de128c17fa712d7e79bbcbeaf90eef88f5b2d1609ce00897b96604b6",
    )


def _numbers(stream: BytesIO, count: int) -> tuple[float, ...]:
    raw = stream.read(count * 8)
    if len(raw) != count * 8:
        raise ValueError("Truncated T1 numbers")
    values = array("d")
    values.frombytes(raw)
    if sys.byteorder == "big":
        values.byteswap()
    return tuple(values)


def _require_close(actual: float, expected: float) -> None:
    if not isclose(actual, expected, abs_tol=1e-12, rel_tol=0.0):
        raise ValueError("T1 numerical mismatch")


def _basis(stream: BytesIO, request: Request) -> tuple[float, ...]:
    probabilities = (request.anchor.probability, request.second, request.third)
    logits = tuple(log(p) - log1p(-p) for p in probabilities)
    for edge, p, logit in zip(_EDGES, probabilities, logits, strict=True):
        _expect(stream, bytes(edge) + b"\x01\x01\x01\x0ebooking-roster")
        _expect(stream, pack("<dd", 0.5, p))
        bits, potential = _numbers(stream, 2)
        _require_close(bits, logit / log(2))
        _require_close(potential, logit)

    _expect(stream, b"\x03")
    for (a, b), root in zip(_EDGES, request.roots, strict=True):
        _expect(stream, _reference(2, f"cmp-{a}{b}-{root}"))
    _expect(stream, b"\x01" + _reference(7, _MODEL))
    _expect(
        stream,
        b"\x34development logistic model, no calibration guarantee"
        b"\x18conflicting registration\x08triad-v1\x03\x00\x01\x00\x02\x01\x02",
    )
    return (log(2) + fsum(logits), *logits, 0.0)


def _conditional_summary(stream: BytesIO, record: Evidence) -> None:
    _expect(stream, b"\x03" + pack("<3d", *record.marginal) + b"\x03")
    largest_tail = 0.0
    for p, q in zip(record.marginal, _numbers(stream, 3), strict=True):
        if not (sys.float_info.min <= p <= 1 and sys.float_info.min <= q <= 1):
            raise ValueError("Invalid T1 tails")
        _require_close(p + q, 1.0)
        largest_tail = max(largest_tail, min(p, q))

    # Each chain contributes at least (1 - 1e-10)/2 of the pooled mass.
    # Allow for binary64 roundoff in LI's sums, ratios and final subtraction.
    (gap,) = _numbers(stream, 1)
    bound = 2 * largest_tail / (1 - 1e-10) + 1e-14
    if not 0 <= gap <= min(1.0, bound):
        raise ValueError("Invalid T1 chain gap")


def _report(
    stream: BytesIO, record: Evidence, energies: tuple[float, ...]
) -> None:
    # Each retained world contributes 1/128. Its log target is a diagnostic,
    # never an additional weight in the empirical frequency.
    states = tuple(int(code) for code in record.draws)
    _expect(stream, b"\x80\x01" + b"".join(_WORLDS[i] for i in states))
    _expect(stream, b"\x80\x01")
    for state, value in zip(states, _numbers(stream, 128), strict=True):
        _require_close(value, energies[state])
    if not all(p > 0 for p in record.exact):
        raise ValueError("Incomplete T1 exact support")
    for probability, energy in zip(record.exact, energies, strict=True):
        _require_close(log(probability) - log(record.exact[-1]), energy)

    _conditional_summary(stream, record)
    # Reserved 9,792 work units and 12,608 bytes, no unresolved or noisy rows.
    _expect(stream, b"\xc0L\xc0b\x00\x00" + bytes.fromhex(record.revision))
    if stream.read(1):
        raise ValueError("Trailing T1 data")


def verify(
    wire: bytes, requests: tuple[Request, ...], evidence: tuple[Evidence, ...]
) -> None:
    """Check every archived occurrence against the ordered, trusted requests.

    The caller reconstructs the requests from the authorized projection and
    binds the decision scores to the verified frequencies and exact control.

    Raises:
        ValueError: A batch is malformed or any scientific field disagrees.
    """
    if (
        not 1 <= len(requests) == len(evidence) <= SUBJECTS
        or len(wire) > len(requests) * 66560
    ):
        raise ValueError("Invalid T1 batch bounds")
    for request in requests:
        anchor = request.anchor
        if (
            anchor.model != _MODEL
            or not re.fullmatch("[0-9a-f]{64}", anchor.pin)
            or len(request.roots) != 3
            or not all(re.fullmatch("[0-9a-f]{64}", v) for v in request.roots)
            or anchor.seed
            != int.from_bytes(
                tape("triad-v1", "sampler", anchor.pin)[:8], "big"
            )
        ):
            raise ValueError("Invalid T1 request")
    if decode(requests, wire) != evidence:
        raise ValueError("Invalid T1 receipt")
    source = BytesIO(wire)
    for request, record in zip(requests, evidence, strict=True):
        fields = source.readline(1025).removesuffix(b"\n").split(b"\t")
        if len(fields) != 21 or not all(
            re.fullmatch(rb"[0-9](?:\.[0-9]+)?e-?[0-9]+", raw)
            for raw in fields[13:]
        ):
            raise ValueError("Invalid T1 numeric encoding")
        stream = BytesIO(source.read(int(fields[12])))
        _manifest(stream, request)
        energies = _basis(stream, request)
        _report(stream, record, energies)
