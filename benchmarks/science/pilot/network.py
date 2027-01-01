"""Count anonymous connected induced river patterns in the private job only."""

from collections import Counter
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from itertools import permutations

from science.rivers.graph import Graph, Nodes, groups

type Arcs = set[tuple[int, int]]


@dataclass(frozen=True)
class Report:
    """Anonymous local shapes and their incidence, including excluded subsets."""

    groups: int
    non_simple: int
    cycles: int
    cliques: int
    questions: int
    nodes: int
    edges: int
    node_occurrences: int
    edge_occurrences: int
    histogram: Counter[int]
    sets: Counter[tuple[int, ...]]


def _connected(graph: Graph, n: int) -> set[Nodes]:
    triples = set(groups(graph, "random_3"))
    if n == 3:
        return triples
    # Every weakly connected four-set has a spanning tree with a leaf.
    neighbors = {a: set(vs) for a, vs in graph.items()}
    for a, vs in graph.items():
        for b in vs:
            neighbors[b].add(a)
    return {
        tuple(sorted((*triple, b)))
        for triple in triples
        for a in triple
        for b in neighbors[a]
        if b not in triple
    }


def _cyclic(edges: Arcs) -> bool:
    order = TopologicalSorter[int]()
    for a, b in edges:
        order.add(b, a)
    try:
        order.prepare()
    except CycleError:
        return True
    return False


def _questions(nodes: Nodes, edges: Arcs) -> tuple[int, ...]:
    codes: list[int] = []
    for x, y in permutations(nodes, 2):
        if (x, y) in edges or (y, x) in edges:
            continue
        order = (x, y, *(v for v in nodes if v not in (x, y)))
        codes.append(
            sum(
                1 << (order.index(a) * len(nodes) + order.index(b))
                for a, b in edges
            )
        )
    return tuple(sorted(codes))


def project(graph: Graph, n: int) -> Report:
    """Enumerate local problems, counting reused stations and arcs once per set.

    Raises:
        ValueError: Invalid size, repeated arc, missing node or roster discrepancy.
    """
    if n not in (3, 4) or any(
        len(set(v)) != len(v) or not set(v).issubset(graph)
        for v in graph.values()
    ):
        raise ValueError("Invalid source or size")
    # Use a simple skeleton for selection but retain every local loop in grading.
    simple = {a: tuple(v for v in vs if a != v) for a, vs in graph.items()}
    sets = _connected(simple, n)
    if n == 3:
        neighbors = {a: set(vs) for a, vs in simple.items()}
        for a, vs in simple.items():
            for b in vs:
                neighbors[b].add(a)
        wedges = {
            tuple(sorted((a, b, c)))
            for a, vs in neighbors.items()
            for b, c in permutations(vs, 2)
        }
        if sets != wedges:
            raise ValueError("Triple roster disagreement")
    motifs: Counter[tuple[int, ...]] = Counter()
    histogram: Counter[int] = Counter()
    distinct: Arcs = set()
    seen: set[int] = set()
    invalid = cycles = cliques = arcs = 0
    for nodes in sorted(sets):
        edges = {(a, b) for a in nodes for b in graph[a] if b in nodes}
        distinct.update(edges)
        seen.update(nodes)
        arcs += len(edges)
        if any((b, a) in edges for a, b in edges):
            invalid += 1
        elif _cyclic(edges):
            cycles += 1
        else:
            codes = _questions(nodes, edges)
            if codes:
                histogram.update(codes)
                motifs[codes] += 1
            else:
                cliques += 1
    return Report(
        len(sets),
        invalid,
        cycles,
        cliques,
        histogram.total(),
        len(seen),
        len(distinct),
        len(sets) * n,
        arcs,
        histogram,
        motifs,
    )
