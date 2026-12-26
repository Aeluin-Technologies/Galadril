"""Provider shape and scientific contract tests."""

import unittest

import numpy as np
from amarth.discovery.constraint import (
    Method,
    Rows,
    StaticDesign,
    fit_static,
    read_edges,
    read_endpoints,
    read_separators,
)
from pydantic import TypeAdapter


def _design(
    method: Method,
    columns: tuple[str, ...] = ("x", "y", "z", "w"),
    *,
    sufficient: bool = True,
) -> StaticDesign:
    return StaticDesign(
        method=method,
        columns=columns,
        independent_sampling_units=True,
        acyclic=True,
        faithful=True,
        linear_gaussian=True,
        selection_free=True,
        causal_sufficiency=sufficient,
    )


class DiscoveryTest(unittest.TestCase):
    def test_strict_separators(self) -> None:
        """Only native and NumPy integer indices can name a conditioning variable."""
        for index in ("1", 1.0, True):
            with self.subTest(index=index), self.assertRaises(ValueError):
                raw = [[None, None, [(index,)]], [None] * 3, [None] * 3]
                read_separators(raw, 3)

    def test_nonfinite_covariance(self) -> None:
        """Refuse overflow before the independence tests can hide a dependence."""
        data = np.random.default_rng(42).normal(size=(256, 4)) * 1e158
        rows = TypeAdapter(Rows).validate_python(data.tolist())
        with self.assertRaisesRegex(ValueError, "covariance"):
            fit_static(rows, _design("fci", sufficient=False))

    def test_bad_provider_marks(self) -> None:
        """Reject wrong shape, partial absence, composites and duplicate edges."""
        for raw in (
            [[0]],
            [[0, 0], [1, 0]],
            [[0, 4], [1, 0]],
            [[0, "2"], [1, 0]],
        ):
            with self.assertRaises(ValueError):
                read_endpoints(raw, 2, circles=True)
        with self.assertRaises(ValueError):
            read_edges([], ((0, 2), (1, 0)))
        with self.assertRaises(ValueError):
            read_endpoints([[0, 1], [1, 0]], 2, circles=False)

    def test_static_profiles(self) -> None:
        """Replay the frozen collider and descendant against class oracles."""
        for seed in (41, 42, 43):
            data = np.random.default_rng(seed).normal(size=(2048, 4))
            data[:, 1] += 0.8 * data[:, 0] - 0.7 * data[:, 2]
            data[:, 3] += 0.9 * data[:, 1]
            rows = TypeAdapter(Rows).validate_python(data.tolist())
            for method in ("pc", "fci", "ges"):
                with self.subTest(seed=seed, method=method):
                    design = _design(method)
                    result = fit_static(rows, design)
                    self.assertEqual(result.design, design)
                    self.assertEqual(
                        result.family, "PAG" if method == "fci" else "CPDAG"
                    )
                    mark = 2 if method == "fci" else -1
                    self.assertEqual(
                        result.matrix,
                        (
                            (0, mark, 0, 0),
                            (1, 0, 1, -1),
                            (0, mark, 0, 0),
                            (0, 1, 0, 0),
                        ),
                    )
                    self.assertEqual(
                        result.separators is not None, method == "pc"
                    )
                    self.assertEqual(
                        len(result.tests), 24 if method == "pc" else 0
                    )
                    self.assertEqual(
                        len(result.edges), 3 if method == "fci" else 0
                    )
                    self.assertEqual(
                        result.bic_score is not None, method == "ges"
                    )

    def test_hidden_fork(self) -> None:
        """X → Y ← U → Z ← W leaves two heads without naming the hidden U."""
        data = np.random.default_rng(42).normal(size=(2048, 5))
        data[:, 1] += 0.8 * data[:, 0] - 0.7 * data[:, 4]
        data[:, 2] += 0.8 * data[:, 3] + 0.9 * data[:, 4]
        rows = TypeAdapter(Rows).validate_python(data[:, :4].tolist())
        result = fit_static(rows, _design("fci", sufficient=False))
        self.assertEqual(
            result.matrix,
            ((0, 2, 0, 0), (1, 0, 1, 0), (0, 1, 0, 1), (0, 0, 2, 0)),
        )

    def test_unresolved_common_cause(self) -> None:
        """A correlated pair and an isolate cannot identify the generating fork."""
        data = np.random.default_rng(42).normal(size=(2048, 4))
        data[:, 0] += data[:, 3]
        data[:, 1] += data[:, 3]
        rows = TypeAdapter(Rows).validate_python(data[:, :3].tolist())
        design = _design("fci", ("x", "y", "z"), sufficient=False)
        result = fit_static(rows, design)
        self.assertEqual(result.matrix, ((0, 2, 0), (2, 0, 0), (0, 0, 0)))

    def test_recheck_copied_design(self) -> None:
        """An unchecked copy must not bypass admission at the worker boundary."""
        design = _design("fci", sufficient=False).model_copy(
            update={"method": "ges"}
        )
        with self.assertRaisesRegex(ValueError, "sufficiency"):
            fit_static((), design)

    def test_admission(self) -> None:
        """Require a full design and never substitute depth-limited FCI for RFCI."""
        for method in ("pc", "ges"):
            with self.assertRaises(ValueError):
                _design(method, sufficient=False)
        with self.assertRaises(ValueError):
            _design("pc", ("a", "a", "b"))
        declared = _design("fci").model_dump()
        for field in (
            "independent_sampling_units",
            "acyclic",
            "faithful",
            "linear_gaussian",
            "selection_free",
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                StaticDesign.model_validate({**declared, field: False})
        with self.assertRaises(ValueError):
            StaticDesign.model_validate({**declared, "method": "rfci"})
        with self.assertRaises(ValueError):
            StaticDesign.model_validate({**declared, "selection_free": 1})
        with self.assertRaises(ValueError):
            fit_static(((0.0, 1.0, 2.0),) * 256, _design("pc"))

    def test_bad_rows(self) -> None:
        """Reject constant columns and small or ragged studies before fitting."""
        for rows in [
            ((0.0, 1.0, 2.0),) * 256,
            ((0.0, 1.0, 2.0),),
            ((0.0, 1.0),) * 255 + ((2.0,),),
        ]:
            with self.assertRaises(ValueError):
                fit_static(rows, _design("pc", ("x", "y", "z")))

    def test_collider(self) -> None:
        """Keep both compelled heads and the missing outer adjacency."""
        x = np.random.default_rng(42).normal(size=(2048, 3))
        x[:, 1] += 0.8 * x[:, 0] - 0.7 * x[:, 2]
        rows = TypeAdapter(Rows).validate_python(x.tolist())
        result = fit_static(rows, _design("pc", ("x", "y", "z")))
        self.assertEqual(result.matrix, ((0, -1, 0), (1, 0, 1), (0, -1, 0)))


if __name__ == "__main__":
    unittest.main()
