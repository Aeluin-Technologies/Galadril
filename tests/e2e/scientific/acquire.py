"""Private acquisition workers for the disposable scientific Compose stack."""

import asyncio
import io
import json
import re
import secrets
import tarfile
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from science.transport import Chunk, Endpoint

from scientific.gateway import Deployment, Policy

_PYTHON = (
    "python:3.13-slim-bookworm@sha256:"
    "281d39ff02e3b389401586134ff9e6572954687822a58055ec07a60ded4e0b7f"
)
_TENANTS = {
    "debug_tenant": ("left", "science.machine"),
    "isolated_e2e_tenant": ("right", "science.river"),
}
_HARDENED = (
    "--read-only",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--user",
    "65532:65532",
)
_PEER = ("python", "-IB", "/relay/peer.py")


class Runner(Protocol):
    """Use the E2E command runner with private bytes on stdin only."""

    async def __call__(
        self, command: Sequence[str], *, input_bytes: bytes | None = None
    ) -> str:
        """Return command output, raising on failed execution."""
        ...


def _grant(tenant: str) -> dict[str, object]:
    side, _ = _TENANTS[tenant]
    return dict(
        tenant=tenant,
        id="feed",
        connector="http",
        worker=f"science_{side}",
        classification="restricted",
        group="science",
        selections=["batch"],
        purpose="benchmark",
        retention_days=1,
        min_interval_seconds=30,
        max_bytes=1048576,
    )


def deployment(tenant: str, user: str, revision: str) -> Deployment:
    """Bind the operator grant to an authenticated publisher's actual revision."""
    side, ontology = _TENANTS[tenant]
    pin = Deployment(
        tenant=tenant,
        user=user,
        worker=f"science_{side}",
        ontology=ontology,
        revision=revision,
        catalog="camel-4.18.5-kamelets-4.18.3-v1",
        connector="http",
        interval=86400,
        connection="feed",
        selection="batch",
        group="science",
        pipeline="observations",
        source="samples",
        symbol="Subject",
    )
    if pin.grant() != _grant(tenant):
        raise ValueError("Unexpected deployment scope")
    return pin


def _bundle(tokens: dict[str, str]) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:

        def add(name: str, data: bytes, uid: int, mode: int = 0o400) -> None:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            member.uid = member.gid = uid
            member.mode = mode
            archive.addfile(member, io.BytesIO(data))

        policy = Policy(
            version=1, connections=[_grant(t) for t in _TENANTS], plugins=[]
        )
        add("gateway/policy.json", json.dumps(policy).encode(), 1000)
        ipc = tarfile.TarInfo("relay/ipc")
        ipc.type = tarfile.DIRTYPE
        ipc.uid = ipc.gid = 65532
        ipc.mode = 0o700
        archive.addfile(ipc)
        add(
            "relay/peer.py",
            Path(__file__).with_name("peer.py").read_bytes(),
            0,
            0o444,
        )
        for tenant, (side, _) in _TENANTS.items():
            worker = f"science_{side}"
            key = secrets.token_bytes(32)
            add(f"gateway/keys/{worker}", key, 1000)
            add(f"{side}/worker-key", key, 65532)
            route = Endpoint(18091, tokens[tenant]).profile("feed", "batch")
            route["maxBytes"] = 1048576
            profile = dict(
                worker=worker, gateway="http://127.0.0.1:8081", profiles=[route]
            )
            add(f"{side}/profile.json", json.dumps(profile).encode(), 65532)
    return output.getvalue()


