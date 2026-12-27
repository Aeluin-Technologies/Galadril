"""Run privately under the Rust test's disposable application fixture."""

import sys
import traceback
from pathlib import Path
from time import monotonic_ns

from eskg.capacity.cache import paired
from eskg.capacity.corpus import DIGEST, acquire, fixture, github
from eskg.capacity.measurements import measure, plans
from eskg.capacity.projection import ancestry, change, connection, load, verify
from eskg.capacity.queries import requests
from eskg.capacity.resources import emit, sample


def run(mode: str, port: int) -> None:
    """Fail on any incorrect count, plan, comparison or durable effect."""
    if mode not in ("github", "smoke", "github_cache", "smoke_cache"):
        raise ValueError("Unknown population")
    full = mode.removesuffix("_cache") == "github"
    count = 1000 if full else 8
    resources = {"start": sample()}
    print("Worker resources", resources["start"], flush=True)
    source = acquire() if full else None
    start = monotonic_ns()
    try:
        data = github(source) if source else fixture()
    finally:
        if source:
            source.unlink(missing_ok=True)
    parsed = monotonic_ns()
    with connection(port, loading=True) as conn:
        load(conn, data)
        loaded = monotonic_ns()
        resources["loaded"] = sample()
        first = verify(conn, data, 1)
        checked = monotonic_ns()
        change(conn, len(data.events))
        updated = monotonic_ns()
        resources["updated"] = sample()
        second = verify(conn, data, 2)
        ingestion = {
            "population": mode,
            "source_sha256": DIGEST if full else None,
            "parse_ns": parsed - start,
            "indexed_commit_ns": loaded - parsed,
            "through_first_verification_ns": checked - start,
            "initial_over_1800s": checked - start >= 1800 * 10**9,
            "revision_count": len(data.events) // 100,
            "revision_commit_check_ns": updated - checked,
            "revision_over_180s": updated - checked >= 180 * 10**9,
            "initial": first,
            "after": second,
            "resources": resources,
            "envelope_confirmed": False,
            "cold_database": "see verified per-pass residency"
            if mode.endswith("_cache")
            else "unavailable",
        }
        emit("ingestion", ingestion)
        print(
            "capacity",
            mode,
            first,
            second,
            checked - start,
            updated - checked,
            flush=True,
        )
        ancestry(conn, count)
        frozen = requests(data, count)
        _ = data.outgoing, data.incoming, data.outgoing_pairs
        emit("plans", plans(conn, frozen))
    if mode.endswith("_cache"):
        paired(port, data, frozen)
        with connection(port) as conn:
            if conn.execute(
                "SELECT count(*) FROM cap_change WHERE version=3 AND corrected"
            ).fetchone() != (4 * count,):
                raise ValueError("Incomplete paired revisions")
        emit("cache-finished", sample())
        return
    evidence = measure(port, data, frozen)
    with connection(port) as conn:
        if conn.execute(
            "SELECT count(*) FROM cap_change WHERE version=3 AND corrected"
        ).fetchone() != (6 * count,):
            raise ValueError("Incomplete small revisions")
    resources["finished"] = sample()
    emit(
        "capacity",
        {
            "ingestion": ingestion,
            "measurements": evidence,
            "resources": resources,
        },
    )


if __name__ == "__main__":
    try:
        run(sys.argv[1], int(sys.argv[2]))
    except Exception as error:
        frames = [
            f"{Path(item.filename).name}@{item.lineno}"
            for item in traceback.extract_tb(error.__traceback__)
            if Path(item.filename).name
            in {
                "measurements.py",
                "client.py",
                "cache.py",
                "corpus.py",
                "projection.py",
                "queries.py",
                "resources.py",
            }
        ]
        print("Capacity failure", type(error).__name__, frames, flush=True)
        emit(
            "failure",
            {
                "error": type(error).__name__,
                "frames": frames,
                "resources": sample(),
            },
        )
        raise RuntimeError(
            f"Capacity control failed: {type(error).__name__}"
        ) from None
