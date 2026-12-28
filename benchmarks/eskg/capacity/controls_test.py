"""Properties of the request oracle and fail-closed population checks."""

import unittest

import numpy as np
from eskg.capacity.cache import verify_residency
from eskg.capacity.corpus import Population, fixture
from eskg.capacity.queries import (
    Request,
    check_groups,
    check_paths,
    expand_groups,
    expected,
    requests,
)
from eskg.capacity.resources import percentiles


class ControlsTest(unittest.TestCase):
    def test_cold_and_warm_require_measured_cache_state(self) -> None:
        verify_residency("cold", 10, 0)
        verify_residency("warm", 10, 1)
        for state, relations, pages in (
            ("cold", 10, 1),
            ("warm", 10, 0),
            ("warm", 9, 1),
            ("unknown", 10, 1),
        ):
            with self.assertRaisesRegex(
                ValueError, f"{state} relations={relations} pages={pages}"
            ):
                verify_residency(state, relations, pages)

    def test_forward_or_foreign_exemplars_fail(self) -> None:
        body = b"p" * 16
        groups = [(1, 1, body), (2, 2, None), (3, 1, None), (4, 2, None)]
        self.assertEqual(
            list(expand_groups(iter(groups))), [(1, body), (3, body)]
        )
        for wrong in (
            [(1, 2, None)],
            [(1, 1, body), (2, 1, body)],
            [(1, 1, body), (1, 1, None)],
            [(1, 1, b"x")],
        ):
            with self.assertRaises(ValueError):
                list(expand_groups(iter(wrong)))

    def test_population_and_corrupt_counts(self) -> None:
        data = fixture()
        data.check(10_000, 1_000)
        for size, endpoints in [(9999, 1000), (10000, 999)]:
            with self.assertRaises(ValueError):
                data.check(size, endpoints)
        with self.assertRaises(ValueError):
            Population(data.events, data.nodes[:-1]).check(10000, 1000)

    def test_historical_and_parallel_paths(self) -> None:
        events = np.array(
            [[1, 0, 1, 3], [2, 0, 1, 3], [3, 1, 0, 4]], dtype=np.int64
        )
        data = Population(events, np.array([[0, 3], [1, 2]], dtype=np.int64))
        request = Request(0, 1, 2, 1, 1, "hit")
        self.assertEqual(
            list(expected(data, "two", request)), [(1, 3, 0), (2, 3, 0)]
        )
        self.assertEqual(
            list(expected(data, "snapshot", request)), [(1, 1, 0, 1, 3, 1)]
        )
        self.assertEqual(len(list(expected(data, "one", request))), 3)

    def test_streaming_paths_at_duplicates_gaps_and_block_edges(self) -> None:
        events = np.array(
            [
                [1, 0, 1, 3],
                [2, 0, 2, 3],
                [3, 0, 1, 3],
                [4, 1, 1, 4],
                [5, 1, 0, 4],
            ],
            dtype=np.int64,
        )
        data = Population(
            events, np.array([[0, 3], [1, 2], [2, 4]], dtype=np.int64)
        )
        for key in (-1, 0, 1, 2):
            request = Request(key, 1, 2, 1, 1, "hit")
            rows = list(expected(data, "two", request))
            for size in (1, 2, 3, 4, 20):
                result = check_paths(data, key, iter(rows), size)
                self.assertEqual(result["rows"], len(rows))
                self.assertEqual(result["unique"], len({r[2] for r in rows}))
                with self.assertRaises(ValueError):
                    check_paths(data, key, iter([*rows, (9, 9, 9)]), size)
                if rows:
                    with self.assertRaises(ValueError):
                        check_paths(data, key, iter(rows[:-1]), size)
                    with self.assertRaises(ValueError):
                        check_paths(data, key, reversed(rows), size)

    def test_full_wire_paths_preserve_every_ordered_occurrence(self) -> None:
        data = fixture()
        probe = Request(0, 0, 0, 0, 0, "hit")
        rows = list(expected(data, "two", probe))
        grouped: dict[int, bytes] = {}
        for first, second, destination in rows:
            grouped[first] = (
                grouped.get(first, b"")
                + second.to_bytes(8, "big")
                + destination.to_bytes(8, "big")
            )
        pairs = list(grouped.items())
        self.assertEqual(
            check_groups(data, 0, iter(pairs)), check_paths(data, 0, iter(rows))
        )
        self.assertEqual(check_groups(data, -1, iter(()))["rows"], 0)
        first, body = pairs[0]
        for wrong in (
            pairs[:-1],
            pairs[::-1],
            pairs + pairs[:1],
            [(first, body[:-1]), *pairs[1:]],
            [(first, body[::-1]), *pairs[1:]],
        ):
            with self.assertRaises(ValueError):
                check_groups(data, 0, iter(wrong))

    def test_frozen_population_and_nearest_rank(self) -> None:
        data = fixture()
        frozen = requests(data, 1000)
        self.assertEqual(len(frozen), 1000)
        self.assertEqual(frozen, requests(data, 1000))
        self.assertTrue(any(r.stratum == "miss" for r in frozen))
        self.assertEqual(
            percentiles(list(range(100, 0, -1))),
            {"p50": 50, "p95": 95, "p99": 99},
        )


if __name__ == "__main__":
    unittest.main()
