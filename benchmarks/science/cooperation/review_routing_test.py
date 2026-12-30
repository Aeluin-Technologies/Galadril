"""Fixed decision and custody checks with no population acquisition."""

import unittest
from hashlib import sha256
from io import BytesIO
from unittest.mock import patch
from zlib import compress

from amarth.reassessment.calibration import Calibration, Method
from amarth.reassessment.selection import Basis
from science.cooperation.review_analysis import analyze, main
from science.cooperation.review_packet import read_packet
from science.cooperation.review_packet_test import fixture
from science.cooperation.review_routing import (
    decode,
    observations,
    qualify,
    replay,
)


class RoutingTest(unittest.TestCase):
    """No routing on field scores alone and no recycled observations."""

    def test_no_positive_certificate_retains_a(self) -> None:
        pairs = read_packet(*fixture())
        raw = observations(pairs)
        policy = qualify(raw, expected=200)
        self.assertTrue(all(c.effect == 0 for c in policy.certificates))
        with self.assertRaises(ValueError):
            replay(pairs[0][0], policy)
        review, _ = read_packet(*fixture(200))[0]
        self.assertEqual(replay(review, policy).calls, ("A",))
        self.assertEqual(replay(review, policy).selected, "A")

    def test_comparison_requires_reproducible_fit_and_valid_premises(
        self,
    ) -> None:
        review, _ = read_packet(*fixture())[0]
        rows = read_packet(*fixture(200))
        policy = qualify(observations(rows), expected=200)
        with patch.object(
            Calibration, "choose", return_value=Method("challenge", 3)
        ):
            trace = replay(review, policy)
            self.assertEqual(trace.calls, ("A", "challenge"))
            self.assertEqual(trace.state, "agreement")
            with patch(
                "science.cooperation.review_routing._Reader.examine",
                return_value=Basis.DISPUTED,
            ):
                with self.assertRaisesRegex(ValueError, "disposition"):
                    replay(review, policy)
            review.scores["challenge"] = (0.75, 0.25) * 12
            with self.assertRaisesRegex(ValueError, "Lazy fit"):
                replay(review, policy)
            review.results["challenge"] = review.results[
                "challenge"
            ].model_copy(update={"estimate": -1.0, "direct": -1.0})
            self.assertEqual(replay(review, policy).state, "revised")
        with patch.object(Calibration, "choose", return_value=Method("A", 0)):
            with self.assertRaisesRegex(ValueError, "repeated analysis"):
                replay(review, policy)
        with patch.object(Calibration, "choose", return_value=Method("AL", 1)):
            self.assertEqual(replay(review, policy).state, "retained")

    def test_truncated_duplicated_or_cross_phase_envelopes(self) -> None:
        fields = (b"calibrate", *fixture() * 8)
        body = compress(b"\x00".join(fields))
        sealed = sha256(body).digest() + body
        for data, phase in (
            (sealed, "evaluate"),
            (sealed[:-1], "calibrate"),
            (sealed, "calibrate"),
            (sealed, "test"),
            (sha256(b"bad").digest() + b"bad", "calibrate"),
            (sha256(body + body).digest() + body + body, "calibrate"),
        ):
            with self.assertRaises(ValueError):
                decode(data, phase)

    def test_calibration_and_grade_are_separated(self) -> None:
        pairs = read_packet(*fixture())
        raw = observations(pairs)
        policy = qualify(raw, expected=200)
        other = read_packet(*fixture(200))[:4]
        with patch("science.cooperation.review_analysis.publish") as publish:
            report = analyze(other, policy)
            self.assertEqual(publish.call_count, 1)
        self.assertEqual(report["environments"], 4)
        self.assertEqual(report["selected"], "selective")

    def test_disclose_certificate_before_grade(self) -> None:
        prefix = "science.cooperation.review_analysis."
        cases = read_packet(*fixture())[:2]
        policy = qualify(observations(cases), expected=2)
        published: list[str] = []

        def collect(name: str, data: bytes) -> None:
            self.assertTrue(data)
            published.append(name)

        with (
            patch(prefix + "sample", return_value={}),
            patch(prefix + "Path.open", return_value=BytesIO(b"fixture")),
            patch(prefix + "decode", return_value=(cases, b"prior")),
            patch(prefix + "qualify", return_value=policy),
            patch(prefix + "analyze", return_value={}),
            patch(prefix + "publish", side_effect=collect),
        ):
            main("evaluate")
        self.assertEqual(
            published, ["certificate.json", "evaluation.json", "stage.json"]
        )
        with self.assertRaises(ValueError):
            main("test")

    def test_intershard_roster(self) -> None:
        parts = [b"calibrate"]
        for i in range(8):
            parts.extend(fixture(200 * i))
        body = compress(b"\x00".join(parts))
        rows, calibration = decode(sha256(body).digest() + body, "calibrate")
        self.assertEqual(len(rows), 1600)
        self.assertIsNone(calibration)


if __name__ == "__main__":
    unittest.main()
