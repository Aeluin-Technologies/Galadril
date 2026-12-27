"""Single-client and eight-client probes with complete private results."""

from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, replace
from time import monotonic_ns
from typing import TypeGuard

from eskg.capacity.corpus import Population
from eskg.capacity.projection import Database, connection
from eskg.capacity.queries import SQL, TARGET_MS, Request, execute
from eskg.capacity.resources import emit, percentiles

FIELDS = {
    "Node Type",
    "Relation Name",
    "Index Name",
    "Actual Rows",
    "Actual Loops",
    "Rows Removed by Filter",
    "Rows Removed by Index Recheck",
    "Shared Read Blocks",
    "Shared Hit Blocks",
    "Temp Read Blocks",
    "Temp Written Blocks",
}


def _mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, dict)


def _sequence(value: object) -> TypeGuard[Sequence[object]]:
    return isinstance(value, list)


def _plan(node: object) -> list[dict[str, object]]:
    if not _mapping(node):
        raise ValueError("Malformed PostgreSQL plan")
    result = [
        {k: v for k, v in node.items() if isinstance(k, str) and k in FIELDS}
    ]
    children = node.get("Plans", [])
    if not _sequence(children):
        raise ValueError("Malformed plan children")
    for child in children:
        result.extend(_plan(child))
    return result


def plans(conn: Database, frozen: list[Request]) -> dict[str, object]:
    """Collect actual node counts and index usage while discarding predicates."""
    evidence: dict[str, object] = {}
    for operation, query in SQL.items():
        by_stratum = {}
        for request in frozen:
            if request.stratum in by_stratum:
                continue
            with conn.transaction(force_rollback=True):
                result = conn.execute(
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + query,
                    request.params(operation),
                ).fetchone()
                if (
                    not result
                    or not _sequence(result[0])
                    or len(result[0]) != 1
                ):
                    raise ValueError("Missing analyzed plan")
                root = result[0][0]
                if not _mapping(root):
                    raise ValueError("Invalid plan root")
                by_stratum[request.stratum] = _plan(root["Plan"])
        evidence[operation] = by_stratum
    return evidence


@dataclass(frozen=True)
class Sample:
    """Synthetic request position and anonymous outcome counts only."""

    index: int
    stratum: str
    elapsed_ns: int
    counts: dict[str, int]


def iteration(
    port: int,
    data: Population,
    op: str,
    frozen: list[Request],
    clients: int,
    phase: int,
    new: bool,
) -> list[Sample]:
    """Execute one full pass in fixed client lanes."""

    def lane(index: int) -> list[Sample]:
        samples: list[Sample] = []
        with nullcontext(None) if new else connection(port) as pooled:
            for position in range(index, len(frozen), clients):
                request = frozen[position]
                if op == "revision":
                    # Disjoint, previously uncorrected slots across all six passes.
                    slot = phase * len(frozen) + position
                    request = replace(request, revision=slot + 1 + slot // 99)
                start = monotonic_ns()
                with (
                    connection(port) if pooled is None else nullcontext(pooled)
                ) as conn:
                    try:
                        counts = execute(conn, data, op, request)
                    except Exception as error:
                        print(
                            "Failed sample",
                            op,
                            clients,
                            phase,
                            position,
                            request.stratum,
                            monotonic_ns() - start,
                            type(error).__name__,
                            flush=True,
                        )
                        raise
                elapsed = monotonic_ns() - start
                category = request.stratum
                if op == "depth":
                    category = "single" if position % 2 == 0 else "alternative"
                if op == "revision":
                    category = "single"
                samples.append(Sample(position, category, elapsed, counts))
        return samples

    with ThreadPoolExecutor(max_workers=clients) as workers:
        return [s for group in workers.map(lane, range(clients)) for s in group]


def measure(
    port: int, data: Population, frozen: list[Request]
) -> dict[str, object]:
    """Use identical read cuts, one complete warmup and disjoint correction slots."""
    evidence: dict[str, object] = {}
    for operation, ceiling in TARGET_MS.items():
        for i, clients in enumerate((1, 8)):
            for step, state in enumerate(("new_client", "warmup", "warm")):
                name = f"{operation}-{clients}-{state}"
                start = monotonic_ns()
                samples = iteration(
                    port,
                    data,
                    operation,
                    frozen,
                    clients,
                    3 * i + step,
                    state == "new_client",
                )
                wall = monotonic_ns() - start
                if sorted(s.index for s in samples) != list(range(len(frozen))):
                    raise ValueError("Incomplete sample coverage")
                if state == "warmup":
                    continue
                times = percentiles([s.elapsed_ns for s in samples])
                strata = {}
                for label in sorted({s.stratum for s in samples}):
                    observations = [
                        s.elapsed_ns for s in samples if s.stratum == label
                    ]
                    strata[label] = {
                        "n": len(observations),
                        **percentiles(observations),
                    }
                aggregate = {
                    "n": len(samples),
                    "wall_ns": wall,
                    "per_second": len(samples) * 1e9 / wall,
                    "ceiling_ms": ceiling,
                    "observed_over_ceiling": times["p95"] > ceiling * 1_000_000,
                    "strata_ns": strata,
                    "largest_response": vars(
                        max(samples, key=lambda s: s.counts["rows"])
                    ),
                    "slowest": vars(max(samples, key=lambda s: s.elapsed_ns)),
                    "latency_ns": times,
                }
                evidence[name] = aggregate
                emit(
                    name,
                    {
                        "summary": aggregate,
                        "samples": [vars(s) for s in samples],
                    },
                )
                print(name, aggregate, flush=True)
    return evidence
