"""Admission and identity checks independent of the installed references."""

import unittest
from dataclasses import dataclass

from science.amarth_inference.audit.differential import (
    check_projection,
    panels,
    summarize,
)
from science.amarth_inference.audit.panel import cases


@dataclass(frozen=True)
class Layer:
    axes: tuple[int, ...]
    arcs: tuple[tuple[int, int], ...]

    def nodes(self) -> tuple[int, ...]:
        return self.axes

    def edges(self) -> tuple[tuple[int, int], ...]:
        return self.arcs


@dataclass(frozen=True)
class Mixed:
    directed: Layer
    undirected: Layer


class DifferentialTest(unittest.TestCase):
    def test_isolates_bows_and_direction(self) -> None:
        """A missing isolate, reversed edge or collapsed bow invalidates the run."""
        forward = Layer((0, 1, 2), ((0, 1),))
        reverse = Layer((0, 1, 2), ((1, 0),))
        empty = Layer((0, 1, 2), ())
        partial = Layer((0, 1), ((0, 1),))
        check_projection(Mixed(forward, reverse), (0, 1, 2), [(0, 1)], [(0, 1)])
        for candidate in (
            Mixed(reverse, forward),
            Mixed(forward, empty),
            Mixed(empty, forward),
            Mixed(partial, reverse),
            Mixed(forward, partial),
        ):
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(ValueError),
            ):
                check_projection(candidate, (0, 1, 2), [(0, 1)], [(0, 1)])

    def test_native_digest_is_independent_of_reference(self) -> None:
        """Complete, well-formed rows with changed decisions are insufficient."""
        forged = "".join(
            f"{m} {x} {y} {int(c)} 1 1 1\n" for m, x, y, c in cases()
        )
        for raw in (forged * 6, forged * 5, forged * 7, ""):
            with self.assertRaises(ValueError):
                panels(raw)

    def test_failure_is_never_an_obstruction(self) -> None:
        rows = [(False, False), (True, True), (False, None), (True, False)]
        self.assertEqual(summarize(rows), (1, 1, 1, 1))
        self.assertEqual(summarize([(False, None)] * 384), (0, 0, 0, 384))


if __name__ == "__main__":
    unittest.main()
