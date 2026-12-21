"""Negative controls for the read-only benchmark collector."""

import json
import unittest

import httpx

from science.operations import Window, queries
from science.operations.grafana import collect


class OperationsTest(unittest.TestCase):
    def test_partial_or_misdirected_samples(self) -> None:
        replies = iter(
            [
                '{"result":[]}',
                '{"result":[{"metric":{"tenant":"secret"},"value":[600,"3"]}]}',
                '{"result":[{"metric":{},"value":[590,"1"]}]}',
                '{"result":[{"metric":{},"value":[600,"1"]},{"metric":{},"value":[600,"2"]}]}',
            ]
        )

        def reply(request: httpx.Request) -> httpx.Response:
            data = next(replies, None)
            if data is None:
                return httpx.Response(
                    302, headers={"Location": "https://example.invalid"}
                )
            return httpx.Response(
                200,
                text='{"status":"success","data":{"resultType":"vector",'
                + data[1:]
                + "}",
            )

        report = collect(
            Window(300, 600, "jvm"),
            "private",
            transport=httpx.MockTransport(reply),
        )
        self.assertFalse(report.values)
        self.assertEqual(
            list(report.gaps.values())[:5],
            ["absent", "invalid", "invalid", "invalid", "unavailable"],
        )
        self.assertNotIn("secret", json.dumps(report.gaps))

    def test_windows(self) -> None:
        for period in (0, -30, 59, 86401):
            with self.assertRaises(ValueError):
                Window(100, 100 + period, "native")
        for period in range(60, 86400, 251):
            expressions = queries(Window(100, 100 + period, "native"))
            self.assertTrue(
                all(f"[{period}s]" in e for e in expressions.values())
            )
            self.assertIn(
                'galadril_intake_engine="native"',
                expressions["intake_route_p95_seconds"],
            )
            self.assertEqual(len(expressions), len(set(expressions.values())))

    def test_fixed_queries(self) -> None:
        def reply(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.host, "127.0.0.1")
            self.assertEqual(request.url.params["time"], "600")
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "vector",
                        "result": [{"metric": {}, "value": [600, "0"]}],
                    },
                },
            )

        report = collect(
            Window(300, 600, "jvm"),
            "private",
            transport=httpx.MockTransport(reply),
        )
        self.assertTrue(report.complete)
        self.assertEqual(report.values["ray_round_trip_p99_seconds"], 0)

    def test_no_false_zero(self) -> None:
        def reply(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "status": "success",
                    "data": {
                        "resultType": "vector",
                        "result": [{"metric": {}, "value": [600, "NaN"]}],
                    },
                },
            )

        report = collect(
            Window(300, 600, "jvm"),
            "private",
            transport=httpx.MockTransport(reply),
        )
        self.assertFalse(report.complete)
        self.assertFalse(report.values)
        self.assertTrue(report.gaps)

    def test_denial_stops_and_redacts(self) -> None:
        calls = 0

        def reply(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(403, text="sensitive")

        report = collect(
            Window(300, 600, "jvm"),
            "private",
            transport=httpx.MockTransport(reply),
        )
        self.assertEqual(calls, 1)
        self.assertFalse(report.complete)
        self.assertIn("denied", report.gaps.values())
        self.assertNotIn("sensitive", json.dumps(report.gaps))


if __name__ == "__main__":
    unittest.main()
