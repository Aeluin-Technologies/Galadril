"""Controlled regression for a pre-outcome, verified T1 comparison."""

import unittest
from base64 import decodebytes
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from zlib import decompress

from pydantic import TypeAdapter
from science.cooperation.matched.scores import compare
from science.registers.triad_reader import Request, decode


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


class ScoresTest(unittest.TestCase):
    """Preserve every booking and draw, rejecting incomplete exchanges."""

    def test_exact_parity_and_counting(self) -> None:
        scores = compare(_WIRE, _REQUESTS, _EVIDENCE)
        self.assertEqual(len(_REQUESTS), 24)
        for i, (request, record) in enumerate(
            zip(_REQUESTS, _EVIDENCE, strict=True)
        ):
            self.assertEqual(scores.direct[i], request.anchor.probability)
            self.assertEqual(scores.exact[i], sum(record.exact[:2]))
            self.assertAlmostEqual(scores.flat[i], scores.exact[i], delta=1e-12)
            count = sum(code in "01" for code in record.draws)
            self.assertEqual(scores.empirical[i], count / 128)
            self.assertNotEqual(scores.empirical[i], scores.exact[i])
            self.assertNotEqual(scores.direct[i], scores.exact[i])

    def test_parity_and_score_bounds_fail_closed(self) -> None:
        scores = compare(_WIRE, _REQUESTS, _EVIDENCE)
        with self.assertRaisesRegex(ValueError, "disagree"):
            replace(scores, flat=scores.direct)
        with self.assertRaisesRegex(ValueError, "Invalid"):
            replace(scores, empirical=(float("nan"), *scores.empirical[1:]))

    def test_complete_ordered_batch_required(self) -> None:
        first = _WIRE[: _WIRE.index(_REQUESTS[1].prefix())]
        for wire, requests, evidence in (
            (first, _REQUESTS[:1], _EVIDENCE[:1]),
            (_WIRE[:-1], _REQUESTS, _EVIDENCE),
            (_WIRE, _REQUESTS[::-1], _EVIDENCE),
            (_WIRE, _REQUESTS, _EVIDENCE[::-1]),
            (_WIRE, (_REQUESTS[0],) * 24, _EVIDENCE),
            (_WIRE, _REQUESTS, _EVIDENCE[:-1]),
        ):
            with self.assertRaises(ValueError):
                compare(wire, requests, evidence)

    def test_modified_body_even_after_decoding(self) -> None:
        changed = _WIRE.replace(b"population/v1", b"population/v2", 1)
        self.assertNotEqual(changed, _WIRE)
        with self.assertRaises(ValueError):
            compare(changed, _REQUESTS, decode(_REQUESTS, changed))

    def test_nonfinite_or_substituted_data(self) -> None:
        first = _REQUESTS[0]
        for p in (float("nan"), float("inf"), -0.1, 1.0, 0.5):
            with self.assertRaises(ValueError):
                compare(
                    _WIRE, (replace(first, second=p), *_REQUESTS[1:]), _EVIDENCE
                )
            invalid = replace(_EVIDENCE[0], exact=(p, *_EVIDENCE[0].exact[1:]))
            with self.assertRaises(ValueError):
                compare(_WIRE, _REQUESTS, (invalid, *_EVIDENCE[1:]))


if __name__ == "__main__":
    unittest.main()
