"""EVLP loading and supplemental SciPy library controls for Graphalytics."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pyarrow as pa
from eskg.graphalytics.validation import (
    IDs,
    Values,
    batches,
    floating_column,
    vertex_column,
)
from numpy.typing import NDArray
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra


def _index(ids: IDs, values: IDs) -> NDArray[np.int32]:
    indices = np.searchsorted(ids, values)
    if np.any(indices >= ids.size) or not np.array_equal(ids[indices], values):
        raise ValueError("Missing edge endpoint or source vertex")
    return indices.astype(np.int32)


def source_index(ids: IDs, source: int) -> int:
    """Resolve the publisher's source vertex without assuming contiguous IDs."""
    return int(_index(ids, np.array([source], dtype=np.uint64)).item())


def adjacency(
    path: Path, ids: IDs, count: int, *, directed: bool, weighted: bool
) -> csr_matrix[np.float64]:
    """Load sorted, unique EVLP edges in blocks with explicit zero weights."""
    if not 0 < count <= 150_000_000 or not 0 < ids.size <= 10_000_000:
        raise ValueError("Graph outside bounded control profile")
    columns = {"u": pa.uint64(), "v": pa.uint64()}
    if weighted:
        columns["weight"] = pa.float64()
    indices = np.empty(count, dtype=np.int32)
    offsets = np.zeros(ids.size + 1, dtype=np.int32)
    data = np.ones(count, dtype=np.float64)
    position = 0
    previous = (-1, -1)
    with batches(path, columns) as stream:
        for batch in stream:
            end = position + batch.num_rows
            if end > count:
                raise ValueError("Extra edges")
            if not batch.num_rows:
                continue
            u: IDs = vertex_column(batch.column("u").to_numpy())
            v: IDs = vertex_column(batch.column("v").to_numpy())
            if np.any(np.equal(u, v)) or (not directed and np.any(u > v)):
                raise ValueError("Loop or reversed undirected edge")
            if (
                (int(u.item(0)), int(v.item(0))) <= previous
                or np.any(u[1:] < u[:-1])
                or np.any((np.equal(u[1:], u[:-1])) & (v[1:] <= v[:-1]))
            ):
                raise ValueError("Duplicate or unordered edge")
            previous = (int(u.item(-1)), int(v.item(-1)))
            np.add.at(offsets, _index(ids, u) + 1, 1)
            indices[position:end] = _index(ids, v)
            if weighted:
                weights: NDArray[np.float64] = floating_column(
                    batch.column("weight").to_numpy()
                )
                if not np.isfinite(weights).all() or np.any(weights < 0):
                    raise ValueError("Invalid edge weight")
                data[position:end] = weights
            position = end
    if position != count:
        raise ValueError("Missing edges")
    np.cumsum(offsets, out=offsets)
    return csr_matrix((data, indices, offsets), shape=(ids.size, ids.size))


def solve(
    graph: csr_matrix[np.float64],
    algorithm: str,
    directed: bool,
    root: int | None,
) -> Values:
    """Call SciPy's sparse routines, mapping unreachable BFS to the LDBC sentinel."""
    if algorithm == "wcc":
        _, labels = connected_components(
            graph, directed=directed, connection="weak"
        )
        return np.asarray(labels, dtype=np.uint64)
    if algorithm not in {"bfs", "sssp"} or root is None:
        raise ValueError("Unsupported control or missing source")
    distances: NDArray[np.float64] = dijkstra(
        graph,
        directed=directed,
        indices=root,
        unweighted=algorithm == "bfs",
    )
    if algorithm == "sssp":
        return distances
    depths = np.full(distances.shape, 2**63 - 1, dtype=np.uint64)
    finite = np.isfinite(distances)
    depths[finite] = distances[finite].astype(np.uint64)
    return depths


def edge_inventory(path: Path, *, weighted: bool) -> dict[str, int]:
    """Independently count all published edge rows, including repeated pairs."""
    columns = {"u": pa.uint64(), "v": pa.uint64()}
    if weighted:
        columns["weight"] = pa.float64()
    counts = {"rows": 0, "loops": 0, "descending": 0, "order_errors": 0}
    previous = (-1, -1)
    with batches(path, columns) as stream:
        for batch in stream:
            if not batch.num_rows:
                continue
            u: IDs = vertex_column(batch.column("u").to_numpy())
            v: IDs = vertex_column(batch.column("v").to_numpy())
            counts["rows"] += batch.num_rows
            counts["loops"] += int(np.count_nonzero(np.equal(u, v)))
            counts["descending"] += int(np.count_nonzero(u > v))
            counts["order_errors"] += int(
                (int(u.item(0)), int(v.item(0))) <= previous
            )
            counts["order_errors"] += int(
                np.count_nonzero(
                    (u[1:] < u[:-1])
                    | ((np.equal(u[1:], u[:-1])) & (v[1:] <= v[:-1]))
                )
            )
            previous = (int(u.item(-1)), int(v.item(-1)))
    return counts
