"""Rehashed substitutions against the exposed two-booking regression."""

import sys
import unittest
from base64 import decodebytes
from dataclasses import replace
from hashlib import sha256
from itertools import product
from math import nextafter
from pathlib import Path
from struct import pack
from zlib import decompress

from science.cooperation.verification.receipt import verify
from science.registers.provider import Score
from science.registers.triad_reader import Request, decode

_MODEL = "1eb4ad3d76d6dd0cb293e5d40f35cde919681a9ba2ea4207497a3fa521460956"
_FIRST = Request(
    Score(
        "b0f9c201173ee22c99f55379c4e67ced29820d7e7f28b94ac4edfc61aadc09f2",
        _MODEL,
        0.9991810446801976,
        14696360290613268845,
    ),
    (
        "b25dcaab4021b5191066e5d958e4855f9094a3c532828364b8de8851da9b786e",
        "242a02fa7ea03808e2869675cd15baac6e4827e9cd80cc45b4f189b5b46c23b4",
        "ae66a66c78a58d96d904fe4c12488c478ddee1302dce8a20b667115e94018d18",
    ),
    0.010357048545708876,
    0.010357048545708876,
)
_SECOND = Request(
    Score(
        "9c5e0f400e094cd46cdce3d16a441dde6e933fdeaa34c391f5a2387eacad3408",
        _MODEL,
        0.21040614931686416,
        16685911519135919207,
    ),
    (
        "a1b888c7af6b60a3ebaa73754dff2ba20860c40fc7b801c494aafdde5e3451b7",
        "6358d4a56e7ed927fb53d8c6837e8e0ecc84eb449619c29a9b8b5bf42c5c24f1",
        "05aef379ae256766eb93737016abe4b938cf948535eae27a0547160b82bdbf52",
    ),
    0.9349385547911037,
    0.21040614931686416,
)
_BOTH = (_FIRST, _SECOND)
_WIRE = decompress(
    decodebytes(Path(__file__).with_name("smoke.b64").read_bytes())
)
_SAMPLE = _WIRE[_WIRE.index(_SECOND.prefix()) :]


def _check_summary(p: float, q: float, gap: float) -> None:
    """Reissue the first tail pair and maximum gap in both representations."""
    header, body = _SAMPLE.split(b"\n", 1)
    fields = header.split(b"\t")
    fields[13] = format(p, ".16e").replace("e+", "e").encode("ascii")
    revised = (
        body[:-95]
        + pack("<d", p)
        + body[-87:-70]
        + pack("<d", q)
        + body[-62:-46]
        + pack("<d", gap)
        + body[-38:]
    )
    wire = b"\t".join(fields) + b"\n" + revised
    verify(wire, (_SECOND,), decode((_SECOND,), wire))


