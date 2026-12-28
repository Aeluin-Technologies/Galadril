"""Enumerate the two intake trees independently of discovery and scoring."""

from dataclasses import dataclass
from itertools import combinations, product
from typing import Literal

type _Matrix = tuple[tuple[int, ...], ...]


@dataclass(frozen=True)
class Reference:
    """Invariant endpoint marks and number of equivalent graphs on one tree."""

    matrix: _Matrix
    members: int


def _admissible(graph: list[list[int]], collider: tuple[int, int, int]) -> bool:
    # A tree has no directed or almost-directed cycle. Undirected endpoints
    # cannot touch an arrowhead in an ancestral graph.
    for i, marks in enumerate(graph):
        if 1 in marks and any(
            a == graph[j][i] == -1 for j, a in enumerate(marks)
        ):
            return False
    actual = {
        (i, j, k)
        for j, marks in enumerate(graph)
        for i, k in combinations(range(4), 2)
        if marks[i] == marks[k] == 1
    }
    return actual == {collider}


def reference(collider: str, method: Literal["pc", "ges", "fci"]) -> Reference:
    """Enumerate equivalent DAGs or unrestricted MAGs for the registered trees.

    Every triple is unshielded and every nonadjacent pair has a separator on
    its unique path. Only these two skeletons admit this bounded oracle.
    """
    if collider not in ("M", "R") or method not in ("pc", "ges", "fci"):
        raise ValueError("Unsupported intake graph")
    middle = 2 if collider == "M" else 3
    target = (0, 2, 1) if middle == 2 else (1, 3, 2)
    pairs = ((0, 2), (1, middle), (2, 3))
    choices: tuple[tuple[int, int], ...] = ((-1, 1), (1, -1))
    if method == "fci":
        choices += ((1, 1), (-1, -1))
    members: list[list[list[int]]] = []
    for assignment in product(choices, repeat=3):
        graph = [[0] * 4 for _ in range(4)]
        for (i, j), (left, right) in zip(pairs, assignment, strict=True):
            graph[i][j], graph[j][i] = left, right
        if _admissible(graph, target):
            members.append(graph)
    if not members:
        raise ValueError("Empty intake equivalence class")

    def consensus(i: int, j: int) -> int:
        marks = {graph[i][j] for graph in members}
        if len(marks) == 1:
            return marks.pop()
        return 2 if method == "fci" else -1

    matrix = tuple(tuple(consensus(i, j) for j in range(4)) for i in range(4))
    return Reference(matrix, len(members))
