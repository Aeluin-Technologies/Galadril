"""Exhaustive small directed and undirected Graphalytics oracle checks."""

import unittest
from collections import Counter
from itertools import combinations, permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from eskg.graphalytics.analytics import analyze, within_limits
from eskg.graphalytics.worker import Profile, run
from scipy.sparse import csr_matrix


def oracle(
    edges: set[tuple[int, int]], size: int
) -> tuple[list[float], list[int], list[float]]:
    """Evaluate the specification directly with lists and multisets."""
    outgoing = [{b for a, b in edges if a == v} for v in range(size)]
    incoming = [{a for a, b in edges if b == v} for v in range(size)]
    labels = list(range(size))
    scores = [1 / size] * size
    for _ in range(10):
        sink = sum(
            score
            for score, row in zip(scores, outgoing, strict=True)
            if not row
        )
        scores = [
            (0.15 + 0.85 * sink) / size
            + 0.85 * sum(scores[u] / len(outgoing[u]) for u in row)
            for row in incoming
        ]
        updated = labels.copy()
        for v in range(size):
            votes = Counter(labels[u] for u in (*incoming[v], *outgoing[v]))
            if votes:
                updated[v] = min(votes, key=lambda x: (-votes[x], x))
        labels = updated
    lcc: list[float] = []
    for v in range(size):
        pairs = list(permutations(outgoing[v] | incoming[v], 2))
        lcc.append(
            sum(pair in edges for pair in pairs) / len(pairs) if pairs else 0.0
        )
    return scores, labels, lcc


class AnalyticsTest(unittest.TestCase):
    def test_all_three_vertex_graphs_plus_isolated_vertex(self) -> None:
        ids = np.array([4, 97, 2**63 + 13, 2**64 - 1], dtype=np.uint64)
        for directed in (False, True):
            possible = list(
                (permutations if directed else combinations)(range(3), 2)
            )
            for mask in range(1 << len(possible)):
                selected = [
                    edge for i, edge in enumerate(possible) if mask & (1 << i)
                ]
                edges = set(selected)
                if not directed:
                    edges.update((b, a) for a, b in selected)
                # Retain explicit zero-weight incidences. Topology ignores SSSP costs.
                matrix = csr_matrix(
                    (
                        [i * 3.5 for i in range(len(selected))],
                        ([a for a, _ in selected], [b for _, b in selected]),
                    ),
                    shape=(4, 4),
                )
                original = matrix.copy()
                pr, labels, lcc = oracle(edges, 4)
                with (
                    self.subTest(directed=directed, mask=mask),
                    patch("eskg.graphalytics.analytics.BLOCK", 1),
                ):
                    np.testing.assert_allclose(
                        analyze(matrix, "pr", directed, ids), pr, rtol=1e-13
                    )
                    np.testing.assert_array_equal(
                        analyze(matrix, "cdlp", directed, ids), ids[labels]
                    )
                    np.testing.assert_allclose(
                        analyze(matrix, "lcc", directed, ids), lcc
                    )
                    np.testing.assert_array_equal(matrix.data, original.data)
                    np.testing.assert_array_equal(
                        matrix.indices, original.indices
                    )
                    np.testing.assert_array_equal(
                        matrix.indptr, original.indptr
                    )

    def test_large_profile_is_exact_and_undirected(self) -> None:
        self.assertTrue(within_limits(4_610_222, 129_333_677, False))
        self.assertFalse(within_limits(4_610_222, 129_333_677, True))
        self.assertFalse(within_limits(4_610_222, 129_333_678, False))
        self.assertFalse(within_limits(4_610_223, 129_333_677, False))
        self.assertFalse(within_limits(4_000_000, 35_000_001, False))

    def test_round_trip_checks_publisher_values(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "test.v").write_text("1\n2\n3\n")
            (folder / "test.e").write_text("1 2\n1 3\n2 3\n")
            (folder / "test-PR").write_text(
                "1 0.333333333333333\n2 0.333333333333333\n3 0.333333333333333\n"
            )
            (folder / "test-CDLP").write_text("1 1\n2 1\n3 1\n")
            reference = folder / "test-LCC"
            reference.write_text("1 1\n2 1\n3 1\n")
            profile = Profile(
                "test",
                3,
                3,
                False,
                False,
                {"pr": None, "cdlp": None, "lcc": None},
            )
            run(profile, folder)
            reference.write_text("1 0\n2 1\n3 1\n")
            with self.assertRaises(ValueError):
                run(profile, folder)


if __name__ == "__main__":
    unittest.main()
