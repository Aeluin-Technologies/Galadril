"""Exact polynomial integrals for a frozen, outcome-blind synthetic roster."""

import unittest
from base64 import decodebytes
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from math import fsum
from pathlib import Path
from zlib import decompress

from pydantic import TypeAdapter
from science.allocation.generator import generate
from science.cooperation.matched.calibration import calibrate
from science.cooperation.projection import Mandate, Projected, project
from science.registers.triad_reader import Request, decode
from science.registers.triads import Booking

type Polynomial = tuple[int, ...]


def _fixture(name: str, expected: str) -> bytes:
    data = decompress(decodebytes(Path(__file__).with_name(name).read_bytes()))
    if sha256(data).hexdigest() != expected:
        raise ValueError("Unexpected controlled data")
    return data


_REQUESTS = TypeAdapter(tuple[Request, ...]).validate_json(
    _fixture(
        "requests.b64",
        "612bda1e9eb186e61e6e8eecc822a264b98c141c6ab17d7d708a35e0d9b4ed13",
    ),
    strict=True,
)
_WIRE = _fixture(
    "wire.b64",
    "358f41078d9acd06cbc1e3d34227824121dfa68fbafa8a275b189eb417d75bf5",
)
_EVIDENCE = decode(_REQUESTS, _WIRE)


def _roster() -> tuple[Booking, ...]:
    frame = Projected.blind(
        generate(b"public development tests only!!!", "development", 0).visible
    )
    mandate = Mandate.verify(
        frame,
        b"0\t0\t1\t2\n1\t0\t1\t3\n",
        b"17\t3\tdd0f2d59e7ac051d808ea92614f681242b5967498956e44664779c08aa3560cb\n",
    )
    return project(frame, mandate)["challenge"]


def _multiply(*factors: Polynomial) -> Polynomial:
    coefficients: Polynomial = (1,)
    for factor in factors:
        out = [0] * (len(coefficients) + len(factor) - 1)
        for i, x in enumerate(coefficients):
            for j, y in enumerate(factor):
                out[i + j] += x * y
        coefficients = tuple(out)
    return coefficients


def _add(*terms: Polynomial) -> Polynomial:
    return tuple(
        sum(t[i] for t in terms if i < len(t))
        for i in range(max(map(len, terms)))
    )


def _factors(row: Booking) -> tuple[Polynomial, Polynomial]:
    """Compute unnormalized ownership and partition functions over integers."""
    a, b, c = (
        _multiply(
            *(
                (1, k * bit - 1)
                for bit, k in zip(pair.fields(), (8, 16, 32), strict=True)
            )
        )
        for pair in row.pairs()
    )
    owner = _add(_multiply((2,), a, b, c), a)
    return owner, _add(owner, b, c, (1,))


def _integral(polynomial: Polynomial) -> Fraction:
    return sum(
        (Fraction(value, i + 1) for i, value in enumerate(polynomial)),
        start=Fraction(),
    )


class CalibrationTest(unittest.TestCase):
    """Check one shared quality distribution against exact rational arithmetic."""

    def test_joint_law(self) -> None:
        rows = _roster()
        result = calibrate(rows, _REQUESTS, _EVIDENCE, _WIRE)
        self.assertEqual(len(result.scores), 24)
        self.assertEqual(len(result.law), 109)
        self.assertAlmostEqual(fsum(w for w, _ in result.law), 1, delta=1e-12)
        for weight, conditionals in result.law:
            self.assertTrue(0 < weight <= 1)
            self.assertEqual(len(conditionals), 24)
            self.assertTrue(all(0 <= p <= 1 for p in conditionals))
        factors = tuple(_factors(row) for row in rows)
        owners = tuple(owner for owner, _ in factors)
        totals = tuple(total for _, total in factors)
        q = Fraction(4, 5)
        for i, (owner, total) in enumerate(factors):
            a = sum((x * q**j for j, x in enumerate(owner)), start=Fraction())
            b = sum((x * q**j for j, x in enumerate(total)), start=Fraction())
            self.assertAlmostEqual(result.fixed[i], float(a / b), delta=1e-10)
            self.assertAlmostEqual(
                result.independent[i],
                float(_integral(owner) / _integral(total)),
                delta=1e-10,
            )
        product = _multiply(*totals)
        mass = _integral(product)
        self.assertAlmostEqual(
            result.quality, float(_integral((0, *product)) / mass), delta=1e-10
        )
        for i, p in enumerate(result.scores):
            self.assertAlmostEqual(
                p, fsum(w * c[i] for w, c in result.law), delta=1e-12
            )
        for index in (0, 11, 23):
            numerator = _multiply(
                *totals[:index], owners[index], *totals[index + 1 :]
            )
            self.assertAlmostEqual(
                result.scores[index],
                float(_integral(numerator) / mass),
                delta=1e-10,
            )

    def test_moments_must_belong_to_the_same_law(self) -> None:
        result = calibrate(_roster(), _REQUESTS, _EVIDENCE, _WIRE)
        with self.assertRaises(ValueError):
            replace(result, quality=0.0)
        with self.assertRaises(ValueError):
            replace(result, scores=(0.5,) * 24)
        with self.assertRaises(ValueError):
            replace(result, law=result.law[:-1])

    def test_reject_substitutions_before_returning_scores(self) -> None:
        rows = _roster()
        first = rows[0]
        altered = replace(first, direct=replace(first.direct, alias="f" * 64))
        for bad in (rows[::-1], rows[:-1], (altered, *rows[1:]), (first,) * 24):
            with self.assertRaises(ValueError):
                calibrate(bad, _REQUESTS, _EVIDENCE, _WIRE)
        for evidence, wire in (
            (_EVIDENCE[::-1], _WIRE),
            (_EVIDENCE, _WIRE[:-1]),
        ):
            with self.assertRaises(ValueError):
                calibrate(rows, _REQUESTS, evidence, wire)


if __name__ == "__main__":
    unittest.main()
