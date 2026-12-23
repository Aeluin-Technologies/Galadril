"""Verify the standalone worker's private input boundary."""

import json
import unittest
from io import BytesIO

from science.engine.runner import predict, serve


class WorkerTest(unittest.TestCase):
    def test_bounded_stream(self) -> None:
        for count, status in ((1, 0), (128, 0), (129, 2)):
            out = BytesIO()
            self.assertEqual(serve(BytesIO(b"invalid\n" * count), out), status)
            self.assertEqual(
                out.getvalue(), b'{"error":"invalid_case"}\n' * min(count, 128)
            )

    def test_blind_task_rejects_references(self) -> None:
        for field in ("edges", "labels", "truth", "selection"):
            with self.assertRaises(ValueError):
                predict(
                    json.dumps(
                        {
                            "seed": 42,
                            "task": "discovery",
                            "rows": [
                                {
                                    "index": i,
                                    "timestamp": str(i),
                                    "values": [
                                        ["x1", str(i)],
                                        ["x2", str(i**2)],
                                    ],
                                }
                                for i in range(32)
                            ],
                            "max_lag": 1,
                            field: [],
                        }
                    ).encode()
                )

    def test_forecast_does_not_accept_future_inputs(self) -> None:
        data = {
            "seed": 42,
            "task": "forecast",
            "rows": [
                {"index": i, "timestamp": str(i), "values": [["x1", str(i)]]}
                for i in range(10)
            ],
            "channel": "x1",
            "horizon": 2,
            "order": 0,
        }
        self.assertEqual(
            predict(json.dumps(data).encode()), b'{"points":[9.0,9.0]}'
        )
        stream = BytesIO(b"invalid\n" + json.dumps(data).encode())
        output = BytesIO()
        self.assertEqual(serve(stream, output), 0)
        self.assertEqual(
            output.getvalue(),
            b'{"error":"invalid_case"}\n{"points":[9.0,9.0]}\n',
        )
        with self.assertRaises(ValueError):
            predict(json.dumps({**data, "future": []}).encode())


if __name__ == "__main__":
    unittest.main()
