"""Project a fixed baseline cohort and an independent membership oracle."""

import hashlib

from eskg.incrml.materialize import Snapshot


def transcript(history: tuple[Snapshot, ...]) -> bytes:
    """Commit initial keys, then transmit presence and change masks plus value hashes."""
    first = history[0].records

    def rank(key: bytes) -> bytes:
        return hashlib.sha256(b"incrml-gol-v1\0" + key).digest()

    keys = sorted(first, key=lambda key: (rank(key), key))[:16]
    if len(keys) != 16:
        raise ValueError("Insufficient baseline coverage")
    lines = [" ".join(rank(key).hex() for key in keys)]
    for frame in history:
        present = changed = 0
        values: list[str] = []
        for i, key in enumerate(keys):
            if key not in frame.records:
                values.append("-")
                continue
            present |= 1 << i
            value = frame.records[key]
            if value != first[key]:
                changed |= 1 << i
            values.append(hashlib.sha256(value).hexdigest())
        lines.append(" ".join([str(present), str(changed), *values]))
    print(
        f"selected=16 baseline={len(first)} versions={len(history)}", flush=True
    )
    return ("\n".join(lines) + "\n").encode("ascii")
