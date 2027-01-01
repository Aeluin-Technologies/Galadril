"""Blind paired views of the same anonymous, authorized diagnosis prefix."""

import json
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from amarth.knowledge.chronology import Publication, Ranking, Support, inspect

from science.causrca import alias
from science.causrca.channels import CHANNELS
from science.causrca_eval.clock_oracle import verify_clock
from science.causrca_eval.runner import (
    bound_response,
    decode_ranking,
    projected_changes,
)
from science.causrca_eval.triage_plan import (
    COUNTS,
    autonomous,
    check_blind,
    read,
)
from science.files import exclusive_writer

_ALARMS = frozenset(alias(k) for k, kind in CHANNELS.items() if kind == "Alarm")


@dataclass(frozen=True)
class Pair:
    """Commit to the two answers and both deterministic reconciliations."""

    source: str
    view: str
    support: Support
    second: Ranking
    stable: Ranking
    tail: Ranking


def project(raw: bytes, initial: Ranking) -> tuple[Support, bytes]:
    """Keep alarm rows and original bytes of strictly earlier publications."""
    events: tuple[Publication, ...] = tuple(
        (int(when * 1000), name, name in _ALARMS)
        for when, name, _ in projected_changes(raw)
    )
    plan = inspect(initial, events)
    if plan.cut is None or not plan.masked:
        return plan, raw
    cut = plan.cut
    header, *rows = raw.splitlines(keepends=True)
    view = header + b"".join(
        line
        for line, (when, _, alarm) in zip(rows, events, strict=True)
        if alarm or when < cut
    )
    return plan, view


def prepare(root: Path, batch: int) -> None:
    """Write one complete batch with no access to expert inputs or labels."""
    directory = root / "batches"
    check_blind(directory)
    if not 0 <= batch < len(COUNTS) or batch % 3 == 0:
        raise ValueError("Expected evaluation batch")
    for i, current in enumerate(autonomous(directory, batch)):
        name = f"case{i:03}.csv"
        raw = read(directory / str(batch) / name)
        _, view = project(raw, current.ranking)
        with exclusive_writer(root / "clock" / str(batch) / name) as sink:
            sink.write(view)


def paired(root: Path, batch: int) -> tuple[Pair, ...]:
    """Verify worker modes, complete inputs, exact clocks and answer order."""
    directory = root / "batches"
    lines = read(root / "clock" / f"{batch}.out").splitlines()
    result: list[Pair] = []
    for i, (current, response) in enumerate(
        zip(autonomous(directory, batch), lines, strict=True)
    ):
        name = f"case{i:03}.csv"
        raw = read(directory / str(batch) / name)
        support, view = project(raw, current.ranking)
        digest = sha256(view).hexdigest()
        if sha256(raw).hexdigest() != current.digest or view != read(
            root / "clock" / str(batch) / name
        ):
            raise ValueError("Changed anonymous prefix")
        second = decode_ranking(bound_response(response, i, False, digest))
        stable, tail = support.complete(second)
        verify_clock(raw, view, current.ranking, second, stable, tail)
        result.append(
            Pair(current.digest, digest, support, second, stable, tail)
        )
    return tuple(result)


def commitment(pairs: tuple[Pair, ...]) -> bytes:
    """Bind all blind evaluation decisions, without releasing them."""
    if len(pairs) != 28:
        raise ValueError("Incomplete paired replay")
    rows = tuple(
        (p.source, p.view, p.support.initial, p.second, p.stable, p.tail)
        for p in pairs
    )
    return (
        sha256(json.dumps(rows, separators=(",", ":")).encode())
        .hexdigest()
        .encode("ascii")
    )


def decisions(root: Path) -> tuple[Pair, ...]:
    """Return both splits in the same fixed order as the historical grader."""
    return tuple(
        p for s in (1, 2) for b in range(s, 9, 3) for p in paired(root, b)
    )


if __name__ == "__main__":
    path = Path(sys.argv[1])
    if len(sys.argv) == 3:
        prepare(path, int(sys.argv[2]))
    else:
        check_blind(path / "batches")
        sys.stdout.buffer.write(commitment(decisions(path)))
