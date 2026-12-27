"""Full, ordered, independently checked query contracts for the capacity projection."""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import islice
from typing import LiteralString

import numpy as np
from eskg.capacity.corpus import Population
from eskg.capacity.projection import Database

TARGET_MS = {
    "entity": 100,
    "one": 150,
    "snapshot": 250,
    "depth": 1000,
    "revision": 500,
    "two": 500,
}
SQL: dict[str, LiteralString] = {
    "entity": "SELECT id,kind FROM cap_entity WHERE tenant='capacity' AND id=%s",
    "one": """SELECT occurrence,instant,src,dst,relation FROM cap_fact
             WHERE tenant='capacity' AND (src=%s OR dst=%s) ORDER BY occurrence""",
    "two": """WITH frontier AS MATERIALIZED (
                 SELECT occurrence,dst,min(occurrence) OVER (PARTITION BY dst) AS exemplar
                 FROM cap_fact WHERE tenant='capacity' AND src=%s
             )
             SELECT a.occurrence,a.exemplar,b.paths FROM frontier a
             LEFT JOIN LATERAL (
                 SELECT string_agg(int8send(occurrence) || int8send(dst),
                                   ''::bytea ORDER BY occurrence) AS paths
                 FROM cap_fact WHERE a.occurrence=a.exemplar
                     AND tenant='capacity' AND src=a.dst OFFSET 0
             ) b ON true
             ORDER BY a.occurrence""",
    "snapshot": """SELECT f.occurrence,f.instant,f.src,f.dst,f.relation,COALESCE(c.version,1)
             FROM cap_fact f LEFT JOIN LATERAL (
                 SELECT version FROM cap_change WHERE tenant='capacity'
                   AND occurrence=f.occurrence AND version<=%s ORDER BY version DESC LIMIT 1
             ) c ON true WHERE f.tenant='capacity' AND (f.src=%s OR f.dst=%s)
             AND f.instant<=%s ORDER BY f.occurrence""",
    "depth": """WITH RECURSIVE paths(depth,parent) AS (
               SELECT 1,parent FROM cap_support WHERE tenant='capacity' AND child=%s
               UNION ALL SELECT p.depth+1,s.parent FROM paths p
                 CROSS JOIN LATERAL (
                   SELECT parent FROM cap_support WHERE tenant='capacity' AND child=p.parent OFFSET 0
                 ) s WHERE p.depth<20
             ) SELECT depth,parent FROM paths ORDER BY depth,parent""",
    "revision": """INSERT INTO cap_change VALUES ('capacity',%s,3,true)
                  RETURNING occurrence,version,corrected::integer""",
}


@dataclass(frozen=True)
class Request:
    """Source key and controlled valid, knowledge and ancestry cuts."""

    key: int
    valid: int
    known: int
    root: int
    revision: int
    stratum: str

    def params(self, operation: str) -> tuple[int, ...]:
        """Bind only integer values to fixed SQL."""
        if operation == "one":
            return self.key, self.key
        if operation == "snapshot":
            return self.known, self.key, self.key, self.valid
        if operation == "depth":
            return (self.root,)
        if operation == "revision":
            return (self.revision,)
        return (self.key,)


