"""Freeze allocations without evaluation outcomes or expert answers."""

import json
import re
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from science.causrca_eval.checks import active_alarms
from science.causrca_eval.runner import (
    bound_response,
    decode_ranking,
    read_projection,
)
from science.causrca_eval.triage_score import Cell, Ranking, Shares, allocation

COUNTS = (13, 6, 6, 33, 5, 3, 26, 3, 5)
PARTITIONS = ("train", "validation", "test")
PROVIDERS = ("G", "P")


@dataclass(frozen=True)
class Prefix:
    """One anonymous diagnosis and observed alarms up to its cutoff."""

    digest: str
    ranking: Ranking
    alarms: frozenset[str] | None

    @property
    def stratum(self) -> int:
        """Zero denotes either no alarm or an ambiguous final state."""
        return min(2, len(self.alarms or ()))


class Fit(BaseModel):
    """Fixed order of estimates for the two eligible alarm counts."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    graph: tuple[Cell | None, Cell | None]
    official: tuple[Cell | None, Cell | None]

    def forecast(self, provider: str, stratum: int) -> Cell | None:
        """Use only the current stratum. Never borrow another provider's estimate."""
        if provider not in PROVIDERS or stratum not in (0, 1, 2):
            raise ValueError("Invalid advice provider")
        cells = self.graph if provider == "G" else self.official
        return cells[stratum - 1] if stratum else None


def check_blind(root: Path) -> None:
    """Reject an evaluation layout with archive, training or expert inputs."""
    if (root.parent / "machine.zip").exists():
        raise PermissionError("Unexpected archive")
    allowed = {str(i) for i in range(9) if i % 3}
    if any(
        entry.name not in allowed | {f"{n}.out" for n in allowed}
        for entry in root.iterdir()
    ):
        raise PermissionError("Out-of-role batch")
    for n in allowed:
        folder = root / n
        if folder.exists() and any(
            x.name not in {f"case{i:03}.csv" for i in range(COUNTS[int(n)])}
            for x in folder.iterdir()
        ):
            raise PermissionError("Unexpected input in autonomous batch")


def read(path: Path) -> bytes:
    """Resolve the launcher's fixed runfiles links and enforce the input bound."""
    return read_projection(path.resolve(strict=True))


def autonomous(root: Path, batch: int) -> tuple[Prefix, ...]:
    """Bind the unmodified autonomous response to each current prefix."""
    responses = read(root / f"{batch}.out").splitlines()
    result: list[Prefix] = []
    for i, line in zip(range(COUNTS[batch]), responses, strict=True):
        raw = read(root / str(batch) / f"case{i:03}.csv")
        digest = sha256(raw).hexdigest()
        ranking = decode_ranking(bound_response(line, i, False, digest))
        result.append(Prefix(digest, ranking, active_alarms(raw)))
    return tuple(result)


def schedule(
    current: tuple[int, ...], model: Fit, provider: str, capacity: int
) -> dict[str, Shares]:
    """Compute one common batch allocation before any subgroup reporting."""
    estimates = tuple(model.forecast(provider, p) for p in current)
    return allocation(
        tuple(bool(p) for p in current),
        tuple(c.gain if c else None for c in estimates),
        capacity,
    )


def roster(items: tuple[Prefix, ...]) -> str:
    """Commit to the entire autonomous view without forwarding any case identifiers."""
    if len(items) != 14:
        raise ValueError("Invalid advice roster")
    rows = sorted(json.dumps((p.digest, p.ranking, p.stratum)) for p in items)
    digest = sha256("\n".join(rows).encode()).hexdigest()
    counts = tuple(str(sum(p.stratum == k for p in items)) for k in range(3))
    return " ".join((digest, *counts))


def project(root: Path) -> bytes:
    """Pool within a split and remove subsystem order before planning."""
    check_blind(root)
    return "".join(
        roster(tuple(p for i in range(s, 9, 3) for p in autonomous(root, i)))
        + "\n"
        for s in (1, 2)
    ).encode("ascii")


def seal(pooled: bytes, training: bytes) -> bytes:
    """Bind every action and tie probability to its training release and inputs."""
    model = Fit.model_validate_json(training)
    lines = [sha256(training).hexdigest()]
    batches = pooled.decode("ascii").splitlines()
    if len(batches) != 2:
        raise ValueError("Expected validation and test")
    for line in batches:
        if not re.fullmatch(r"[a-f0-9]{64}(?: (?:[0-9]|1[0-4])){3}", line):
            raise ValueError("Malformed advice roster")
        items = tuple(
            i for i, n in enumerate(line.split()[1:]) for _ in range(int(n))
        )
        if len(items) != 14:
            raise ValueError("Invalid advice roster")
        lines.append(line)
        for provider in PROVIDERS:
            for k in range(15):
                entries = schedule(items, model, provider, k)
                lines.append(
                    json.dumps(
                        (
                            provider,
                            k,
                            {a: list(map(str, b)) for a, b in entries.items()},
                        )
                    )
                )
    return ("\n".join(lines) + "\n").encode()


if __name__ == "__main__":
    if len(sys.argv) == 2:
        sys.stdout.buffer.write(project(Path(sys.argv[1])))
    else:
        sys.stdout.buffer.write(
            seal(read(Path(sys.argv[1])), read(Path(sys.argv[2])))
        )
