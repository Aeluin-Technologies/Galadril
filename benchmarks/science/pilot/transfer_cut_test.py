"""Private-cut controls using synthetic topology and quarter-hour samples only."""

import unittest
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import chain

from science.pilot.transfer_cut import Pair, extract, select, shared
from science.rivers.graph import Graph
from science.rivers.projection import Station

_HEADER = "datetime,2,1,3,4\n"
_PAIRS = (Pair((1, 2), 0, 0), Pair((4, 3), 1, 1))


def _line(start: datetime, i: int, value: str = "1") -> str:
    return f"{start + timedelta(minutes=15 * i)},2,{value},3,4\n"


class CutTest(unittest.TestCase):
    """Check that matching precedes data access and never fills temporal holes."""

    def test_components_and_direction(self) -> None:
        edges: Graph = {
            1: (1, 2),
            2: (1, 3),
            3: (4,),
            4: (),
            5: (6,),
            6: (5,),
            7: (8,),
            8: (),
            9: (10,),
            10: (),
        }
        kept = select(edges, {1})
        self.assertEqual(len(kept), 2)
        for pair in kept:
            a, b = pair.nodes
            self.assertEqual({a, b}, {7, 8} if pair.block == 0 else {9, 10})
            self.assertEqual(pair.truth, int(b in edges[a]))
        self.assertEqual(select(edges, {4, 7, 10}), ())
        with self.assertRaises(ValueError):
            select({1: (2, 2), 2: ()}, set())
        with self.assertRaises(ValueError):
            _ = select({1: (2,)}, set())

    def test_global_priority_aliases_and_permutation(self) -> None:
        edges: Graph = {i: (i + 1,) if i < 10 else () for i in range(11)}
        reverse: Graph = {i: (i - 1,) if i else () for i in range(10, -1, -1)}
        priority = sorted(
            range(10),
            key=lambda i: sha256(f"transfer-v1:{i},{i + 1}".encode()).digest(),
        )
        expected: list[Pair] = []
        seen: set[int] = set()
        for i in priority:
            if seen.isdisjoint((i, i + 1)):
                a, b = sorted(
                    (i, i + 1),
                    key=lambda n: sha256(
                        f"transfer-alias-v1:{n}".encode()
                    ).digest(),
                )
                expected.append(Pair((a, b), 0, int(a == i)))
                seen.update((a, b))
        self.assertEqual(select(edges, set()), tuple(expected))
        self.assertEqual(
            select(reverse, set()),
            tuple(Pair(pair.nodes, 0, 1 - pair.truth) for pair in expected),
        )

    def test_provider_scoped_identity_or_exact_coordinate(self) -> None:
        east = {
            1: Station(origin="a", original_id="1", x=1.0, y=2.0),
            2: Station(origin="b", original_id="1", x=2.0, y=1.0),
            3: Station(origin="b", original_id="2", x=3.0, y=4.0),
        }
        previous = (
            Station(origin="a", original_id="1", x=0.0, y=0.0),
            Station(origin="c", original_id="2", x=3.0, y=4.0),
        )
        self.assertEqual(shared(east, previous), {1, 3})

    def test_native_quarters_and_independent_last_week(self) -> None:
        for region, year in (("bav", 2019), ("east", 2021)):
            for history in (True, False):
                start = (
                    datetime(year, 4, 1)
                    if history
                    else datetime(year + 1, 1, 1)
                )
                end = (
                    datetime(year, 7, 1)
                    if history
                    else datetime(year + 1, 4, 1)
                )
                data = chain(
                    [_HEADER],
                    (_line(start, i, str(i)) for i in range(-1, 673)),
                    [_line(start, 673, "")],
                    (_line(end, i, "9") for i in range(-671, 1)),
                )
                first, second = extract(data, region, _PAIRS, history=history)
                self.assertEqual(len(first), 672)
                self.assertEqual(first[0], (1.0, 2.0))
                self.assertEqual(first[-1], (672.0, 2.0))
                self.assertEqual(second, ((4.0, 3.0),) * 672)

    def test_no_bridging_and_invalid_clock(self) -> None:
        start = datetime(2022, 1, 1)
        for drop in (False, True):
            rows = (
                _line(start, i, "" if i == 17 else "1")
                for i in range(-1, 672)
                if i != 17 or not drop
            )
            first, second = extract(
                chain([_HEADER], rows), "east", _PAIRS, history=False
            )
            self.assertEqual(first, ())
            self.assertEqual(len(second), 0 if drop else 672)
        for bad in (
            _line(start, 0),
            _line(start, -1),
            _line(start, 1, "nan"),
            _line(start + timedelta(seconds=1), 1),
        ):
            with self.assertRaisesRegex(
                ValueError, "^Invalid transfer series$"
            ):
                extract(
                    iter((_HEADER, _line(start, 0), bad)),
                    "east",
                    _PAIRS,
                    history=False,
                )


if __name__ == "__main__":
    unittest.main()
