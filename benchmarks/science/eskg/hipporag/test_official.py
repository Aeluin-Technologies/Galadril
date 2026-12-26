"""Private synthetic control cases for pinned HippoRAG 2 retrieval."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from official import HiddenError, Index, MissingSeeds, Refused, prepare

_PROFILE = "c" * 64
_TEXTS = ("Alice works at the lab.", "The lab is in Lyon.", "Elsewhere.")
_FACTS = (
    (("Alice", "works at", "lab"),),
    (("lab", "is in", "Lyon"),),
    (),
)


class Retrieval(unittest.TestCase):
    """Distinguish graph runs from upstream dense fallback and failed attempts."""

    def test_sink(self) -> None:
        """Silence upstream progress without permission to open a device."""
        from official import _private

        with patch("builtins.open", side_effect=PermissionError), _private():
            print("synthetic-progress")

    def test_graph(self) -> None:
        """Run real upstream indexing with local grounded triples and recognition."""
        scope = prepare(_TEXTS, _FACTS)
        self.assertIn("Alice works at lab", scope.inputs)
        with TemporaryDirectory() as root:
            with Index(
                Path(root), scope, vectors(scope.inputs), _PROFILE
            ) as index:
                ranking = index.retrieve("Where does Alice work?", (1.0, 0.0))
                self.assertTrue(ranking.used_graph)
                self.assertEqual(sorted(ranking.order), [0, 1, 2])
                with self.assertRaises(Refused):
                    index.retrieve("replay", (1.0, 0.0))
            self.assertFalse(list(Path(root).iterdir()))

    def test_dense(self) -> None:
        """No fact means dense fallback, including aliases in original ordinal order."""
        texts = (*_TEXTS, _TEXTS[0])
        scope = prepare(texts, ((), (), (), ()))
        self.assertEqual(scope.inputs, _TEXTS)
        with (
            TemporaryDirectory() as root,
            Index(Path(root), scope, vectors(scope.inputs), _PROFILE) as index,
        ):
            ranking = index.retrieve("Alice", (1.0, 0.0))
            self.assertFalse(ranking.used_graph)
            self.assertEqual(ranking.order[:2], (0, 3))
            self.assertEqual(ranking.order, (0, 3, 1, 2))
            self.assertEqual(sorted(ranking.upstream_order), [0, 1, 2, 3])
            self.assertEqual(ranking.aliases, 1)

    def test_silent_fallback(self) -> None:
        """Upstream swallows reranking errors. Such a failure must receive zero credit."""
        scope = prepare(_TEXTS, _FACTS)
        with (
            TemporaryDirectory() as root,
            Index(Path(root), scope, vectors(scope.inputs), _PROFILE) as index,
            patch(
                "galadril_scribe.official_hipporag._Recognition.__call__",
                side_effect=ValueError("private"),
            ),
            self.assertRaises(HiddenError),
        ):
            index.retrieve("Alice", (1.0, 0.0))

    def test_seed_loss(self) -> None:
        """A missing selection without an upstream error is a separate failure."""
        scope = prepare(_TEXTS, _FACTS)
        with (
            TemporaryDirectory() as root,
            Index(Path(root), scope, vectors(scope.inputs), _PROFILE) as index,
            patch(
                "galadril_scribe.official_hipporag._Recognition.__call__",
                return_value=([], [], {}),
            ),
            self.assertRaises(MissingSeeds),
        ):
            index.retrieve("Alice", (1.0, 0.0))

    def test_scope(self) -> None:
        """Reject omitted facts, empty endpoints, oversize histories and ambiguous aliases."""
        for texts, facts in (
            (_TEXTS, ((),)),
            (("x",), ((("x", "is", "???"),),)),
            (("x",) * 257, ((),) * 257),
            ((_TEXTS[0], _TEXTS[0]), (_FACTS[0], ())),
        ):
            with self.assertRaises(Refused):
                prepare(texts, facts)

    def test_vectors(self) -> None:
        """No partial vector inventory or malformed value may silently switch arms."""
        scope = prepare(_TEXTS, _FACTS)
        with TemporaryDirectory() as root:
            for bad in ((), ((0.0, 0.0),), ((float("nan"), 1.0),)):
                with self.assertRaises(Refused):
                    with Index(
                        Path(root), scope, bad * len(scope.inputs), _PROFILE
                    ):
                        self.fail()
            self.assertFalse(list(Path(root).iterdir()))


def vectors(texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
    """Synthetic vectors deliberately separate passages without a language model."""
    return tuple(
        (1.0, 0.0) if "alice" in text.casefold() else (0.0, 1.0)
        for text in texts
    )


if __name__ == "__main__":
    unittest.main()
