"""Paired cold-start and warm PostgreSQL buffers in one disposable Firecracker fixture."""

from dataclasses import replace
from time import monotonic_ns

import psycopg
from eskg.capacity.corpus import Population
from eskg.capacity.measurements import Sample, _iteration
from eskg.capacity.projection import Database, connection
from eskg.capacity.queries import TARGET_MS, Request, execute
from eskg.capacity.resources import emit, percentiles, sample


def verify_residency(state: str, relations: int, pages: int) -> None:
    """Refuse a missing relation or an unverified cache state."""
    if relations != 10 or not (
        (state == "cold" and pages == 0) or (state == "warm" and pages > 0)
    ):
        raise ValueError("Unexpected projection buffer residency")


def _pages(admin: Database, state: str) -> int:
    result = admin.execute("""
        SELECT (SELECT count(*) FROM fixture_files),count(*)
        FROM cache_probe.pg_buffercache b
        JOIN fixture_files f ON b.relfilenode=pg_relation_filenode(f.oid)
        WHERE b.reldatabase=(SELECT oid FROM pg_database WHERE datname=current_database())
    """).fetchone()
    if result is None:
        raise ValueError("Missing buffer evidence")
    relations, pages = result
    if not isinstance(relations, int) or not isinstance(pages, int):
        raise ValueError("Non-integer buffer count")
    verify_residency(state, relations, pages)
    return pages


def _prepare(admin: Database) -> None:
    admin.execute("SET search_path=pg_catalog,pg_temp")
    admin.execute("SET statement_timeout='30s'")
    admin.execute("CREATE SCHEMA cache_probe")
    admin.execute("CREATE EXTENSION pg_buffercache WITH SCHEMA cache_probe")
    admin.execute("""
        CREATE TEMP TABLE fixture_files AS
        WITH base AS (SELECT oid FROM pg_class WHERE relnamespace='public'::regnamespace
            AND relname IN ('cap_entity','cap_fact','cap_support','cap_change')
            AND relkind='r' AND relowner='galadril_app'::regrole)
        SELECT oid FROM base UNION ALL
        SELECT indexrelid FROM pg_index JOIN base ON indrelid=base.oid
    """)
    admin.execute("CHECKPOINT")


def _reset(admin: Database) -> None:
    admin.execute("""
        SELECT cache_probe.pg_buffercache_evict_relation(oid::regclass)
        FROM fixture_files
    """)


def _individual(
    admin: Database,
    port: int,
    data: Population,
    frozen: list[Request],
    operation: str,
    ceiling: int,
) -> None:
    samples: dict[str, list[Sample]] = {"cold": [], "warm": []}
    residency: list[int] = []
    before = sample()
    with connection(port) as conn:
        for index, request in enumerate(frozen):
            _reset(admin)
            for phase, state in enumerate(("cold", "warm")):
                if operation == "revision":
                    slot = phase * len(frozen) + index
                    request = replace(request, revision=slot + 1 + slot // 99)
                pages = _pages(admin, state)
                if state == "warm":
                    residency.append(pages)
                start = monotonic_ns()
                counts = execute(conn, data, operation, request)
                elapsed = monotonic_ns() - start
                samples[state].append(
                    Sample(index, request.stratum, elapsed, counts)
                )
    after = sample()
    for state, rows in samples.items():
        name = f"{operation}-1-{state}"
        latency = percentiles([s.elapsed_ns for s in rows])
        aggregate = {
            "n": len(rows),
            "min_start_pages": 0 if state == "cold" else min(residency),
            "latency_ns": latency,
            "ceiling_ms": ceiling,
            "observed_over_ceiling": latency["p95"] > ceiling * 1_000_000,
            "slowest": vars(max(rows, key=lambda s: s.elapsed_ns)),
        }
        emit(
            name,
            {
                "summary": aggregate,
                "pair_before": before,
                "pair_after": after,
                "warm_pages": residency,
                "samples": [vars(s) for s in rows],
            },
        )
        print(name, aggregate, flush=True)


def paired(port: int, data: Population, frozen: list[Request]) -> None:
    """Reset only fixture buffers. Run both passes with ordinary application clients."""
    if not 0 < port <= 65535:
        raise ValueError("Invalid fixture port")
    with psycopg.connect(
        host="127.0.0.1",
        port=port,
        user="postgres",
        password="postgres",
        dbname="galadril_dev",
        connect_timeout=10,
        autocommit=True,
    ) as admin:
        _prepare(admin)
        for operation, ceiling in TARGET_MS.items():
            _individual(admin, port, data, frozen, operation, ceiling)
            clients = 8
            _reset(admin)
            for phase, state in enumerate(("cold", "warm"), start=2):
                name = f"{operation}-{clients}-{state}"
                before = sample()
                pages = _pages(admin, state)
                start = monotonic_ns()
                rows = _iteration(
                    port, data, operation, frozen, clients, phase, False
                )
                wall = monotonic_ns() - start
                after = sample()
                end_pages = _pages(admin, "warm")
                if sorted(s.index for s in rows) != list(range(len(frozen))):
                    raise ValueError("Incomplete paired cache pass")
                latency = percentiles([s.elapsed_ns for s in rows])
                aggregate = {
                    "n": len(rows),
                    "start_pages": pages,
                    "end_pages": end_pages,
                    "wall_ns": wall,
                    "latency_ns": latency,
                    "ceiling_ms": ceiling,
                    "observed_over_ceiling": latency["p95"]
                    > ceiling * 1_000_000,
                    "slowest": vars(max(rows, key=lambda s: s.elapsed_ns)),
                }
                emit(
                    name,
                    {
                        "summary": aggregate,
                        "before": before,
                        "after": after,
                        "samples": [vars(s) for s in rows],
                    },
                )
                print(name, aggregate, flush=True)
