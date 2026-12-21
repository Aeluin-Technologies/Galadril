"""Offline negative controls for the live qualification boundary."""

import secrets
import unittest
from collections.abc import Mapping
from dataclasses import dataclass, replace

from science.contracts import Observation
from science.isolation import Check, Probe, Receipt
from science.transport import Chunk, Endpoint

from scientific.evidence import Batch, Proof, Stage, settle
from scientific.gateway import Controller, Deployment, policy
from scientific.live import LiveTenant, Volume, worker_profile


def deployment(tenant: str, worker: str) -> Deployment:
    return Deployment(
        tenant=tenant,
        worker=worker,
        user="owner",
        connection="feed",
        selection="batch",
        connector="http",
        group="science",
        pipeline="observations",
        revision="a" * 40,
        source="samples",
        ontology="science.river",
        symbol="Subject",
        catalog="v1",
    )


class EvidenceTest(unittest.TestCase):
    def test_only_the_disclosed_batch_sizes_are_available(self) -> None:
        for name, count in (("pilot", 2), ("standard", 16)):
            volume = Volume(name)
            self.assertEqual(volume.rows, count)
            self.assertEqual(volume.pair(asymmetric=False), (count, count))
            self.assertEqual(volume.pair(asymmetric=True), (count * 2, count))
        for name in ("", "1", "tiny", "16"):
            with self.assertRaises(ValueError):
                Volume(name)

    def test_worker_profile_is_private(self) -> None:
        pin = deployment("left", "one")
        credential = secrets.token_urlsafe(32)
        feed = Endpoint(12000, credential)
        profile = worker_profile(pin, feed, "https://jobs.example.org:8443")
        self.assertNotIn(credential, repr(profile))
        self.assertNotIn(credential, str(pin.spec()))
        self.assertIn(credential, profile.get_secret_value())
        for origin in (
            "http://jobs.example.org:80",
            "https://u@jobs.example.org:443",
            "https://jobs.example.org:443/api",
        ):
            with self.assertRaises(ValueError):
                worker_profile(pin, feed, origin)

    def test_partial_or_mixed_runs(self) -> None:
        batch = Batch(
            tenant="left",
            run="b" * 32,
            pipeline="observations",
            revision="a" * 40,
            source="science",
            generation=3,
            selection="batch",
            payload_sha256="b" * 64,
            rows=24,
            index=0,
        )
        proofs = tuple(
            Proof(
                batch=batch,
                stage=stage,
                parent_sha256=f"{i:064x}" if i else batch.payload_sha256,
                artifact_sha256=f"{i + 1:064x}",
                evidence_sha256=f"{i + 100:064x}",
            )
            for i, stage in enumerate(Stage)
        )
        self.assertEqual(settle(batch, proofs), proofs[-1].artifact_sha256)
        for index, proof in enumerate(proofs):
            for bad in (
                (),
                (proof, proof),
                (replace(proof, parent_sha256="c" * 64),),
                (replace(proof, batch=replace(batch, tenant="right")),),
                (replace(proof, batch=replace(batch, run="other")),),
                (replace(proof, batch=replace(batch, generation=4)),),
                (replace(proof, batch=replace(batch, revision="b" * 40)),),
            ):
                with self.assertRaises(ValueError):
                    settle(batch, proofs[:index] + bad + proofs[index + 1 :])
        with self.assertRaises(ValueError):
            settle(batch, proofs[::-1])

    def test_separate_workers_colliding_local_ids(self) -> None:
        left = deployment("left", "one")
        right = deployment("right", "two")
        self.assertEqual(len(policy(left, right)["connections"]), 2)
        with self.assertRaises(ValueError):
            policy(left, deployment("right", "one"))
        with self.assertRaises(ValueError):
            policy(left, deployment("left", "two"))


@dataclass(frozen=True)
class Session:
    sub: str
    tenant_id: str


async def login(user: str, tenant: str) -> str:
    return f"{tenant}/{user}"


class FixtureGateway:
    """Independent expected state machine for the disposable source."""

    def __init__(self) -> None:
        self.actions: list[str] = []
        self.version = 0
        self.head = 0
        self.items: list[dict[str, object]] = []
        self.spec: object = None
        self.broken = False
        self.revision = "a" * 40
        self.lifecycle = "deployed"
        self.blocks: tuple[str, ...] = ("infer", "resolve", "sink", "discover")

    async def execute(
        self,
        token: str,
        query: str,
        variables: Mapping[str, object] | None = None,
    ) -> dict[str, object]:
        if token != "left/owner" or "tenantId" in query:
            raise PermissionError
        if "pipelineDefinition(" in query:
            return {
                "pipelineDefinition": {
                    "pipelineId": "observations",
                    "publishedRevisionId": self.revision,
                    "lifecycle": self.lifecycle,
                },
                "ontologyBindings": [
                    {
                        "pipelineId": "observations",
                        "ontologyId": "science.river",
                        "blockId": block,
                    }
                    for block in self.blocks
                ],
            }
        if variables is None:
            return {
                "acquisitionSources": {
                    "revision": str(self.head),
                    "items": self.items,
                }
            }
        if variables["expectedRevision"] != str(self.head):
            raise ValueError("Stale revision")
        action = str(variables["action"])
        self.actions.append(action)
        self.version += int(action != "test")
        self.head += int(action != "test")
        if action == "create":
            self.spec = variables["spec"]
        elif variables["spec"] is not None:
            raise ValueError("Unexpected spec")
        state = {
            "create": "draft",
            "validate": "validated",
            "test": "validated",
            "activate": "active",
            "suspend": "suspended",
            "revoke": "revoked",
            "delete": "deleted",
        }[action]
        item: dict[str, object] = {
            "id": variables["id"],
            "version": str(self.version),
            "state": state,
            "spec": None if self.broken else self.spec,
            "status": "ready",
        }
        self.items = [] if action == "delete" else [item]
        return {
            "changeAcquisitionSource": {
                "revision": str(self.head),
                "items": self.items,
            }
        }


