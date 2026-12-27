"""Project a fixed baseline cohort and an independent membership oracle."""

import hashlib
from datetime import datetime

from eskg.incrml.materialize import Snapshot


def transcript(history: tuple[Snapshot, ...]) -> bytes:
    """Commit initial keys, then transmit presence and change masks plus value hashes."""
    first = history[0].records

    def rank(key: bytes) -> bytes:
        return hashlib.sha256(b"incrml-gol-v1\0" + key).digest()

    keys = sorted(first, key=lambda key: (rank(key), key))[:16]
    if len(keys) != 16:
        raise ValueError("Insufficient baseline coverage")
    print(
        f"cohort_sha256={hashlib.sha256(b''.join(rank(key) for key in keys)).hexdigest()}",
        flush=True,
    )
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


def latest(frame: Snapshot) -> Snapshot:
    """Choose one current measurement per station without observing future frames."""
    selected: dict[bytes, tuple[datetime, bytes]] = {}
    tied: set[bytes] = set()
    for key, value in frame.records.items():
        station, _, time = key.partition(b"\x00")
        try:
            stamp = datetime.fromisoformat(time.decode("ascii"))
        except ValueError:
            raise ValueError("Invalid KMI measurement timestamp") from None
        before = selected.get(station)
        if before is None or stamp > before[0]:
            selected[station] = (stamp, value)
            tied.discard(station)
        elif stamp == before[0]:
            tied.add(station)
    if tied:
        raise ValueError("Ambiguous latest reading")
    return Snapshot(
        frame.version, {station: pair[1] for station, pair in selected.items()}
    )
