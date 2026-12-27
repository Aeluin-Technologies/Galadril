"""Public raw Madrid seed and query exercise on a disposable Linux worker."""

import json
import os
import resource
from dataclasses import asdict
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from eskg.download import fetch
from eskg.gtfs.materialize import triples
from eskg.gtfs.oxigraph import engine, execute, rules
from eskg.gtfs.queries import bind
from eskg.gtfs.scenarios import RATES, Feed, Operation, edits, reconcile
from eskg.gtfs.seed import Tables, fixture, required, seed
from eskg.gtfs.source import (
    ARCHIVE,
    ARCHIVE_SHA,
    COMMIT,
    QUERIES,
    inspect_archive,
    inventory,
)
from eskg.gtfs.successor import expand


def _record(event: str, **fields: object) -> None:
    print(json.dumps({"event": event, **fields}, sort_keys=True), flush=True)


def _edits(tables: Tables) -> None:
    base = fixture(tables)
    base.validate()
    for op in Operation:
        for rate in RATES:
            case = edits(base, op, rate)
            successor = expand(tables, case)
            if rate == 0 and successor != tables:
                raise ValueError("No-op modified source rows")
            for feed in Feed:
                reconcile(base, case, feed)
            _record(
                "projection",
                operation=op,
                percent=rate,
                eligible=len(base.calendar)
                if op == Operation.MODIFY
                else len(base.routes),
                selected=case.selected,
                degenerate=case.degenerate,
                deltas=len(case.events),
                row_counts={
                    name: len(rows) for name, rows in successor.items()
                },
                routes=len(case.after.routes),
                services=len(case.after.calendar),
                trips=len(case.after.trips),
                sha256=sha256(json.dumps(case.events).encode()).hexdigest(),
            )


def _disk(root: Path, phase: str) -> None:
    stats = os.statvfs(root)
    usage = resource.getrusage(resource.RUSAGE_SELF)
    _record(
        "process",
        phase=phase,
        peak_rss_kib=usage.ru_maxrss,
        system_s=usage.ru_stime,
        user_s=usage.ru_utime,
        in_blocks=usage.ru_inblock,
        out_blocks=usage.ru_oublock,
    )
    _record(
        "scratch",
        phase=phase,
        device=root.stat().st_dev,
        available_bytes=stats.f_bavail * stats.f_frsize,
        capacity_bytes=stats.f_blocks * stats.f_frsize,
    )


def run(root: Path) -> None:
    """Materialize the pinned raw seed and execute the official SELECT templates."""
    _disk(root, "initial")
    archive = root / "gtfs.zip"
    digest = fetch(ARCHIVE, archive, max_bytes=64 << 20, sha256=ARCHIVE_SHA)
    members = inspect_archive(archive, inventory())
    _disk(root, "source")
    archive.unlink()
    _record("source", revision=COMMIT, archive=digest, profile="raw-mysql-seed")
    tables = seed(members["generation/mysql_data/dump-gtfs-new.sql"])
    _record(
        "tables",
        counts={name: len(rows) for name, rows in tables.items()},
        fields={name: sorted(rows[0]) for name, rows in tables.items() if rows},
    )
    library = engine(root)
    _disk(root, "engine")
    mapping = root / "rules.ttl"
    mapping.write_bytes(members["mappings/gtfs-csv.rml.ttl"])
    compiled = rules(library.Store(), mapping)
    _record("rules", count=len(compiled))
    start = perf_counter_ns()
    path = root / "seed.nt"
    h = sha256()
    with path.open("xb") as output:
        for line in triples(tables, compiled):
            raw = (line + "\n").encode()
            output.write(raw)
            h.update(raw)
    elapsed = perf_counter_ns() - start
    _disk(root, "materialized")
    store = library.Store()
    start = perf_counter_ns()
    store.load(path=str(path))
    _record(
        "materialization",
        bytes=path.stat().st_size,
        sha256=h.hexdigest(),
        triples=len(store),
        emission_ns=elapsed,
        load_ns=perf_counter_ns() - start,
    )
    path.unlink()
    _disk(root, "loaded")
    if not len(store):
        raise ValueError("Empty GTFS graph")
    agency = min(required(r, "agency_id") for r in tables["AGENCY"])
    route = min(required(r, "route_id") for r in tables["ROUTES"])
    first = min(
        date.fromisoformat(required(r, "start_date"))
        for r in tables["CALENDAR"]
    )
    day = (first + timedelta(days=1)).isoformat()
    _record("parameters", agency=agency, route=route, day=day)
    refused: list[str] = []
    for name in QUERIES:
        query = bind(members[name].decode("utf-8-sig"), agency, route, day)
        try:
            answer = execute(store, query)
        except SyntaxError:
            refused.append(name)
            _record("query_syntax_error", name=name)
        else:
            _record("query", name=name, **asdict(answer))
    _edits(tables)
    _disk(root, "completed")
    if refused:
        raise ValueError("Official queries rejected: " + ", ".join(refused))


if __name__ == "__main__":
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as temporary:
        run(Path(temporary))
