"""Private Docker evidence without a Docker daemon."""

import json
import unittest

import httpx

from scientific.resources import collect


class Environment:
    async def cpu_vision_container_ids(
        self, services: tuple[str, ...]
    ) -> tuple[str, ...]:
        return tuple(f"{i:064x}" for i in range(len(services)))


class Workers:
    def container_ids(self) -> tuple[str, ...]:
        return ("a" * 64, "b" * 64)


class ResourcesTest(unittest.IsolatedAsyncioTestCase):
    async def test_known_restart_invalidates_even_increasing_cpu(self) -> None:
        calls = 0
        result: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            if request.url.path.endswith("/logs"):
                payload = b"Error: Authorization(Denied)\n"
                return httpx.Response(
                    200,
                    content=b"\x02\0\0\0"
                    + len(payload).to_bytes(4, "big")
                    + payload,
                )
            if request.url.path.endswith("/json"):
                key = request.url.path.split("/")[2]
                if key == "0" * 64:
                    return httpx.Response(503, text="private")
                return httpx.Response(
                    200,
                    json={
                        "Id": key,
                        "Config": {"Env": ["private"]},
                        "State": {
                            "Running": False,
                            "ExitCode": 1 if key == f"{4:064x}" else 137,
                            "OOMKilled": key == f"{3:064x}",
                            "Error": "private",
                        },
                    },
                )
            calls += 1
            return httpx.Response(
                200,
                json={
                    "cpu_stats": {"cpu_usage": {"total_usage": calls}},
                    "memory_stats": {"usage": 100},
                },
            )

        async with httpx.AsyncClient(
            base_url="http://docker", transport=httpx.MockTransport(handler)
        ) as client:
            with self.assertRaises(RuntimeError):
                async with collect(
                    client, Environment(), Workers(), "restart"
                ) as result:
                    raise RuntimeError("private")
        encoded = json.dumps(result)
        self.assertNotIn("private", encoded)
        self.assertFalse(result["completed"])
        self.assertIn('"intake": "unavailable"', encoded)
        self.assertIn('"vision-cpu-command-worker": "oom_killed"', encoded)
        self.assertEqual(result["causal_exit"], "authorization_denied")
        self.assertIn('"vision-cpu-worker": "exit_137"', encoded)
        self.assertEqual(encoded.count('"cpu_ns": null'), 1)
        self.assertEqual(encoded.count('"cpu_ns": 7'), 6)

    async def test_complete_deltas_without_identity(self) -> None:
        requested: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            tick = len(requested) // 7 + 1
            requested.append(request.url.path)
            self.assertEqual(request.url.params["one-shot"], "true")
            self.assertEqual(request.url.params["stream"], "false")
            return httpx.Response(
                200,
                json={
                    "name": "private",
                    "id": request.url.path.split("/")[2],
                    "cpu_stats": {
                        "cpu_usage": {"total_usage": tick * 100},
                        "throttling_data": {
                            "throttled_time": tick * 3,
                            "throttled_periods": tick,
                            "periods": tick * 2,
                        },
                    },
                    "memory_stats": {"usage": 200 // tick, "limit": 400},
                    "pids_stats": {"current": tick},
                },
            )

        async with httpx.AsyncClient(
            base_url="http://docker", transport=httpx.MockTransport(handler)
        ) as client:
            async with collect(
                client, Environment(), Workers(), "concurrent"
            ) as result:
                pass
        self.assertEqual(len(requested), 14)
        encoded = json.dumps(result)
        self.assertNotIn("private", encoded)
        self.assertNotIn("a" * 64, encoded)
        self.assertIn('"cpu_ns": 100', encoded)
        self.assertIn('"throttled_ns": 3', encoded)
        self.assertIn('"peak_memory_bytes": 200', encoded)
        self.assertIn('"peak_tasks": 2', encoded)
        self.assertIn('"throttled_periods": 1', encoded)

    async def test_gaps_and_restarts_never_imply_zero_cost(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if "a" * 64 in request.url.path:
                return httpx.Response(403, text="private")
            return httpx.Response(
                200,
                json={
                    "cpu_stats": {"cpu_usage": {"total_usage": 100 - calls}},
                    "memory_stats": {"usage": 100},
                },
            )

        async with httpx.AsyncClient(
            base_url="http://docker", transport=httpx.MockTransport(handler)
        ) as client:
            async with collect(
                client, Environment(), Workers(), "restart"
            ) as result:
                pass
        encoded = json.dumps(result)
        self.assertNotIn("private", encoded)
        self.assertEqual(encoded.count('"cpu_ns": null'), 7)
        self.assertIn('"missed": 2', encoded)
        self.assertIn('"resets": 1', encoded)

    async def test_no_arbitrary_phase_or_container(self) -> None:
        class Unsafe:
            def container_ids(self) -> tuple[str, ...]:
                return ("a" * 64, "../secrets")

        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("Unexpected Docker access")

        async with httpx.AsyncClient(
            base_url="http://docker", transport=httpx.MockTransport(handler)
        ) as client:
            with self.assertRaises(ValueError):
                async with collect(client, Environment(), Workers(), "foreign"):
                    pass
            with self.assertRaises(ValueError):
                async with collect(
                    client, Environment(), Unsafe(), "solo_left"
                ):
                    pass


if __name__ == "__main__":
    unittest.main()
