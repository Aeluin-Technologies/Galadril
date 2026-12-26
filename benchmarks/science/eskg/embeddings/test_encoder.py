"""Ranking and profile guards without model access."""

import itertools
import math
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from embeddings.encoder import Encoder, dense_order, hybrid_order


class RankingTest(unittest.TestCase):
    def test_artifact_rejected_before_native_load(self) -> None:
        with TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "Qwen3-Embedding-0.6B-Q8_0.gguf").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                Encoder(folder)

    def test_signed_cosine_and_ordinal_ties(self) -> None:
        x = (1.0,) + (0.0,) * 1023
        y = (0.0,) + x[:-1]
        z = (-1.0,) + x[1:]
        self.assertEqual(dense_order(x, (z, y, x, x)), (2, 3, 1, 0))
        for bad in (x[:-1], (0.0,) * 1024, (math.nan,) + x[1:]):
            with self.assertRaises(ValueError):
                dense_order(x, (bad,))

    def test_permutation_against_independent_reciprocal_ranks(self) -> None:
        for semantic in itertools.permutations(range(5)):
            for lexical in ((), (3, 0), (1, 4, 2, 3, 0)):

                def score(
                    i: int,
                    branches: tuple[tuple[int, ...], ...] = (lexical, semantic),
                ) -> float:
                    return sum(
                        1 / (61 + row.index(i)) for row in branches if i in row
                    )

                expected = sorted(range(5), key=lambda i: (-score(i), i))
                self.assertEqual(
                    hybrid_order(lexical, semantic), tuple(expected)
                )
        self.assertEqual(hybrid_order((10, 2), (2, 10)), (2, 10))

    def test_fusion_refuses_invalid_inputs(self) -> None:
        for bad in ((-1,), (1, 1), tuple(range(257))):
            with self.assertRaises(ValueError):
                hybrid_order(bad, (1, 0))


if __name__ == "__main__":
    unittest.main()