class ReceiptTest(unittest.TestCase):
    def test_both_integrated_tails_must_be_normal(self) -> None:
        for value in (nextafter(0.0, 1.0), nextafter(sys.float_info.min, 0.0)):
            for p, q in ((value, 1.0), (1.0, value)):
                with self.subTest(p=p, q=q), self.assertRaises(ValueError):
                    _check_summary(p, q, 0.0)
        _check_summary(sys.float_info.min, 1.0, 0.0)
        _check_summary(1.0, sys.float_info.min, 0.0)

    def test_two_chain_disagreement_must_fit_at_least_one_pair(self) -> None:
        for left, right in product((0.01, 0.125, 0.5, 0.875, 0.99), repeat=2):
            mean = (left + right) / 2
            _check_summary(mean, 1.0 - mean, abs(left - right))
        # The third edge admits up to 0.26725, exceeding the first two.
        _check_summary(0.1, 0.9, 0.26)
        for p in (0.1, 0.9):
            for gap in (0.27, 1.0):
                with self.subTest(p=p, gap=gap), self.assertRaises(ValueError):
                    _check_summary(p, 1.0 - p, gap)

    def test_pinned_smoke_includes_every_state_and_preserves_repeats(
        self,
    ) -> None:
        self.assertEqual(
            sha256(_WIRE).hexdigest(),
            "258c2b6a47b6df5ed42348e5c7eea81b2091ce6cde1b3fe919eda890a6ea8622",
        )
        evidence = decode(_BOTH, _WIRE)
        self.assertEqual(evidence[0].draws, "1" * 128)
        self.assertEqual(set(evidence[1].draws), set("01234"))
        verify(_WIRE, _BOTH, evidence)
        verify(_SAMPLE, (_SECOND,), evidence[1:])

    def test_rehashed_transfer_still_requires_matching_scientific_content(
        self,
    ) -> None:
        header, body = _SAMPLE.split(b"\n", 1)
        worlds = body.index(b"\x08triad-v1") + 18
        weights = worlds + 128 * 4 + 2
        for reason, changed in (
            ("profile", body.replace(b"population/v1", b"population/v2")),
            ("generation", body.replace(b"shape-review", b"shape-revieX")),
            ("question", body.replace(b"pair-question", b"pair-questioX")),
            ("prior", body.replace(b"ep-v1", b"ep-v2")),
            ("seed", body[:1198] + b"\x00" + body[1199:]),
            ("ordered root", body.replace(b"cmp-01-", b"cmp-02-")),
            ("model", body.replace(_MODEL.encode(), b"b" * 64)),
            (
                "score",
                body.replace(pack("<d", _SECOND.second), pack("<d", 0.1)),
            ),
            ("weight", body[:weights] + pack("<d", 0.0) + body[weights + 8 :]),
            (
                "order",
                body[:worlds]
                + body[worlds + 4 : worlds + 8]
                + body[worlds : worlds + 4]
                + body[worlds + 8 :],
            ),
            (
                "multiplicity",
                body[:worlds]
                + body[worlds + 4 : worlds + 8]
                + body[worlds + 4 :],
            ),
            ("summary", body[:-95] + pack("<d", 0.5) + body[-87:]),
            ("complement", body[:-70] + pack("<d", 0.5) + body[-62:]),
            ("chain gap", body[:-46] + pack("<d", float("nan")) + body[-38:]),
            ("reservation", body[:-38] + b"\x00" + body[-37:]),
            ("revision", body[:-1] + b"\x00"),
        ):
            with self.subTest(reason=reason):
                self.assertNotEqual(body, changed)
                wire = header + b"\n" + changed
                rewritten = decode((_SECOND,), wire)
                with self.assertRaises(ValueError):
                    verify(wire, (_SECOND,), rewritten)

    def test_summary_order_is_binding_even_at_equal_frequencies(self) -> None:
        record = decode((_SECOND,), _SAMPLE)[0]
        changed = _SAMPLE.replace(
            record.draws.encode(), record.draws[::-1].encode()
        )
        rewritten = decode((_SECOND,), changed)
        self.assertEqual(record.frequencies(), rewritten[0].frequencies())
        with self.assertRaises(ValueError):
            verify(changed, (_SECOND,), rewritten)

    def test_incomplete_or_foreign_batches_are_rejected(self) -> None:
        evidence = decode(_BOTH, _WIRE)
        for malformed in (_WIRE + b"x", _WIRE[:-1], _SAMPLE, b"x" * 133121):
            with self.assertRaises(ValueError):
                verify(malformed, _BOTH, evidence)
        with self.assertRaises(ValueError):
            verify(_WIRE, _BOTH[::-1], evidence)
        with self.assertRaises(ValueError):
            verify(_WIRE, _BOTH, evidence[::-1])
        with self.assertRaises(ValueError):
            verify(_WIRE, _BOTH, (replace(evidence[0], exact=()), evidence[1]))
        for invalid in (
            replace(_FIRST, anchor=replace(_FIRST.anchor, seed=0)),
            replace(_FIRST, anchor=replace(_FIRST.anchor, model="a" * 64)),
        ):
            wire = _WIRE.replace(_FIRST.prefix(), invalid.prefix(), 1)
            items = (invalid, _SECOND)
            with self.assertRaises(ValueError):
                verify(wire, items, evidence)


if __name__ == "__main__":
    unittest.main()
