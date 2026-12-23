"""Cross-role regression tests for blind projections and private decisions."""

import json
import unittest
from hashlib import sha256

from science.contracts import Edge, Observation
from science.pilot.design import Trial, future


class TrialTest(unittest.TestCase):
    def test_blind(self) -> None:
        rows = (Observation(0, "1", (("x0", "2"),)),)
        case = Trial("private", "discovery", rows)
        for word in (b"private", b"edges", b"truth", b"expert"):
            self.assertNotIn(word, case.encode())
        with self.assertRaises(ValueError):
            Trial("leak", "autonomous", rows, rows, (Edge("x0", "x0", 1),))
        with self.assertRaises(ValueError):
            case.parse(b'{"sha256":"wrong","prediction":{"edges":[]}}')

    def test_rejection_reasons_are_closed(self) -> None:
        case = Trial(
            "private", "discovery", (Observation(0, "0", (("x0", "9"),)),)
        )
        digest = sha256(case.encode()).hexdigest().encode()
        envelope = b'{"sha256":"' + digest + b'","prediction":{"error":"'
        case.parse(envelope + b'rank_deficient"}}')
        with self.assertRaises(ValueError):
            case.parse(envelope + b'arbitrary exception text"}}')
        with self.assertRaises(ValueError):
            Trial("hidden", "forecast", (), unavailable=True).encode()

    def test_only_exact_role_and_vocabulary_can_be_scored(self) -> None:
        observations = (Observation(0, "0", (("x0", "2"), ("x1", "5"))),)
        graph = Trial("hidden", "discovery", observations)
        expert = Trial(
            "hidden",
            "expert",
            observations,
            observations,
            (Edge("x0", "x1", 1),),
        )
        forecast = Trial(
            "hidden", "forecast", observations, channel="x0", targets=(2.0,)
        )

        def response(case: Trial, prediction: object) -> bytes:
            return json.dumps(
                dict(
                    sha256=sha256(case.encode()).hexdigest(),
                    prediction=prediction,
                )
            ).encode()

        edge = dict(source="x0", target="x1", lag=1)
        graph.parse(response(graph, dict(edges=[edge])))
        expert.parse(response(expert, dict(ranking=["x0", "x1"])))
        forecast.parse(response(forecast, dict(points=[2.5])))
        for case, invalid in (
            (graph, dict(edges=[edge, edge])),
            (graph, dict(edges=[dict(edge, target="x0")])),
            (graph, dict(edges=[dict(edge, lag=4)])),
            (graph, dict(edges=[dict(edge, source="x2")])),
            (graph, dict(points=[1.0])),
            (expert, dict(ranking=["x0", "x1", "x0"])),
            (expert, dict(ranking=["x0"])),
            (forecast, dict(points=[])),
        ):
            with self.assertRaises(ValueError):
                case.parse(response(case, invalid))

    def test_future(self) -> None:
        rows = tuple(
            Observation(i, str(i), (("x0", str(i)),)) for i in range(132)
        )
        for case in future("blind", rows):
            self.assertEqual(len(case.training), 128)
            self.assertNotIn(b'"131"', case.encode())
            self.assertEqual(case.targets, (128.0, 129.0, 130.0, 131.0))


if __name__ == "__main__":
    unittest.main()
