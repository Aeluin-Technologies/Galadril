"""Contract tests with in-memory probes and no live service claims."""

import asyncio
import unittest
from dataclasses import replace
from itertools import permutations
from typing import override

from science.isolation import (
    Check,
    Probe,
    Receipt,
    Scenario,
    Scope,
    audit,
    qualify,
)


class Peer:
    """A test double records all calls and allows a stale cursor."""

    def __init__(self, tenant: str) -> None:
        self.tenant = tenant
        self.probes: list[Probe] = []
        self.batches: list[list[int]] = []
        self.closed = 0
        self.restarts = 0
        self.error = 0
        self.wait = 0.003

    async def prepare(self, probe: Probe) -> None:
        self.probes.append(probe)
        self.batches.append([])

    async def submit(self, batch: int) -> Receipt:
        self.batches[-1].append(batch)
        await asyncio.sleep(self.wait)
        return Receipt(
            payload_sha256=f"{batch:064x}",
            rows=10,
            cpu_ns=7,
            peak_rss_bytes=100,
            queue_ns=2,
        )

    async def interrupt(self) -> int:
        return len(self.batches[-1])

    async def resume(self) -> int:
        self.restarts += 1
        return len(self.batches[-1]) + self.error

    async def inspect(self, other_tenant: str) -> tuple[Check, ...]:
        probe = self.probes[-1]
        return tuple(
            Check(
                scope=scope,
                tenant=self.tenant,
                run=probe.run,
                local_id=probe.local_id,
                sentinels=(probe.sentinel,),
                foreign_tenant=other_tenant,
                foreign_denied=True,
            )
            for scope in Scope
        )

    async def close(self) -> None:
        self.closed += 1


class Changed(Peer):
    """Simulate a different payload emerging from the shared cache."""

    @override
    async def submit(self, batch: int) -> Receipt:
        return await super().submit(batch + (1 if len(self.probes) > 2 else 0))


class IsolationTest(unittest.IsolatedAsyncioTestCase):
    async def test_complete_replay(self) -> None:
        left, right = Peer("tenant_one"), Peer("tenant_two")
        trials = await qualify(left, right, batches=2, stagger_seconds=0.001)
        self.assertEqual({trial.scenario for trial in trials}, set(Scenario))
        self.assertEqual(len(trials), 9)
        self.assertEqual(len({p.run for p in left.probes}), 9)
        for a, b in zip(left.probes, right.probes, strict=True):
            self.assertEqual(a.run, b.run)
            self.assertEqual(a.local_id, b.local_id)
            self.assertNotEqual(a.sentinel, b.sentinel)
        for peer in (left, right):
            self.assertEqual(peer.closed, 9)
            self.assertEqual(peer.restarts, 1)
            self.assertCountEqual(peer.batches, [[], [0]] + [[0, 1]] * 7)
        for trial in trials[2:]:
            self.assertGreater(trial.overlap_ns, 0)
            for effect in trial.effects:
                self.assertGreater(effect.throughput_ratio, 0)
                self.assertGreater(effect.p95_ratio, 0)
                self.assertEqual(effect.baseline.peak_rss_bytes, 100)
                self.assertEqual(
                    effect.current.cpu_ns, len(effect.payloads) * 7
                )

    async def test_stale_recovery_and_changed_replay_fail_closed(self) -> None:
        for peer in (Peer("a"), Changed("a")):
            peer.error = 1
            right = Peer("b")
            with self.assertRaises((ExceptionGroup, ValueError)):
                await qualify(peer, right, batches=2, stagger_seconds=0.001)
            self.assertEqual(peer.closed, len(peer.probes))
            self.assertEqual(peer.closed, right.closed)

    async def test_cancellation_and_missing_overlap(self) -> None:
        for timeout, delay in ((0.01, 1.0), (1.0, 0.0)):
            left, right = Peer("aa"), Peer("bb")
            left.wait = delay
            with self.assertRaises((TimeoutError, ValueError)):
                await qualify(
                    left,
                    right,
                    batches=2,
                    timeout_seconds=timeout,
                    stagger_seconds=min(0.05, timeout / 2),
                )
            self.assertEqual(left.closed, right.closed)
            self.assertGreater(left.closed, 0)

    async def test_validate_before_preparation(self) -> None:
        peer = Peer("a")
        with self.assertRaises(ValueError):
            await qualify(peer, Peer("a"))
        self.assertFalse(peer.probes)

    async def test_every_surface_needs_local_and_foreign_evidence(self) -> None:
        peer = Peer("a")
        probe = Probe(run="run", local_id="shared", sentinel="private")
        await peer.prepare(probe)
        checks = await peer.inspect("b")
        for ordering in permutations(checks[:3]):
            audit(probe, "a", "b", ordering + checks[3:])
        for n, check in enumerate(checks):
            rest = checks[:n] + checks[n + 1 :]
            for delta in (
                (),
                (check, check),
                (replace(check, tenant="b"),),
                (replace(check, run="stale"),),
                (replace(check, local_id="different"),),
                (replace(check, sentinels=()),),
                (replace(check, sentinels=("private", "foreign")),),
                (replace(check, foreign_tenant="other"),),
                (replace(check, foreign_denied=False),),
            ):
                with self.assertRaises(ValueError):
                    audit(probe, "a", "b", rest + delta)


if __name__ == "__main__":
    unittest.main()
