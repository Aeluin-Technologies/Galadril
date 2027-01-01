"""An original dispatch never authorizes fresh scientific computation."""

import asyncio
from collections.abc import Mapping
from typing import ClassVar
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import UUID

from study_checkpoint import Handoff
from study_permit import (
    AdmissionSeries,
    ReviewAccess,
    ReviewPurpose,
    checked_read,
)


class _Worker:
    """Track requests and the point at which the host settles the permit."""

    def __init__(self) -> None:
        self.calls: list[Mapping[str, object]] = []
        self.read = True
        self.settle = True
        self.tenant = "lab"

    async def call(
        self, phase: str, body: Mapping[str, object]
    ) -> Mapping[str, object]:
        self.calls.append(body)
        if phase == "runtime":
            if "commandId" in body:
                return {"admission": "review-grant"}
            return {
                "generationId": "pinned",
                "contextId": "lease",
                "tenantId": self.tenant,
            }
        if "completion" in body:
            return {"allowed": self.settle, "permit": None, "receipts": []}
        return {"allowed": self.read, "permit": "live", "receipts": [None]}


class PermitTest(IsolatedAsyncioTestCase):
    """The probe fails closed before observation or after a lost grant."""

    origin: ClassVar[Handoff] = Handoff(
        "lab",
        "analysis",
        "published",
        "study",
        "raw:lab/entry",
        "lab::Row",
        UUID(int=1),
        "sealed-delivery",
    )

    async def asyncSetUp(self) -> None:
        self.worker = _Worker()
        self.seen = 0

    async def _read(self) -> int:
        self.seen += 1
        return 30

    async def test_disjoint_review_commands_preserve_original_scope(
        self,
    ) -> None:
        commands: set[object] = set()
        for purpose in ReviewPurpose:
            await ReviewAccess.open(
                self.worker.call, self.origin, "source", purpose=purpose
            )
            start = self.worker.calls[-2]
            for key, value in self.origin.resource().items():
                self.assertEqual(start[key], value)
            self.assertEqual(start["lineage"], "source")
            commands.add(start["commandId"])
        self.assertEqual(len(commands), 6)
        self.assertNotIn(str(self.origin.command), commands)

    async def test_cross_phase_reuse_or_generation_change_is_inconclusive(
        self,
    ) -> None:
        series = AdmissionSeries()

        def access(
            admission: str, context: str, generation: str = "first"
        ) -> ReviewAccess:
            fields = {
                **self.origin.resource(),
                "generationId": generation,
                "admission": admission,
                "contextId": context,
            }
            return ReviewAccess(self.worker.call, tuple(fields.items()))

        series.accept(access("a", "1"))
        series.accept(access("b", "2"))
        for bad in (
            access("a", "3"),
            access("c", "1"),
            access("c", "3", "different"),
        ):
            with self.assertRaises(PermissionError):
                series.accept(bad)
        series.accept(access("c", "3"))

    async def test_complete_only_new_authorized_work(self) -> None:
        host = await ReviewAccess.open(self.worker.call, self.origin, "source")
        self.assertEqual(
            await checked_read(host, ({"operation": "read"},), self._read), 30
        )
        start, lease, read, done = self.worker.calls
        self.assertEqual(start["lineage"], "source")
        self.assertNotEqual(start["commandId"], str(self.origin.command))
        self.assertEqual(lease["metadataTarget"], self.origin.target)
        for key in (
            "tenantId",
            "pipelineRevisionId",
            "generationId",
            "admission",
            "contextId",
        ):
            self.assertEqual(read[key], done[key])
        self.assertEqual(done["completion"], "live")
        self.assertIs(done["succeeded"], True)
        self.assertEqual(self.seen, 1)

    async def test_failed_analysis_settles_without_success(self) -> None:
        host = await ReviewAccess.open(self.worker.call, self.origin, "source")

        async def reject() -> int:
            raise ValueError("unavailable")

        with self.assertRaisesRegex(ValueError, "unavailable"):
            await checked_read(host, ({"operation": "read"},), reject)
        self.assertIs(self.worker.calls[-1]["succeeded"], False)

    async def test_authority_cannot_be_substituted(self) -> None:
        self.worker.tenant = "other"
        with self.assertRaises(ValueError):
            await ReviewAccess.open(self.worker.call, self.origin, "source")
        with self.assertRaises(ValueError):
            await ReviewAccess.open(
                self.worker.call, self.origin, self.origin.proof
            )
        self.assertEqual(len(self.worker.calls), 2)

    async def test_never_process_a_denial_or_a_write(self) -> None:
        host = await ReviewAccess.open(self.worker.call, self.origin, "source")
        for invalid in (
            (),
            ({"operation": "write"},),
            ({"operation": "read", "target": "a" * 170000},),
        ):
            with self.assertRaises(ValueError):
                await checked_read(host, invalid, self._read)
        self.assertEqual(len(self.worker.calls), 2)
        self.worker.read = False
        with self.assertRaises(PermissionError):
            await checked_read(host, ({"operation": "read"},), self._read)
        self.assertEqual(self.seen, 0)
        self.assertEqual(len(self.worker.calls), 3)

    async def test_late_grant_is_returned_unused(self) -> None:
        host = await ReviewAccess.open(self.worker.call, self.origin, "source")
        with (
            patch("study_permit.monotonic", side_effect=[0, 21]),
            self.assertRaises(TimeoutError),
        ):
            await checked_read(host, ({"operation": "read"},), self._read)
        self.assertEqual(self.seen, 0)
        self.assertIs(self.worker.calls[-1]["succeeded"], False)

    async def test_overrun_never_delivers_a_result(self) -> None:
        host = await ReviewAccess.open(self.worker.call, self.origin, "source")
        with (
            patch("study_permit.monotonic", side_effect=[0, 2, 21]),
            self.assertRaises(TimeoutError),
        ):
            await checked_read(host, ({"operation": "read"},), self._read)
        self.assertEqual(self.seen, 1)
        self.assertIs(self.worker.calls[-1]["succeeded"], False)

    async def test_settlement_refusal_is_not_an_initial_refusal(self) -> None:
        async def late(
            phase: str, data: Mapping[str, object]
        ) -> Mapping[str, object]:
            if "completion" in data:
                raise RuntimeError("GOL worker effect returned 403")
            return await self.worker.call(phase, data)

        host = await ReviewAccess.open(late, self.origin, "source")
        with self.assertRaisesRegex(PermissionError, "settlement"):
            await checked_read(host, ({"operation": "read"},), self._read)
        self.assertEqual(self.seen, 1)

    async def test_grant_must_match_the_entire_batch(self) -> None:
        changes: tuple[dict[str, object], ...] = (
            {"receipts": []},
            {"receipts": [None]},
            {"receipts": [None, "unexpected-transfer"]},
            {"allowedReads": [True, False]},
            {"permit": "x" * 4097},
        )
        for response in changes:

            async def altered(
                phase: str,
                data: Mapping[str, object],
                change: Mapping[str, object] = response,
            ) -> Mapping[str, object]:
                answer = await self.worker.call(phase, data)
                if "effects" in data:
                    return {**answer, "receipts": [None, None], **change}
                return answer

            host = await ReviewAccess.open(altered, self.origin, "source")
            with (
                self.subTest(fields=tuple(response)),
                self.assertRaises(PermissionError),
            ):
                await checked_read(
                    host, ({"operation": "read"},) * 2, self._read
                )
            if "permit" not in response:
                self.assertIs(self.worker.calls[-1].get("succeeded"), False)
        self.assertEqual(self.seen, 0)

    async def test_cancellation_drains_failed_settlement(self) -> None:
        reading = asyncio.Event()
        closing = asyncio.Event()
        release = asyncio.Event()
        done = asyncio.Event()

        async def hold(
            phase: str, data: Mapping[str, object]
        ) -> Mapping[str, object]:
            if "completion" in data:
                closing.set()
                await release.wait()
                done.set()
            return await self.worker.call(phase, data)

        async def busy() -> None:
            reading.set()
            await release.wait()

        host = await ReviewAccess.open(hold, self.origin, "source")
        async with asyncio.timeout(3):
            task = asyncio.create_task(
                checked_read(host, ({"operation": "read"},), busy)
            )
            await reading.wait()
            task.cancel()
            await closing.wait()
            task.cancel()
            await asyncio.sleep(0)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(done.is_set())
        self.assertIs(self.worker.calls[-1]["succeeded"], False)

    async def test_lost_settlement_blocks_return(self) -> None:
        host = await ReviewAccess.open(self.worker.call, self.origin, "source")
        self.worker.settle = False
        with self.assertRaises(PermissionError):
            await checked_read(host, ({"operation": "read"},), self._read)
        self.assertEqual(self.seen, 1)


if __name__ == "__main__":
    import unittest

    unittest.main()
