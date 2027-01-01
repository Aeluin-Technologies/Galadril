"""Contract checks for the causRCA candidate history and stable ranking."""

import unittest
from collections.abc import Callable
from itertools import permutations, product

from science.causal_memory.delivery import read_flat, read_journal
from science.causrca import alias
from science.causrca.channels import CHANNELS
from science.causrca_eval.advice_graph import promote
from science.causrca_eval.checks import Graph

_ACTIVE = frozenset(("x4", "x6"))
_RANK = ("x1", "x3", "x4", "x0", "x2")
_GRAPH: Graph = (
    ("x3", "x6"),
    ("x0", "x4"),
    ("x0", "x4"),
    ("x0", "x6"),
    ("x5", "x4"),
    ("x1", "x10"),
    ("x4", "x6"),
    ("x6", "x6"),
    ("x10", "x4"),
    ("x2", "x0"),
)
_ROWS = (
    b"1\tc00\tput\tcandidate\tx0\tx4\talarm\tpos\t1\t2\texpert\n"
    b"1\tc01\tput\tcandidate\tx5\tx4\talarm\tpos\t1\t2\texpert\n"
    b"1\tc02\tput\tcandidate\tx0\tx6\talarm\tpos\t1\t2\texpert\n"
    b"1\tc03\tput\tcandidate\tx3\tx6\talarm\tpos\t1\t2\texpert\n"
)


def _forbidden(_: bytes) -> bytes:
    raise AssertionError("This input must not reach a reader")


class AdviceGraphTest(unittest.TestCase):
    """Check observable behavior without assuming that a parent is a fault."""

    def test_one_complete_history_for_each_real_reader(self) -> None:
        def verify(reader: Callable[[bytes], bytes]) -> None:
            calls: list[bytes] = []

            def capture(frame: bytes) -> bytes:
                calls.append(frame)
                return reader(frame)

            result = promote(_RANK, _ACTIVE, _GRAPH, capture)
            self.assertEqual(result, ("x3", "x0", "x1", "x4", "x2"))
            self.assertEqual(calls, [b"1\t1\tnone\n" + _ROWS])

        verify(read_flat)
        verify(read_journal)

    def test_stability_for_every_input_permutation(self) -> None:
        for ranking in permutations(_RANK):
            expected = tuple(
                sorted(ranking, key=lambda x: x not in {"x0", "x3"})
            )
            result = promote(ranking, _ACTIVE, _GRAPH[::-1], read_flat)
            self.assertEqual(result, expected)
        self.assertEqual(promote((), _ACTIVE, _GRAPH, read_flat), ())

    def test_no_query_for_unknown_quiet_or_uncovered_alarms(self) -> None:
        for active in (None, frozenset[str](), frozenset(("x12",))):
            self.assertEqual(promote(_RANK, active, _GRAPH, _forbidden), _RANK)
        self.assertEqual(promote(_RANK, _ACTIVE, (), _forbidden), _RANK)

    def test_reject_invalid_aliases_even_when_unused(self) -> None:
        for ranking, active, graph in (
            (("x0", "x0"), None, _GRAPH),
            (("v000",), _ACTIVE, _GRAPH),
            (_RANK, frozenset(("x0", "x4")), _GRAPH),
            (_RANK, frozenset(("x999",)), _GRAPH),
            (_RANK, None, (("x0", "x999"),)),
            (_RANK, _ACTIVE, (("x999", "x4"),)),
        ):
            with self.assertRaises(ValueError):
                _ = promote(ranking, active, graph, _forbidden)

    def test_limit_counts_distinct_arcs_before_any_release(self) -> None:
        signals = sorted(alias(k) for k, v in CHANNELS.items() if v != "Alarm")
        edges = tuple(product(signals, sorted(_ACTIVE)))[:65]
        self.assertEqual(len(edges), 65)
        for reader in (read_flat, read_journal):
            self.assertEqual(
                promote(("x4", "x0"), _ACTIVE, edges[:64] * 2, reader),
                ("x0", "x4"),
            )
        with self.assertRaises(ValueError):
            _ = promote(_RANK, _ACTIVE, edges, _forbidden)

    def test_source_refusal_is_not_an_empty_graph(self) -> None:
        def deny(frame: bytes) -> bytes:
            return read_journal(frame.replace(b"\tnone\n", b"\texpert\n"))

        with self.assertRaises(PermissionError):
            _ = promote(_RANK, _ACTIVE, _GRAPH, deny)

    def test_reject_valid_but_different_snapshots(self) -> None:
        def verify(response: bytes) -> None:
            with self.assertRaises(ValueError):
                _ = promote(_RANK, _ACTIVE, _GRAPH, lambda _: response)

        for response in (
            b"",
            _ROWS.partition(b"\n")[2],
            _ROWS.replace(b"candidate", b"edge"),
            _ROWS.replace(b"expert", b"other"),
            _ROWS.replace(b"pos", b"neg"),
            _ROWS.replace(b"alarm", b"other"),
            _ROWS.replace(b"x5", b"x2"),
            _ROWS.replace(b"c00", b"a00"),
            _ROWS.replace(b"\t2\t", b"\t3\t"),
            _ROWS.replace(b"1\tc", b"2\tc"),
        ):
            verify(response)


if __name__ == "__main__":
    _ = unittest.main()