class OperatorStub:
    def __init__(self) -> None:
        self.released = False

    async def reset(self, probe: Probe) -> None:
        self.released = False

    async def expose(self, snapshot: Chunk) -> None:
        if not snapshot.envelope:
            raise ValueError

    async def observe(self, batch: Batch) -> tuple[tuple[Proof, ...], Receipt]:
        return (), Receipt(
            payload_sha256=batch.payload_sha256,
            rows=batch.rows,
            cpu_ns=1,
            peak_rss_bytes=4,
            queue_ns=1,
        )

    async def stop(self) -> int:
        raise AssertionError

    async def start(self) -> int:
        raise AssertionError

    async def check(self, other: str) -> tuple[Check, ...]:
        raise AssertionError

    async def release(self) -> None:
        self.released = True


class LifecycleTest(unittest.IsolatedAsyncioTestCase):
    async def test_active_health_is_checked_without_mutation(self) -> None:
        peer = FixtureGateway()
        controller = Controller(
            deployment("left", "one"),
            peer,
            login,
            lambda _: Session("owner", "left"),
        )
        await controller.prepare("a" * 32)
        await controller.activate()
        (active,) = peer.items
        for status in ("idle", "running", "ready"):
            active["status"] = status
            await controller.require_active()
        for status in ("error", "unavailable"):
            active["status"] = status
            with self.assertRaises(AssertionError):
                await controller.require_active()
        self.assertEqual(
            peer.actions, ["create", "validate", "test", "activate"]
        )
        await controller.suspend()
        with self.assertRaises(ValueError):
            await controller.require_active()
        await controller.close()

    async def test_peer_failure_before_activation_allows_verified_retirement(
        self,
    ) -> None:
        peer = FixtureGateway()
        controller = Controller(
            deployment("left", "one"),
            peer,
            login,
            lambda _: Session("owner", "left"),
        )
        await controller.prepare("a" * 32)
        peer.head += 1
        await controller.retire()
        self.assertEqual(peer.actions[-2:], ["revoke", "delete"])

    async def test_dashboard_commit_requires_verified_active_source(
        self,
    ) -> None:
        peer = FixtureGateway()
        pin = deployment("left", "one")
        controller = Controller(
            pin, peer, login, lambda _: Session("owner", "left")
        )
        await controller.prepare("a" * 32)
        await controller.activate()
        peer.head += 1
        (known,) = peer.items
        for changed in (
            [],
            [known, known],
            [dict(known, id="foreign")],
            [dict(known, version="999")],
            [dict(known, state="suspended")],
            [dict(known, spec=None)],
            [dict(known, spec=dict(pin.spec(), group="foreign"))],
        ):
            peer.items = changed
            with self.assertRaises(ValueError):
                await controller.refresh_active()
        peer.items = [known]
        peer.lifecycle = "approved"
        with self.assertRaises(PermissionError):
            await controller.refresh_active()
        peer.lifecycle = "deployed"
        peer.blocks = ("infer", "resolve", "sink", "sink")
        with self.assertRaises(PermissionError):
            await controller.refresh_active()
        peer.blocks = ("infer", "resolve", "sink", "discover")
        peer.revision = "f" * 40
        with self.assertRaises(PermissionError):
            await controller.refresh_active()
        with self.assertRaisesRegex(ValueError, "Stale revision"):
            await controller.close()
        peer.revision = pin.revision
        await controller.refresh_active()
        await controller.close()
        self.assertEqual(peer.actions[-2:], ["revoke", "delete"])

    async def test_ready_is_not_evidence(self) -> None:
        peer = FixtureGateway()
        operator = OperatorStub()
        control = Controller(
            deployment("left", "one"),
            peer,
            login,
            lambda _: Session("owner", "left"),
        )
        chunk = Chunk(
            (Observation(index=0, timestamp="0", values=(("x0", "2"),)),),
            envelope=True,
        )
        lane = LiveTenant(control, operator, lambda _: chunk)
        await lane.prepare(
            Probe(run="a" * 32, local_id="same", sentinel="b" * 64)
        )
        with self.assertRaises(ValueError):
            await lane.submit(0)
        await lane.close()
        self.assertTrue(operator.released)
        self.assertEqual(
            peer.actions,
            [
                "create",
                "validate",
                "test",
                "activate",
                "suspend",
                "revoke",
                "delete",
            ],
        )

    async def test_foreign_session_and_stale_pin(self) -> None:
        peer = FixtureGateway()
        pin = deployment("left", "one")
        other = Controller(
            pin, peer, login, lambda _: Session("owner", "right")
        )
        with self.assertRaises(PermissionError):
            await other.prepare("a" * 32)
        self.assertFalse(peer.actions)
        controller = Controller(
            pin, peer, login, lambda _: Session("owner", "left")
        )
        peer.revision = "f" * 40
        with self.assertRaises(PermissionError):
            await controller.prepare("a" * 32)
        self.assertFalse(peer.actions)
        peer.revision = pin.revision
        peer.broken = True
        with self.assertRaises(PermissionError):
            await controller.prepare("a" * 32)
        await controller.close()
        self.assertEqual(peer.actions, ["create", "revoke", "delete"])


if __name__ == "__main__":
    unittest.main()
