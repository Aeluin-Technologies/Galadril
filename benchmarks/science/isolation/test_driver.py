"""Private socket contract checks with supervised test doubles."""

import asyncio
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import override

from science.isolation import Probe, audit, qualify
from science.isolation.driver import LocalDriver, serve
from science.isolation.test_isolation import Peer


class SlowCleanup(Peer):
    @override
    async def close(self) -> None:
        await asyncio.sleep(0.03)
        await super().close()


class DriverTest(unittest.IsolatedAsyncioTestCase):
    async def test_paired_sessions_reuse_no_probes(self) -> None:
        with TemporaryDirectory() as directory, chdir(directory):
            sockets = (Path("left.sock"), Path("right.sock"))
            peers = (Peer("a"), Peer("b"))
            async with asyncio.TaskGroup() as group:
                tasks = [
                    group.create_task(serve(peer, path))
                    for peer, path in zip(peers, sockets, strict=True)
                ]
                async with asyncio.timeout(5):
                    while not all(path.is_socket() for path in sockets):
                        await asyncio.sleep(0.001)
                    trials = await qualify(
                        LocalDriver(sockets[0], "a"),
                        LocalDriver(sockets[1], "b"),
                        batches=2,
                        stagger_seconds=0.001,
                    )
                for task in tasks:
                    task.cancel()
                self.assertEqual(len(trials), 9)
                self.assertEqual([peer.closed for peer in peers], [9, 9])

    async def test_roundtrip(self) -> None:
        with TemporaryDirectory() as directory, chdir(directory):
            path = Path("left.sock")
            peer = SlowCleanup("tenant")
            task = asyncio.create_task(serve(peer, path))
            try:
                async with asyncio.timeout(5):
                    while not path.is_socket():
                        if task.done():
                            task.result()
                        await asyncio.sleep(0.001)
                    left = LocalDriver(path, "tenant")
                    wrong = LocalDriver(path, "another")
                    probe = Probe(
                        run="a" * 32,
                        local_id="science_shared",
                        sentinel="b" * 64,
                    )
                    with self.assertRaises(ValueError):
                        await wrong.prepare(probe)
                    self.assertFalse(peer.probes)
                    await left.prepare(probe)
                    self.assertEqual((await left.submit(0)).rows, 10)
                    self.assertEqual(await left.interrupt(), 1)
                    self.assertEqual(await left.resume(), 1)
                    audit(probe, "tenant", "other", await left.inspect("other"))
                    peer.wait = 0.05
                    with self.assertRaises(TimeoutError):
                        async with asyncio.timeout(0.005):
                            await left.submit(1)
                    await left.close()
                    self.assertEqual(peer.closed, 1)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

    async def test_refuse_public_socket_directory(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory)
            path.chmod(0o755)
            with self.assertRaises(ValueError):
                await serve(Peer("tenant"), path / "left.sock")


if __name__ == "__main__":
    unittest.main()