def requests(data: Population, count: int) -> list[Request]:
    """Freeze a reproducible blend of hits by incidence rank and misses."""
    order = np.argsort(-data.degrees[:, 2], kind="stable")
    size = len(order)
    frozen = []
    for i in range(count):
        bucket = i % 10
        if bucket == 0:
            key, label = -1 - i, "miss"
        else:
            if bucket == 1:
                rank, label = (i // 10) % max(1, size // 1000), "hub"
            elif bucket <= 4:
                rank, label = (i * 7919) % max(1, size // 10), "high"
            else:
                rank, label = (
                    size // 10 + (i * 7919) % (size - size // 10),
                    "ordinary",
                )
            key = int(data.nodes[order[rank], 0])
        valid = int(data.events[len(data.events) * (1 + i % 3) // 3 - 1, 0])
        frozen.append(
            Request(key, valid, 1 + (i // 3) % 2, 1 + 50 * i, 1 + i, label)
        )
    return frozen


def expected(
    data: Population, operation: str, request: Request
) -> Iterator[tuple[int, ...]]:
    """Construct expected output from the source without reading the database."""
    key = request.key
    if operation == "entity":
        pos = int(np.searchsorted(data.nodes[:, 0], key))
        if pos < len(data.nodes) and data.nodes[pos, 0] == key:
            yield key, int(data.nodes[pos, 1])
    elif operation == "depth":
        for depth in range(1, 21):
            for branch in range(1 + ((request.root - 1) // 50) % 2):
                offset = 40 if depth == 20 else depth + 20 * branch
                yield depth, request.root + offset
    elif operation == "revision":
        yield request.revision, 3, 1
    elif operation == "two":
        for i in data.incident(key, True):
            for j in data.incident(int(data.events[i, 2]), True):
                yield int(i + 1), int(j + 1), int(data.events[j, 2])
    elif operation in ("one", "snapshot"):
        for i in np.union1d(
            data.incident(key, True), data.incident(key, False)
        ):
            instant, src, dst, kind = data.events[i].tolist()
            ordinal = int(i + 1)
            if operation == "one":
                yield ordinal, instant, src, dst, kind
            elif instant <= request.valid:
                yield (
                    ordinal,
                    instant,
                    src,
                    dst,
                    kind,
                    2 if request.known >= 2 and ordinal % 100 == 0 else 1,
                )
    else:
        raise ValueError("Invalid operation")


def check_paths(
    data: Population,
    key: int,
    stream: Iterator[tuple[object, ...]],
    size: int = 8192,
) -> dict[str, int]:
    """Compare every ordered path with a bounded expansion of source postings.

    Each first occurrence contributes one interval of second occurrences.
    Repeated cumulative ends are empty intervals and require right insertion.
    """
    if not 1 <= size <= 8192:
        raise ValueError("Invalid path block")
    frontier = data.incident(key, True)
    targets = data.events[frontier, 2]
    sources = data.events[:, 1]
    starts = np.searchsorted(sources, targets, sorter=data.outgoing)
    stops = np.searchsorted(
        sources, targets, side="right", sorter=data.outgoing
    )
    ends = np.cumsum(stops - starts, dtype=np.int64)
    count = int(ends[-1]) if len(ends) else 0
    unique: set[int] = set()
    for start in range(0, count, size):
        offsets = np.arange(start, min(start + size, count), dtype=np.int64)
        groups = np.searchsorted(ends, offsets, side="right")
        second = data.outgoing[stops[groups] - (ends[groups] - offsets)]
        destinations = data.events[second, 2].tolist()
        wanted = list(
            zip(
                (frontier[groups] + 1).tolist(),
                (second + 1).tolist(),
                destinations,
                strict=True,
            )
        )
        if list(islice(stream, len(wanted))) != wanted:
            raise ValueError("Two-hop result mismatch")
        unique.update(destinations)
    if next(stream, None) is not None:
        raise ValueError("Unexpected trailing path")
    return {
        "rows": count,
        "frontier": len(frontier),
        "unique": len(unique),
        "revisits": count - len(unique),
    }


def expand_groups(
    stream: Iterator[tuple[object, ...]],
) -> Iterator[tuple[int, bytes]]:
    """Expand backward references to shared second-hop lists in first-ordinal order."""
    bodies: dict[int, bytes | None] = {}
    previous = total = 0
    for first, exemplar, body in stream:
        if (
            not isinstance(first, int)
            or not isinstance(exemplar, int)
            or not previous < first <= 10_000_000
        ):
            raise ValueError("Invalid first-hop sequence")
        previous = first
        if first == exemplar:
            if body is not None:
                if not isinstance(body, bytes) or not body or len(body) % 16:
                    raise ValueError("Invalid pair sequence")
                total += len(body)
                if total > 160_000_000:
                    raise ValueError("Foreign second-hop population")
            bodies[first] = body
        elif body is not None or exemplar not in bodies:
            raise ValueError("Invalid backward reference")
        paths = bodies[exemplar]
        if paths is not None:
            yield first, paths


def check_groups(
    data: Population, key: int, stream: Iterator[tuple[object, ...]]
) -> dict[str, int]:
    """Verify every path byte in order, even when two first hops share an endpoint."""
    frontier = data.incident(key, True)
    targets = data.events[frontier, 2]
    sources = data.events[:, 1]
    starts = np.searchsorted(sources, targets, sorter=data.outgoing)
    stops = np.searchsorted(
        sources, targets, side="right", sorter=data.outgoing
    )
    nonempty = stops > starts
    pairs = data.outgoing_pairs
    seen: set[int] = set()
    unique: set[int] = set()
    count = 0
    intervals = zip(
        (frontier[nonempty] + 1).tolist(),
        starts[nonempty].tolist(),
        stops[nonempty].tolist(),
        strict=True,
    )
    for (first, body), (ordinal, low, high) in zip(
        stream, intervals, strict=True
    ):
        if (
            first != ordinal
            or not isinstance(body, bytes)
            or body != pairs[low:high].tobytes()
        ):
            raise ValueError("Two-hop group mismatch")
        count += high - low
        if low not in seen:
            seen.add(low)
            unique.update(pairs[low:high, 1].tolist())
    return {
        "rows": count,
        "frontier": len(frontier),
        "unique": len(unique),
        "revisits": count - len(unique),
    }


def execute(
    conn: Database, data: Population, operation: str, request: Request
) -> dict[str, int]:
    """Consume the full response, comparing ordered rows and multiplicities."""
    query = SQL[operation]
    params = request.params(operation)
    if operation == "revision":
        with conn.transaction():
            actual = conn.execute(query, params).fetchall()
            if actual != list(expected(data, operation, request)):
                raise ValueError("Wrong revision output")
        if conn.execute(
            "SELECT version,corrected FROM cap_change WHERE tenant='capacity' AND occurrence=%s AND version=3",
            params,
        ).fetchone() != (3, True):
            raise ValueError("Durable publication missing")
        return {"rows": 1, "closure": 1}
    unique = set()
    count = outgoing = incoming = 0
    with conn.cursor() as cur:
        if operation == "two":
            return check_groups(
                data,
                request.key,
                expand_groups(cur.stream(query, params, binary=True, size=8)),
            )
        rows = cur.stream(query, params, size=4096)
        for actual, wanted in zip(
            rows, expected(data, operation, request), strict=True
        ):
            if actual != wanted:
                raise ValueError("Capacity query mismatch")
            count += 1
            if operation == "one":
                outgoing += int(wanted[2] == request.key)
                incoming += int(wanted[3] == request.key)
                unique.add(wanted[3] if wanted[2] == request.key else wanted[2])
    if operation == "one":
        return {
            "rows": count,
            "out": outgoing,
            "in": incoming,
            "unique": len(unique),
            "revisits": count - len(unique),
        }
    return {"rows": count}
