"""Sparse Graphalytics v1.0.5 §§2.3.2, 2.3.4 and 2.3.5 for pinned EVLP graphs."""

from __future__ import annotations

from collections.abc import Iterator

import numpy as np
from eskg.graphalytics.validation import IDs, Values
from numpy.typing import NDArray
from scipy.sparse import csr_matrix

# The whole-archive hashes in release.py pin these shared descriptor values.
ITERATIONS = 10
DAMPING = 0.85
BLOCK = 12_000_000


def _blocks(offsets: NDArray[np.int64], budget: int) -> Iterator[slice]:
    """Bound intermediate entries by budget, except for one indivisible row."""
    start = 0
    while start < offsets.size - 1:
        limit = int(offsets.item(start)) + budget
        end = max(
            start + 1, int(np.searchsorted(offsets, limit, side="right")) - 1
        )
        yield slice(start, end)
        start = end


def _rank(arcs: csr_matrix[np.int32]) -> NDArray[np.float64]:
    size = arcs.shape[0]
    degree = np.diff(arcs.indptr)
    sinks = np.equal(degree, 0)
    degree[sinks] = 1
    scores = np.full(size, 1.0 / size, dtype=np.float64)
    incoming = arcs.transpose()
    for _ in range(ITERATIONS):
        base = (1 - DAMPING + DAMPING * scores[sinks].sum()) / size
        scores = base + DAMPING * (incoming @ (scores / degree))
    return scores


def _labels(neighbors: csr_matrix[np.int32], vertices: IDs) -> IDs:
    # Compact indices have the same ordering as the validated uint64 IDs.
    labels = np.arange(vertices.size, dtype=np.int32)
    offsets = neighbors.indptr.astype(np.int64)
    for _ in range(ITERATIONS):
        updated = labels.copy()
        for rows in _blocks(offsets, max(1, BLOCK // 4)):
            # Each column becomes a previous-round label. Sum duplicate
            # columns to count votes while retaining reciprocal multiplicity.
            votes = neighbors[rows]
            if not votes.nnz:
                continue
            votes = csr_matrix(
                (votes.data, labels[votes.indices], votes.indptr),
                shape=votes.shape,
            )
            votes.sum_duplicates()
            counts = np.diff(votes.indptr)
            active = counts > 0
            starts = votes.indptr[:-1][active]
            maximum = np.maximum.reduceat(votes.data, starts)
            winners = np.equal(votes.data, np.repeat(maximum, counts[active]))
            candidates = np.where(winners, votes.indices, vertices.size)
            updated[rows][active] = np.minimum.reduceat(candidates, starts)
        if np.array_equal(updated, labels):
            break
        labels = updated
    return vertices[labels]


def _clustering(
    neighbors: csr_matrix[np.int32], directed: bool
) -> NDArray[np.float64]:
    # Orient each unordered closing pair once, from lower (degree, ID)
    # to higher. Its weight is the number of actual directed arcs.
    degree = np.diff(neighbors.indptr).astype(np.int64)
    closing = neighbors.copy()
    if not directed:
        closing.data.fill(2)
    offsets = closing.indptr.astype(np.int64)
    for rows in _blocks(offsets, max(1, BLOCK // 4)):
        first, end, _ = rows.indices(degree.size)
        edges = slice(offsets.item(first), offsets.item(end))
        left = np.repeat(np.arange(first, end, dtype=np.int32), degree[rows])
        right = closing.indices[edges]
        reverse = (degree[left] > degree[right]) | (
            np.equal(degree[left], degree[right]) & (left > right)
        )
        closing.data[edges][reverse] = 0
    closing.eliminate_zeros()
    neighbors.data.fill(1)

    # Sum paths v -> x -> y only for y adjacent to v. The number of
    # paths bounds intermediate nonzeros, even when many paths coincide.
    work = neighbors @ np.diff(closing.indptr).astype(np.int64)
    costs = np.cumsum(work + degree, dtype=np.int64)
    result = np.zeros(degree.size, dtype=np.float64)
    for rows in _blocks(np.insert(costs, 0, 0), BLOCK):
        local = neighbors[rows]
        triangles = (local @ closing).multiply(local)
        numerator = np.asarray(triangles.sum(axis=1, dtype=np.int64)).ravel()
        denominator = degree[rows] * (degree[rows] - 1)
        np.divide(
            numerator, denominator, where=denominator > 0, out=result[rows]
        )
    return result


def within_limits(vertices: int, edges: int, directed: bool) -> bool:
    """Reserve the larger sparse profile for the pinned graph500-23 shape."""
    return (0 < vertices <= 4_000_000 and 0 <= edges <= 35_000_000) or (
        not directed and (vertices, edges) == (4_610_222, 129_333_677)
    )


def analyze(
    graph: csr_matrix[np.float64], algorithm: str, directed: bool, vertices: IDs
) -> Values:
    """Compute pinned unweighted controls from validated sorted EVLP topology.

    Every stored entry counts, including explicit zero weights. Undirected
    edges are stored once. Preserve the shared cost matrix for later SSSP.
    """
    if graph.shape != (vertices.size, vertices.size) or not within_limits(
        vertices.size, graph.nnz, directed
    ):
        raise ValueError("Graph outside bounded analytics profile")
    arcs = csr_matrix(
        (np.ones(graph.nnz, dtype=np.int32), graph.indices, graph.indptr),
        shape=graph.shape,
    )
    if algorithm == "pr":
        return _rank(arcs if directed else arcs + arcs.transpose())
    neighbors = arcs + arcs.transpose()
    del arcs
    if algorithm == "cdlp":
        return _labels(neighbors, vertices)
    if algorithm == "lcc":
        return _clustering(neighbors, directed)
    raise ValueError("Unknown analytics algorithm")