class Workers:
    """Own only the disposable deployment's private peers and Camel JVM roles."""

    def __init__(self, run: Runner) -> None:
        self._run = run
        self._tokens = {
            tenant: secrets.token_urlsafe(32) for tenant in _TENANTS
        }
        self._prefix = ""
        self._children: list[str] = []
        self._workers: dict[str, str] = {}
        self._peers: dict[str, str] = {}

    async def seed(self, config_volume: str) -> None:
        """Mount operator keys in independent volumes before Gateway starts."""
        if self._prefix or not re.fullmatch(
            r"galadril-e2e-[a-f0-9]{32}-config", config_volume
        ):
            raise ValueError("Expected a fresh E2E config volume")
        self._prefix = f"{config_volume}-acquisition"
        mounts: list[str] = []
        for role in ("gateway", "relay", "left", "right"):
            volume = (
                self._prefix if role == "gateway" else f"{self._prefix}-{role}"
            )
            await self._run(("docker", "volume", "create", volume))
            mounts.extend(("--volume", f"{volume}:/config/{role}"))
        await self._run(
            (
                "docker",
                "run",
                "--rm",
                "-i",
                "--network",
                "none",
                *mounts,
                _PYTHON,
                "tar",
                "--numeric-owner",
                "-xpf",
                "-",
                "-C",
                "/config",
            ),
            input_bytes=await asyncio.to_thread(_bundle, self._tokens),
        )

    async def _spawn(self, network: str, *args: str) -> str:
        output = (
            await self._run(
                (
                    "docker",
                    "run",
                    "--init",
                    "--detach",
                    "--pull=never",
                    "--network",
                    network,
                    *_HARDENED,
                    *args,
                )
            )
        ).strip()
        identifiers = [
            line
            for line in output.splitlines()
            if re.fullmatch("[0-9a-f]{64}", line)
        ]
        if len(identifiers) != 1:
            raise ValueError("Expected Docker container ID")
        (container,) = identifiers
        self._children.append(container)
        return container

    async def launch(self, api_proxy_id: str) -> None:
        """Keep loopback HTTP private while relaying signed traffic to Gateway."""
        if (
            not self._prefix
            or self._children
            or not re.fullmatch("[0-9a-f]{12,64}", api_proxy_id)
        ):
            raise ValueError("Invalid acquisition lifecycle")
        mount = f"{self._prefix}-relay:/relay"
        network = self._prefix.removesuffix("-config-acquisition") + "_default"
        await self._spawn(
            f"container:{api_proxy_id}",
            "--volume",
            mount,
            "--memory=128m",
            _PYTHON,
            *_PEER,
            "gateway",
        )
        for tenant, (side, _) in _TENANTS.items():
            peer = await self._spawn(
                network,
                "--volume",
                mount + ":ro",
                "--memory=128m",
                "--tmpfs",
                "/data:rw,nosuid,nodev,noexec,size=4m,mode=0700,uid=65532,gid=65532",
                _PYTHON,
                *_PEER,
                "feed",
            )
            self._peers[tenant] = peer
            self._workers[tenant] = await self._spawn(
                f"container:{peer}",
                "--memory=768m",
                "--cpus=1",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,noexec,size=64m",
                "--tmpfs",
                "/run/intake-runtime:rw,nosuid,nodev,exec,size=4m,mode=0700,uid=65532,gid=65532",
                "--volume",
                f"{self._prefix}-{side}:/run/acquisition:ro",
                "-e",
                "OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4317",
                "-e",
                "OTEL_EXPORTER_OTLP_PROTOCOL=grpc",
                "local/galadril-intake:e2e",
                "--acquire",
            )

    def container_id(self, tenant: str) -> str:
        """Return the tenant worker's cgroup identity for test measurements."""
        return self._workers[tenant]

    def container_ids(self) -> tuple[str, ...]:
        """Return acquisition JVMs in fixture order, omitting tenant names."""
        return tuple(self.container_id(tenant) for tenant in _TENANTS)

    def peer_id(self, tenant: str) -> str:
        """Identify the separate snapshot process owning the network namespace."""
        return self._peers[tenant]

    async def expose(self, tenant: str, snapshot: Chunk) -> None:
        """Atomically publish a frozen transport envelope before activation."""
        if not snapshot.envelope or len(snapshot.payload) > 1048576:
            raise ValueError("Invalid scientific snapshot")
        await self._run(
            ("docker", "exec", "-i", self._peers[tenant], *_PEER, "publish"),
            input_bytes=self._tokens[tenant].encode()
            + b"\n"
            + snapshot.payload,
        )

    async def stop(self, tenant: str) -> None:
        """Stop the selected acquisition process without touching Bronze."""
        await self._run(("docker", "stop", self._workers[tenant]))

    async def start(self, tenant: str) -> None:
        """Restart with the same keys and an independently generated replica ID."""
        await self._run(("docker", "start", self._workers[tenant]))

    async def close(self) -> None:
        """Release worker namespaces before the enclosing stack removes volumes."""
        while self._children:
            await self._run(("docker", "rm", "-fv", self._children[-1]))
            self._children.pop()
        self._workers.clear()
        self._peers.clear()
        self._tokens.clear()
