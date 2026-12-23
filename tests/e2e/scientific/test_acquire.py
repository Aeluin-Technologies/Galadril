"""Exercise private projection and lifecycle without a Docker daemon."""

import io
import tarfile
import unittest
from collections.abc import Sequence

from science.contracts import Observation
from science.transport import Chunk

from scientific.acquire import Workers, deployment
from scientific.peer import reply


class FixtureTest(unittest.IsolatedAsyncioTestCase):
    async def test_separate_projections(self) -> None:
        commands: list[Sequence[str]] = []
        streams: list[bytes] = []

        async def record(
            command: Sequence[str], *, input_bytes: bytes | None = None
        ) -> str:
            commands.append(command)
            if input_bytes:
                streams.append(input_bytes)
            return f"{len(commands):064x}"

        workers = Workers(record)
        with self.assertRaises(ValueError):
            await workers.seed("not-a-test-volume")
        self.assertFalse(commands)
        await workers.seed("galadril-e2e-" + "a" * 32 + "-config")
        await workers.launch("b" * 64)
        ids = {
            identifier
            for tenant in ("debug_tenant", "isolated_e2e_tenant")
            for identifier in (
                workers.container_id(tenant),
                workers.peer_id(tenant),
            )
        }
        self.assertEqual(len(ids), 4)
        row = Observation(index=0, timestamp="0", values=(("x0", "2"),))
        chunk = Chunk((row,), envelope=True)
        for tenant in ("debug_tenant", "isolated_e2e_tenant"):
            with self.assertRaises(ValueError):
                await workers.expose(tenant, Chunk((row,)))
            await workers.expose(tenant, chunk)
        await workers.stop("debug_tenant")
        await workers.start("debug_tenant")
        await workers.close()
        with self.assertRaises(KeyError):
            workers.container_id("debug_tenant")
        archive, left, right = streams
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            files: dict[str, bytes] = {}
            for member in tar:
                if member.isfile():
                    stream = tar.extractfile(member)
                    self.assertIsNotNone(stream)
                    if stream is not None:
                        files[member.name] = stream.read()
                    self.assertEqual(
                        member.mode,
                        0o400 if member.name != "relay/peer.py" else 0o444,
                    )
        self.assertNotEqual(files["left/worker-key"], files["right/worker-key"])
        for side, tenant, snapshot, other in (
            ("left", "debug_tenant", left, right),
            ("right", "isolated_e2e_tenant", right, left),
        ):
            pin = deployment(tenant, "owner", "a" * 40)
            self.assertEqual(pin.spec()["intervalSeconds"], 86400)
            self.assertEqual(pin.grant()["min_interval_seconds"], 30)
            self.assertEqual(
                files[f"gateway/keys/{pin.worker}"], files[side + "/worker-key"]
            )
            token, _, body = snapshot.partition(b"\n")
            self.assertEqual(body, chunk.payload)
            self.assertIn(token, files[side + "/profile.json"])
            self.assertNotIn(token, other)
            self.assertNotIn(token, str(commands).encode())
            self.assertNotIn(token, files["gateway/policy.json"])
            request = (
                b"GET /snapshot.csv HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer "
                + token
                + b"\r\n\r\n"
            )
            self.assertEqual(reply(request, snapshot), body)
            self.assertIsNone(reply(request, other))
            self.assertIsNone(
                reply(request.replace(b"Host:", b"Authorization:"), snapshot)
            )
            self.assertIsNone(reply(request.replace(b"GET", b"POST"), snapshot))
        self.assertEqual(sum("--acquire" in command for command in commands), 2)


if __name__ == "__main__":
    unittest.main()
