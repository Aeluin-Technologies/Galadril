"""Integrity checks on invented records without acquiring any trial."""

import json
import unittest
from hashlib import sha256

from science.cooperation.review_packet import read_packet
from science.cooperation.seal import NAMES


def _line(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def fixture(offset: int = 0) -> tuple[bytes, bytes]:
    """Make a synthetic shard for integration tests without using providers.

    The offset starts a distinct range of 200 fabricated source identifiers.
    Only the role and history digests represent the actual reference encoding.
    """
    scores = dict.fromkeys(NAMES, (0.25, 0.75) * 12)
    scores["AL"] = (0.5,) * 24
    scores["AEL"] = (0.75,) * 24
    statuses = {"AL": "unresolved", "AEL": "no_overlap"}
    results = {
        arm: {
            "status": statuses.get(arm, "conditional"),
            "estimate": None if arm in statuses else 1.0,
            "direct": None if arm in statuses else 1.0,
            "amarth_ns": 0 if arm in statuses else 5,
            "direct_ns": 0 if arm in statuses else 3,
        }
        for arm in NAMES
    }
    history = b"galadril/audit/v1\0" + (1).to_bytes(8, "big")
    payload = {
        "source": "SOURCE",
        "mandate": sha256(b"0\t0\t1\t2\n1\t0\t1\t3\n").hexdigest(),
        "history": sha256(history + b"left\0\x05right\0\x03").hexdigest(),
        "challenged": False,
        "layout": 1,
        "audits": (5, 3),
        "responses": (0.0, 1.0) * 12,
        "scores": scores,
        "results": results,
        "costs": dict.fromkeys(("context", *NAMES[:-1]), 8),
    }
    truth = {
        "source": "SOURCE",
        "effect": 1.0,
        "assignments": (0, 1) * 12,
        "profile": "stable",
        "trial": "TRIAL",
    }
    review = _line(payload) + b"\n"
    grade = _line(truth) + b"\n"
    reviews = bytearray()
    grades = bytearray()
    for i in range(offset, offset + 200):
        source = sha256(f"source:{i}".encode()).hexdigest().encode()
        trial = sha256(f"trial:{i}".encode()).hexdigest().encode()
        reviews.extend(review.replace(b"SOURCE", source))
        grades.extend(grade.replace(b"SOURCE", source).replace(b"TRIAL", trial))
    return bytes(reviews), bytes(grades)


class ReviewPacketTest(unittest.TestCase):
    """Retain supported decisions and both scientific refusal classes."""

    def setUp(self) -> None:
        self.reviews, self.grades = fixture()

    def test_round_trip_without_grade_fields_in_decision(self) -> None:
        rows = read_packet(self.reviews, self.grades)
        self.assertEqual(len(rows), 200)
        review, grade = rows[0]
        self.assertEqual(review.source, grade.source)
        self.assertEqual(review.responses, (0.0, 1.0) * 12)
        self.assertEqual(grade.assignments, (0, 1) * 12)
        self.assertEqual(review.results["A"].estimate, 1.0)
        self.assertEqual(review.results["A"].direct, 1.0)
        self.assertIsNone(review.results["AL"].direct)
        self.assertIsNone(review.results["AEL"].direct)
        self.assertEqual(review.results["AL"].status, "unresolved")
        self.assertEqual(review.results["AEL"].status, "no_overlap")
        self.assertEqual(review.scores["matched"], review.scores["AGE"])
        self.assertFalse(hasattr(review, "effect"))

    def test_require_both_providers_and_the_empirical_contrast(self) -> None:
        original = b'"estimate":1.0,"direct":1.0'
        for replacement in (
            b'"estimate":1.0',
            b'"estimate":1.0,"direct":null',
            b'"estimate":1.0000000008,"direct":0.9999999992',
            b'"estimate":1.0000000008,"direct":1.0000000016',
            b'"estimate":1.0000000016,"direct":1.0000000008',
        ):
            changed = self.reviews.replace(original, replacement, 1)
            with self.subTest(replacement), self.assertRaises(ValueError):
                read_packet(changed, self.grades)
        changed = self.reviews.replace(
            original, b'"estimate":1.0,"direct":1.0000000008', 1
        )
        review, _ = read_packet(changed, self.grades)[0]
        self.assertEqual(review.results["A"].direct, 1.0000000008)

    def test_reject_bad_framing_alignment_and_reuse(self) -> None:
        r, g = self.reviews, self.grades
        first, _, rest = g.partition(b"\n")
        for reviews, grades in (
            (r[:-1], g),
            (r, g + b"\n"),
            (r, rest + first + b"\n"),
            (r.partition(b"\n")[2], rest),
            (r.replace(b"{", b'{"layout":1,', 1), g),
            (r.replace(b"{", b'{"effect":1.0,', 1), g),
            (r, g.replace(b"{", b'{"scores":{},', 1)),
            (r, b" " * 2048 + g),
        ):
            with self.assertRaises(ValueError):
                read_packet(reviews, grades)
        one, two = g.splitlines()[:2]
        for field in (b'"source":"', b'"trial":"'):
            old, new = (v.partition(field)[2][:64] for v in (one, two))
            with self.assertRaises(ValueError):
                read_packet(r.replace(old, new), g.replace(old, new))

    def test_reject_forged_decisions(self) -> None:
        for old, new in (
            (b'"challenged":false', b'"challenged":0'),
            (b'"audits":[5,3]', b'"audits":[3,5]'),
            (b'"layout":1', b'"layout":true'),
            (b'"responses":[0.0', b'"responses":[NaN'),
            (b'"matched":[0.25', b'"matched":[0.125'),
            (b'"AL":[0.5', b'"AL":[1.25'),
            (b'"AGEL":[', b'"other":['),
            (b'"context":8', b'"exact":8'),
            (b'"estimate":1.0', b'"estimate":1.25'),
            (b'"estimate":null', b'"estimate":0.0'),
            (b'"estimate":1.0', b'"estimate":null'),
            (b'"direct":null', b'"direct":0.0'),
            (b'"direct":1.0', b'"direct":NaN'),
            (b'"amarth_ns":5', b'"amarth_ns":-1'),
            (b'"amarth_ns":5', b'"amarth_ns":300000000000'),
            (b'"amarth_ns":0', b'"amarth_ns":1'),
            (b'"direct_ns":0', b'"direct_ns":1'),
            (b'"no_overlap"', b'"unresolved"'),
            (b'"conditional"', b'"no_overlap"'),
            (b'"unresolved"', b'"provider_error"'),
            (b'"conditional"', b'"provider_error"'),
        ):
            changed = self.reviews.replace(old, new, 1)
            self.assertNotEqual(changed, self.reviews)
            with self.subTest(field=old), self.assertRaises(ValueError):
                read_packet(changed, self.grades)

    def test_reject_invalid_truth(self) -> None:
        for old, new in (
            (b'"effect":1.0', b'"effect":2.0'),
            (b'"stable"', b'"unknown"'),
            (b'"assignments":[0', b'"assignments":[false'),
            (b'"assignments":[0,1,', b'"assignments":['),
            (b'"trial":"', b'"trial":"x'),
        ):
            with self.subTest(field=old), self.assertRaises(ValueError):
                read_packet(self.reviews, self.grades.replace(old, new, 1))


if __name__ == "__main__":
    unittest.main()
