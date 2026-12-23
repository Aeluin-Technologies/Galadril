"""Private, read-only interpretation of the three pinned river graph tables."""

from collections.abc import Iterator
from hashlib import sha256
from pathlib import Path
from pickletools import OpcodeInfo, genops
from zipfile import ZipFile

type Graph = dict[int, tuple[int, ...]]
type Nodes = tuple[int, ...]

REGIONS = {"bav": "bavaria", "east": "east_germany", "flood": "flood"}
_PINS = {
    "east": "d6ff7df27325be8e1a8b7194ee2d1dd915a29e253561e389db66338a6711ade3",
    "bav": "a798c76cba8ecd3e0971916783c94d29e56d81b4663b24c32fd1e7e81610d1f4",
    "flood": "7f8befac07c5980d5de633063fb939716f13126be9fcb1169924e54fbc94adf2",
}


def _tokens(raw: bytes) -> Iterator[tuple[str, object]]:
    # Only disassemble bytes. No pickle machine, imports, or constructors.
    ops: Iterator[tuple[OpcodeInfo, object, int | None]] = genops(raw)
    active = False
    for op, value, _ in ops:
        if value == "_succ":
            break
        if active and op.name not in {"MEMOIZE", "FRAME"}:
            yield op.name, value
        if value == "_adj":
            active = True


def adjacency(raw: bytes) -> Graph:
    """Read integer successor keys in the pinned NetworkX _adj section."""
    tokens = tuple(_tokens(raw))
    result: Graph = {}
    station: int | None = None
    for i, (kind, value) in enumerate(tokens):
        if kind not in {"BININT1", "BININT2"} or not isinstance(value, int):
            continue
        shape = tuple(t for t, _ in tokens[i + 1 : i + 4])
        if shape[:1] != ("EMPTY_DICT",):
            continue
        # The release stores each successor as an integer followed by
        # a nonempty dictionary with a memoized attribute key. A station
        # instead maps to zero or more integer successor keys.
        if shape in (
            ("EMPTY_DICT", "MARK", "BINGET"),
            ("EMPTY_DICT", "MARK", "LONG_BINGET"),
        ):
            if station is None:
                raise ValueError("Orphan edge")
            result[station] += (value,)
        else:
            if value in result:
                raise ValueError("Repeated station")
            station = value
            result[station] = ()
    if not result or any(v not in result for vs in result.values() for v in vs):
        raise ValueError("Invalid river adjacency")
    return result


def graph(source: Path, region: str) -> Graph:
    """Verify a pinned graph member before reading any opcodes."""
    with ZipFile(source) as archive:
        with archive.open(f"product/rivers_{REGIONS[region]}.p") as member:
            data = member.read(128 * 1024)
    if sha256(data).hexdigest() != _PINS[region]:
        raise ValueError("Graph digest mismatch")
    return adjacency(data)


def _chain(graph: Graph, nodes: Nodes) -> bool:
    def reaches_end(at: int, left: set[int]) -> bool:
        return not left or any(
            reaches_end(n, left - {n}) for n in graph[at] if n in left
        )

    return any(reaches_end(n, set(nodes) - {n}) for n in nodes)


def groups(graph: Graph, protocol: str) -> tuple[Nodes, ...]:
    """Enumerate official connected subsets, stable across Python hash seeds."""
    strategy, _, width = protocol.rpartition("_")
    if width not in {"3", "5"} or strategy not in {
        "random",
        "root_cause",
        "confounder",
    }:
        raise ValueError("Unsupported river protocol")
    neighbors = {n: set(succ) for n, succ in graph.items()}
    for n, succ in graph.items():
        for v in succ:
            neighbors[v].add(n)
    subsets: set[Nodes] = {(n,) for n in graph}
    for _ in range(int(width) - 1):
        subsets = {
            tuple(sorted((*part, v)))
            for part in subsets
            for n in part
            for v in neighbors[n]
            if v not in part
        }
    if strategy == "root_cause":
        return tuple(sorted(part for part in subsets if _chain(graph, part)))
    if strategy == "confounder":
        return tuple(
            sorted(
                part
                for part in subsets
                for n in part
                if len(graph[n]) > 1 and set(graph[n]).issubset(part)
            )
        )
    return tuple(sorted(subsets))
