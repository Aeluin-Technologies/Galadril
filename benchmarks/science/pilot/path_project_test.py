"""Synthetic controls for station selection and blinded quarter-hour windows."""

import unittest
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory

from science.pilot.network import panels, pinned_panels, topology
from science.pilot.path_project import encode, windows
from science.rivers.graph import Graph

_HEADER = "datetime,1,2,3,4,5,6,7,8\n"
_ORDER = ((4, 3, 2, 1), (5, 6, 7, 8))
_START = datetime(2023, 10, 1)


def _line(index: int, value: str = "4") -> str:
    stamp = _START + timedelta(minutes=15 * index)
    return f"{stamp},1,2,3,{value},5,6,7,8\n"


class Projection(unittest.TestCase):
    """Check graph independence, retained failures and native elapsed time."""

    def test_disjoint_orientation_invariance(self) -> None:
        graph: Graph = {i: (i + 1,) if i < 9 else () for i in range(1, 10)}
        reverse: Graph = {i: (i - 1,) if i > 1 else () for i in range(9, 0, -1)}
        selected = panels(graph)
        self.assertEqual(selected, panels(reverse))
        starts = set(range(1, 7))
        used: set[int] = set()
        for panel in selected:
            self.assertTrue(used.isdisjoint(panel))
            eligible = [
                tuple(range(i, i + 4))
                for i in starts
                if used.isdisjoint(range(i, i + 4))
            ]
            best = min(
                eligible,
                key=lambda ns: sha256(
                    ("panel-v1:" + ",".join(map(str, ns))).encode()
                ).digest(),
            )
            aliases = sorted(
                best, key=lambda n: sha256(f"alias-v1:{n}".encode()).digest()
            )
            self.assertEqual(panel, tuple(aliases))
            used.update(panel)
        for i in starts:
            self.assertFalse(used.isdisjoint(range(i, i + 4)))

    def test_direction_and_invalid_edges(self) -> None:
        graph: Graph = {1: (2,), 2: (1, 3), 3: (), 4: (3,)}
        self.assertEqual(len(panels(graph)), 1)
        self.assertEqual(topology(graph, ((1, 2, 3, 4),)), b"0\t16466\n")
        for edges in ((1,), (2, 2), (5,)):
            with self.assertRaises(ValueError):
                panels({**graph, 1: edges})

    def test_pin_before_decode(self) -> None:
        with TemporaryDirectory() as root:
            file = Path(root) / "bad.zip"
            _ = file.write_bytes(b"not an archive")
            with self.assertRaises(ValueError):
                pinned_panels(file)

    def test_last_complete_per_panel(self) -> None:
        data = chain(
            [_HEADER],
            (_line(i, str(i)) for i in range(-1, 673)),
            [_line(673, ""), _line(674)],
        )
        first, second = windows(data, _ORDER)
        self.assertEqual(len(first), 672)
        self.assertEqual(first[0], (1.0, 3.0, 2.0, 1.0))
        self.assertEqual(first[-1][0], 672.0)
        self.assertEqual(second, ((5.0, 6.0, 7.0, 8.0),) * 672)
        self.assertEqual(encode(1, ()), '{"index":1,"rows":[]}')

    def test_no_bridge_or_padding(self) -> None:
        for missing in (True, False):
            rows = (
                _line(i, "" if i == 330 else "4")
                for i in range(-1, 672)
                if i != 330 or missing
            )
            first, second = windows(chain([_HEADER], rows), _ORDER)
            self.assertEqual(first, ())
            self.assertEqual(len(second), 672 if missing else 0)
        end = 92 * 96
        rows = (_line(i) for i in range(end - 671, end + 1))
        self.assertEqual(windows(chain([_HEADER], rows), _ORDER), ((), ()))

    def test_clock_and_header_errors_are_redacted(self) -> None:
        for last in (
            _line(0),
            _line(-1),
            _line(1).replace("00:15", "00:16"),
            _line(1, "nan"),
            _line(1, "private"),
        ):
            with self.assertRaisesRegex(ValueError, "^Invalid river series$"):
                windows(iter((_HEADER, _line(0), last)), _ORDER)
        with self.assertRaisesRegex(ValueError, "^Invalid river series$"):
            windows(iter((_HEADER,)), ((9, 2, 3, 4),))


if __name__ == "__main__":
    unittest.main()
