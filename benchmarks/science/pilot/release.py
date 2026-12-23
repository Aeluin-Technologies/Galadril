"""Private release lookup and exact observation cuts for connector replay."""

import sys
from collections.abc import Iterator
from hashlib import sha256
from itertools import islice
from pathlib import Path

from science import causrca, rivers
from science.contracts import Observation
from science.store import Dataset, materialize
from science.transport import Chunk

_ROOT = Path(__file__).resolve().parents[1]
_LOCKS = {
    "causrca": _ROOT / "causrca/lock.json",
    "rivers": _ROOT / "rivers/lock.json",
}


def release(dataset: str, cache: Path) -> Path:
    """Resolve the only reviewed input for this pilot."""
    lock = Dataset.model_validate_json(_LOCKS[dataset].read_bytes())
    if lock.dataset != dataset or len(lock.artifacts) != 1:
        raise ValueError("Inconsistent release")
    return materialize(lock.artifacts[0], cache)


def segment(
    rows: Iterator[Observation], offset: int, count: int
) -> tuple[Observation, ...]:
    """Fail on truncation or any mismatch with the requested source indices."""
    if not 0 <= offset <= 10_000_000 or not 1 <= count <= 65536:
        raise ValueError("Invalid source interval")
    result = tuple(islice(rows, offset, offset + count))
    if len(result) != count or any(
        r.index != offset + i for i, r in enumerate(result)
    ):
        raise ValueError("Incomplete source interval")
    return result


def main(args: list[str]) -> None:
    """Fetch one release or stream only the blind projection to stdout."""
    if len(args) == 3 and args[0] == "fetch":
        print(release(args[1], Path(args[2])).name)
        return
    if len(args) != 6 or args[0] not in ("csv", "envelope"):
        raise ValueError(
            "Expected csv|envelope DATASET CACHE SELECTION OFFSET COUNT"
        )
    mode, dataset, cache, selection, offset, count = args
    source = release(dataset, Path(cache))
    read = {"causrca": causrca.observations, "rivers": rivers.observations}[
        dataset
    ]
    rows = segment(read(source, selection), int(offset), int(count))
    payload = Chunk(rows, envelope=mode == "envelope").payload
    print(
        f"bytes={len(payload)} sha256={sha256(payload).hexdigest()}",
        file=sys.stderr,
    )
    sys.stdout.buffer.write(payload)


if __name__ == "__main__":
    main(sys.argv[1:])
