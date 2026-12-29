"""Blind-action contract tests with constant register bytes and no solver."""

import unittest
from hashlib import sha256
from unittest.mock import patch

from pydantic import TypeAdapter
from science.cooperation import adapt_blind
from science.cooperation.adapt_link import Scored, Scores


def _wrap(body: bytes) -> bytes:
    return (
        sha256(body).hexdigest().encode() + b"\n" + body.hex().encode() + b"\n"
    )


def _records() -> bytes:
    """Fixed sentinel records differing only by their unique opaque IDs."""
    return b"".join(i.to_bytes(16, "big") + bytes(1023) for i in range(1000))


class BlindInputTest(unittest.TestCase):
    def test_require_exact_canonical_envelope(self) -> None:
        raw = _wrap(b"\xab" * 1039000)
        for malformed in (
            b"",
            _wrap(bytes(1039)),
            raw[:-1],
            raw + b"\n",
            raw.replace(b"\n", b"\r\n"),
            b"0" * 64 + raw[64:],
            raw[:65] + raw[65:].upper(),
            raw[:65] + b" " + raw[66:],
            raw[:65] + b"g" + raw[66:],
        ):
            with self.assertRaises(ValueError):
                adapt_blind.envelope(malformed)

    def test_reject_exposed_orientation_duplicate_ids_and_invalid_codes(
        self,
    ) -> None:
        raw = _records()
        for index in (19, 30, 1039 + 23, 1039 * 999 + 30):
            with (
                self.subTest(index=index),
                self.assertRaisesRegex(ValueError, "orientation"),
            ):
                adapt_blind.envelope(
                    _wrap(raw[:index] + b"\x01" + raw[index + 1 :])
                )
        with self.assertRaisesRegex(ValueError, "identifier"):
            adapt_blind.envelope(_wrap(raw[:1039] + raw[:1039] + raw[2078:]))
        with self.assertRaises(ValueError):
            adapt_blind.envelope(_wrap(raw[:31] + b"\x08" + raw[32:]))

    def test_keep_order_and_masked_audits(self) -> None:
        rows = adapt_blind.envelope(_wrap(_records()))
        self.assertEqual(
            tuple(f.uid for f in rows), tuple(f"{i:032x}" for i in range(1000))
        )
        self.assertTrue(all(f.audits == (0,) * 12 for f in rows))

    def test_refuse_unsupported_provider_before_training(self) -> None:
        def unsupported(name: str) -> str:
            self.assertEqual(name, "scikit-learn")
            return "0"

        with (
            patch.object(adapt_blind, "version", new=unsupported),
            self.assertRaises(ValueError),
        ):
            adapt_blind.restricted()

    def test_restricted_fit_retains_the_first_two_bits_of_each_pair(
        self,
    ) -> None:
        model = _Classifier()

        def training() -> tuple[list[tuple[int, ...]], list[int]]:
            return [(0, 1, 1, 0, 0, 1, 1, 0, 1), (1, 0, 0, 1, 1, 0, 0, 1, 0)], [
                1,
                0,
            ]

        def library(name: str) -> object:
            self.assertEqual(name, "sklearn.ensemble")
            return model

        def supported(name: str) -> str:
            self.assertEqual(name, "scikit-learn")
            return "1.9.1"

        with (
            patch.object(adapt_blind, "training_panel", new=training),
            patch.object(adapt_blind, "import_module", new=library),
            patch.object(adapt_blind, "version", new=supported),
        ):
            self.assertEqual(adapt_blind.restricted(), (0.75,) * 64)
            self.assertEqual(
                model.features, [(0, 1, 0, 0, 1, 0), (1, 0, 1, 1, 0, 1)]
            )
            self.assertEqual(model.labels, [1, 0])
            self.assertEqual(model.parameters, (0, False))
            self.assertEqual(
                model.patterns, [tuple(map(int, f"{i:06b}")) for i in range(64)]
            )
            model.probability = 0.8
            with self.assertRaises(ValueError):
                adapt_blind.restricted()

    def test_score_is_nested_and_keeps_verified_transfer_bytes(self) -> None:
        vector = (0.25,) * 24
        left = Scores(vector, vector, vector, vector, vector, "a" * 64, 2)
        right = Scores(vector, vector, vector, vector, vector, "b" * 64, 3)
        score = Scored(0, 1, "c" * 64, "d" * 64, left, right)
        row = adapt_blind.Measurement("0" * 32, score, 23, 29)
        raw = TypeAdapter(adapt_blind.Measurement).dump_json(row)
        self.assertIn(b'"scored":' + TypeAdapter(Scored).dump_json(score), raw)
        self.assertNotIn(b'"audits"', raw)


class _Array:
    def __init__(self, value: object) -> None:
        self.value = value

    def tolist(self) -> object:
        return self.value


class _Classifier:
    classes_ = _Array([0, 1])
    probability: float = 0.75

    def __init__(self) -> None:
        self.features: list[tuple[int, ...]] = []
        self.labels: list[int] = []
        self.patterns: list[tuple[int, ...]] = []
        self.parameters = (-1, True)

    def HistGradientBoostingClassifier(
        self, *, random_state: int, early_stopping: bool
    ) -> object:
        self.parameters = (random_state, early_stopping)
        return self

    def fit(self, x: list[tuple[int, ...]], y: list[int]) -> object:
        self.features, self.labels = x, y
        return self

    def predict_proba(self, x: list[tuple[int, ...]]) -> object:
        self.patterns = x
        return _Array([[0.25, self.probability] for _ in x])


if __name__ == "__main__":
    unittest.main()
