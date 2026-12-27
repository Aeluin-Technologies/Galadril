"""Coverage, exactness and tolerance controls for publisher and candidate files."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from eskg.graphalytics.validation import compare, floating_column, vertex_column


class ValidationTest(unittest.TestCase):
    def test_arrow_columns_reject_lossy_coercions_and_matrices(self) -> None:
        ids = np.array([2**64 - 1], dtype=np.uint64)
        values = np.array([0.25], dtype=np.float64)
        self.assertIs(vertex_column(ids), ids)
        self.assertIs(floating_column(values), values)
        with self.assertRaises(ValueError):
            vertex_column(values)
        with self.assertRaises(ValueError):
            vertex_column(ids.reshape(1, 1))
        with self.assertRaises(ValueError):
            floating_column(ids)
        with self.assertRaises(ValueError):
            floating_column(values.reshape(1, 1))

    def check(
        self, algorithm: str, expected: str, actual: str, *, valid: bool
    ) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            vertices = folder / "test.v"
            vertices.write_text("0\n9007199254740993\n18446744073709551615\n")
            reference = folder / "ref"
            output = folder / "out"
            reference.write_text(expected)
            output.write_text(actual)
            if valid:
                self.assertEqual(
                    compare(algorithm, vertices, reference, output), 3
                )
            else:
                with self.assertRaises(ValueError):
                    compare(algorithm, vertices, reference, output)

    def test_exact_and_coverage(self) -> None:
        first = "0 0\n9007199254740993 1\n"
        end = "18446744073709551615 9223372036854775807\n"
        self.check("bfs", first + end, end + first, valid=True)
        for actual in [
            first,
            first + "0 0\n",
            first + "3 0\n",
            first + end + end,
            first + "18446744073709551615 9223372036854775806\n",
        ]:
            self.check("bfs", first + end, actual, valid=False)
        labels = (
            "0 0\n9007199254740993 0\n18446744073709551615 9007199254740993\n"
        )
        self.check("cdlp", labels, labels, valid=True)
        self.check(
            "cdlp",
            labels,
            labels.replace("0 0", "0 9007199254740993"),
            valid=False,
        )

    def test_component_equivalence_requires_both_directions(self) -> None:
        split = "0 0\n9007199254740993 1\n18446744073709551615 2\n"
        same = "0 3\n9007199254740993 3\n18446744073709551615 4\n"
        renamed = "0 4\n9007199254740993 4\n18446744073709551615 3\n"
        self.check("wcc", same, renamed, valid=True)
        self.check("wcc", same, split, valid=False)
        self.check("wcc", split, same, valid=False)

    def test_relative_tolerance_zero_and_unreachable(self) -> None:
        data = "0 0\n9007199254740993 0.5\n18446744073709551615 0.25\n"
        for algorithm in ("pr", "lcc", "sssp"):
            self.check(
                algorithm, data, data.replace("0.5", "0.50004"), valid=True
            )
            self.check(
                algorithm, data, data.replace("0.5", "0.50006"), valid=False
            )
            self.check(
                algorithm, data, data.replace("0 0", "0 1e-100"), valid=False
            )
            self.check(algorithm, data, data.replace("0.5", "nan"), valid=False)
        unreachable = data.replace("0.5", "Infinity")
        self.check("sssp", unreachable, unreachable, valid=True)
        self.check("sssp", unreachable, data, valid=False)
        self.check("pr", unreachable, unreachable, valid=False)


if __name__ == "__main__":
    unittest.main()
