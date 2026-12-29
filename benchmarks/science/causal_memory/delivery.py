"""Independent flat and ESKG delivery of a closed synthetic claim history.

The fixture supplies both the complete archive and its one denied source.
Neither reader issues a grant, ranks mechanisms or resolves disagreements.
"""

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

_LIMIT = 16_384
_PEER = "benchmarks/science/causal_memory/peer/peer"
_TOKEN = re.compile(rb"[a-z][a-z0-9_]{0,31}")
_PREDICATES = (b"edge", b"relation", b"invariant", b"candidate", b"observe")


def _number(raw: bytes, maximum: int) -> int:
    if not re.fullmatch(rb"[1-9][0-9]{0,2}", raw) or int(raw) > maximum:
        raise ValueError("Invalid history coordinate")
    return int(raw)


@dataclass(frozen=True, slots=True)
class _Revision:
    """One validated event with its original bytes for lossless delivery."""

    generation: int
    key: bytes
    retired: bool
    claim: tuple[bytes, ...]
    begin: int
    end: int
    source: bytes
    raw: bytes


def _parse(raw: bytes) -> _Revision:
    fields = raw.split(b"\t")
    (
        generation,
        key,
        op,
        predicate,
        left,
        right,
        context,
        sign,
        lo,
        hi,
        source,
    ) = fields
    begin = _number(lo, 101)
    end = _number(hi, 101)
    if (
        op not in (b"put", b"drop")
        or predicate not in _PREDICATES
        or sign not in (b"pos", b"neg")
        or begin >= end
        or source == b"none"
        or not all(
            _TOKEN.fullmatch(value)
            for value in (key, left, right, context, source)
        )
    ):
        raise ValueError("Invalid history event")
    return _Revision(
        _number(generation, 8),
        key,
        op == b"drop",
        tuple(fields[3:10]),
        begin,
        end,
        source,
        raw,
    )


def _validate(rows: tuple[_Revision, ...]) -> None:
    latest: dict[bytes, _Revision] = {}
    last = (0, b"")
    for row in rows:
        order = (row.generation, row.key)
        if order <= last or row.generation > last[0] + 1:
            raise ValueError("Invalid archive order")
        previous = latest.get(row.key)
        if previous is None:
            if row.generation != 1 or row.retired:
                raise ValueError("Missing initial claim")
        elif previous.retired or (
            row.retired
            and (row.claim != previous.claim or row.source == previous.source)
        ):
            raise ValueError("Invalid retirement history")
        latest[row.key] = row
        last = order


def read_flat(payload: bytes) -> bytes:
    """Replay the historical prefix independently of the journal.

    Args:
        payload: ASCII TSV header and up to 64 ordered synthetic revisions.

    Returns:
        Exact live rows in key order after the half-open valid-time filter.
        An authorized empty selection is represented by empty bytes.

    Raises:
        ValueError: Invalid archive, including any malformed future event.
        PermissionError: A source in the selected prefix is denied.
    """
    if (
        type(payload) is not bytes
        or len(payload) > _LIMIT
        or not payload.endswith(b"\n")
    ):
        raise ValueError("Invalid history frame")
    header, *body = payload[:-1].split(b"\n")
    position, instant, denied = header.split(b"\t")
    if not _TOKEN.fullmatch(denied) or not 1 <= len(body) <= 64:
        raise ValueError("Invalid history header or size")
    cut = _number(position, 8)
    valid = _number(instant, 100)
    rows = tuple(_parse(line) for line in body)
    _validate(rows)
    if cut > rows[-1].generation:
        raise ValueError("Unavailable history cut")

    heads: dict[bytes, _Revision] = {}
    for row in rows:
        if row.generation > cut:
            break
        if row.source == denied:
            raise PermissionError("History refused")
        heads[row.key] = row
    return b"".join(
        head.raw + b"\n"
        for _, head in sorted(heads.items())
        if not head.retired and head.begin <= valid < head.end
    )


def read_journal(payload: bytes) -> bytes:
    """Request a single complete selection from the test-only Rust peer.

    Args:
        payload: The same bounded synthetic TSV frame as for flat replay.

    Returns:
        The peer's authorized bytes, including an empty successful selection.

    Raises:
        PermissionError: Input outside the profile or a closed peer refusal.
        RuntimeError: Process, timeout or protocol failure.
    """
    if type(payload) is not bytes or len(payload) > _LIMIT:
        raise PermissionError("History refused")
    try:
        result = subprocess.run(
            [str(Path.cwd() / _PEER)],
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
            env={},
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError("History peer unavailable") from None
    if result.returncode == 1 and not result.stdout:
        raise PermissionError("History refused")
    if (
        result.returncode != 0
        or len(result.stdout) > _LIMIT
        or (result.stdout and not result.stdout.endswith(b"\n"))
    ):
        raise RuntimeError("History delivery failed")
    return result.stdout
