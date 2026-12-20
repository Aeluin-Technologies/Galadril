"""Exercise the isolated resource process ABI and host-owned termination evidence."""

import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest
from galadril_ontology import GolUnavailable
from galadril_ontology.effect_deadline import (
    EFFECT_DEADLINE_HEADER,
    EFFECT_REQUEST_HEADER,
)
from galadril_scribe.plugin_retrieval import ResourceCapability
from galadril_scribe.resource_process import IsolatedResourceResolver
from pydantic import JsonValue, TypeAdapter
from unprivileged_supervisor import drop_supervisor_privileges

_CAPABILITY = ResourceCapability(
    capability_id="signalprobe.retrieval.rank",
    capability_version="7.2.1",
    artifact_sha256="a" * 64,
)
_LOOKUP = b'{"query":"two","aliases":["one","two"]}'
_REQUEST_ID = "a" * 32
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
_PUBLICATION_SHA256 = "f" * 64
_PROCESS_SCRIPT = """
import json
import os
import sys
import time
from pathlib import Path

layout = Path(sys.argv[2])
assert sys.argv[1:2] == ["--layout"]
assert sys.argv[3:7] == ["--artifact-sha256", "a" * 64, "--parent-pid", str(os.getppid())]
assert sys.argv[7:12] == ["--", "--profile", "resource-resolver", "--entrypoint", "resolve"]
assert sys.argv[12:] == ["--capability-id", "signalprobe.retrieval.rank", "--capability-version", "7.2.1", "--publication-sha256", "f" * 64, "--artifact-sha256", "a" * 64]
assert "SYNTHETIC_GOL_KEY" not in os.environ
mode = (layout / "mode").read_text()
(layout / "pid").write_text(str(os.getpid()))
for line in sys.stdin.buffer:
    request = json.loads(line)
    operation = request["operation"]
    outcome = {"type": "ack"}
    if operation["type"] == "execute":
        data = operation["input"]["data"]
        if mode == "large":
            assert data == {"query": chr(0) * 2048, "aliases": [f"{index:02d}" + "a" * 126 for index in range(64)]}
        else:
            assert data == {"query": "two", "aliases": ["one", "two"]}
        assert operation["input"]["parameters"] == {}
        (layout / "entered").touch()
        if mode == "hold":
            time.sleep(120)
        if mode == "oversized":
            sys.stdout.write("X" * (128 * 1024))
            sys.stdout.flush()
            time.sleep(120)
        outcome = {"type": "result", "output": {"type": "completed", "output": {"proposal": {"aliases": ["two"]}}}}
    print(json.dumps({"version": 1, "id": request["id"], "outcome": outcome}), flush=True)
if mode == "late":
    time.sleep(120)
if mode == "bad-exit":
    raise SystemExit(4)
"""


def _headers(duration_ms: int = 2000) -> dict[str, str]:
    return {
        EFFECT_REQUEST_HEADER: _REQUEST_ID,
        "x-galadril-execution-tenant": "tenant",
        EFFECT_DEADLINE_HEADER: str(time.time_ns() // 1_000_000 + duration_ms),
    }


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _ProcessFixture(IsolatedResourceResolver):
    """Keep the original real Linux launcher regression suite independent of RPC."""

    def __init__(
        self,
        *,
        launcher: Path,
        layout: Path,
        capability: ResourceCapability,
        publication_sha256: str,
        approved_artifact_sha256: str,
        slots: asyncio.Semaphore,
    ) -> None:
        super().__init__(
            permit=Path("/run/credentials/permit.json"),
            tenant="tenant",
            capability=capability,
            publication_sha256=publication_sha256,
            approved_artifact_sha256=approved_artifact_sha256,
            slots=slots,
        )
        self._fixture_launcher = launcher
        self._layout = layout

    async def _spawn(self) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            self._fixture_launcher,
            "--layout",
            self._layout,
            "--artifact-sha256",
            self._identity.artifact_sha256,
            "--parent-pid",
            str(os.getpid()),
            "--",
            "--profile",
            "resource-resolver",
            "--entrypoint",
            "resolve",
            "--capability-id",
            self._identity.capability_id,
            "--capability-version",
            self._identity.capability_version,
            "--publication-sha256",
            self._publication_sha256,
            "--artifact-sha256",
            self._identity.artifact_sha256,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env={},
            limit=16 * 1024,
        )


@pytest.mark.anyio
async def test_remote_resolver_rejects_foreign_tenant_before_rpc(
    tmp_path: Path,
) -> None:
    """An otherwise valid GOL request cannot select a different deployment."""
    with pytest.raises(ValueError, match="Invalid isolated resource workload"):
        IsolatedResourceResolver(
            permit=tmp_path / "permit.json",
            tenant="tenant",
            capability=_CAPABILITY,
            publication_sha256=_PUBLICATION_SHA256,
            approved_artifact_sha256=_CAPABILITY.artifact_sha256,
            slots=asyncio.BoundedSemaphore(1),
        )
    resolver = IsolatedResourceResolver(
        permit=Path("/run/credentials/permit.json"),
        tenant="foreign",
        capability=_CAPABILITY,
        publication_sha256=_PUBLICATION_SHA256,
        approved_artifact_sha256=_CAPABILITY.artifact_sha256,
        slots=asyncio.BoundedSemaphore(1),
    )
    with pytest.raises(GolUnavailable, match="invocation unavailable"):
        await resolver.resolve(_LOOKUP, _headers())


def _resolver(
    directory: Path, mode: str, *, approved_digest: str | None = None
) -> IsolatedResourceResolver:
    launcher = directory / "isolated-plugin"
    launcher.write_text(f"#!{sys.executable}\n{_PROCESS_SCRIPT}")
    launcher.chmod(0o700)
    (directory / "mode").write_text(mode)
    return _ProcessFixture(
        launcher=launcher,
        layout=directory,
        capability=_CAPABILITY,
        publication_sha256=_PUBLICATION_SHA256,
        approved_artifact_sha256=approved_digest or _CAPABILITY.artifact_sha256,
        slots=asyncio.Semaphore(1),
    )


def _assert_reaped(directory: Path) -> None:
    pid = int((directory / "pid").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


@pytest.mark.anyio
async def test_resource_process_uses_shared_execution_abi_and_reaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SYNTHETIC_GOL_KEY", "must-never-reach-child")
    resolver = _resolver(tmp_path, "valid")

    reply = await resolver.resolve(_LOOKUP, _headers())

    assert _JSON_OBJECT.validate_json(reply.payload) == {"aliases": ["two"]}
    assert reply.completed_request_ids == (_REQUEST_ID,)
    _assert_reaped(tmp_path)


@pytest.mark.anyio
async def test_resource_process_accepts_the_maximum_lookup_projection(
    tmp_path: Path,
) -> None:
    resolver = _resolver(tmp_path, "large")
    lookup = _JSON_OBJECT.dump_json(
        {
            "query": chr(0) * 2048,
            "aliases": [f"{index:02d}" + "a" * 126 for index in range(64)],
        }
    )

    reply = await resolver.resolve(lookup, _headers())

    assert reply.completed_request_ids == (_REQUEST_ID,)
    _assert_reaped(tmp_path)


@pytest.mark.anyio
async def test_resource_process_never_launches_an_unapproved_projection(
    tmp_path: Path,
) -> None:
    resolver = _resolver(tmp_path, "valid")
    invalid = (
        b'{"query":"two","aliases":["one","two"],"source_object_id":"secret"}'
    )
    with pytest.raises(GolUnavailable):
        await resolver.resolve(invalid, _headers())
    assert not (tmp_path / "pid").exists()


@pytest.mark.anyio
@pytest.mark.parametrize("mode", ["oversized", "late", "bad-exit"])
async def test_resource_process_withholds_terminal_evidence_on_failure(
    tmp_path: Path, mode: str
) -> None:
    resolver = _resolver(tmp_path, mode)
    with pytest.raises((GolUnavailable, TimeoutError)):
        await resolver.resolve(_LOOKUP, _headers(400))
    _assert_reaped(tmp_path)


@pytest.mark.anyio
async def test_cancellation_reaps_the_exact_process_before_return(
    tmp_path: Path,
) -> None:
    resolver = _resolver(tmp_path, "hold")
    request = asyncio.create_task(resolver.resolve(_LOOKUP, _headers(5000)))
    try:
        async with asyncio.timeout(2):
            while not (tmp_path / "entered").exists():
                await asyncio.sleep(0.005)
        request.cancel()
        await asyncio.sleep(0)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        _assert_reaped(tmp_path)
    finally:
        if not request.done():
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)


def test_runtime_rejects_artifact_substitution_before_launch(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError):
        _resolver(tmp_path, "valid", approved_digest="b" * 64)
    assert not (tmp_path / "pid").exists()


@pytest.fixture
def native_layout(tmp_path: Path) -> tuple[Path, Path, str, Path]:
    root = os.getenv("TEST_SRCDIR")
    workspace = os.getenv("TEST_WORKSPACE")
    if root is None or workspace is None:
        pytest.skip("The native launcher and fixture are Bazel runfiles")
    runfiles = Path(root) / workspace
    launcher = runfiles / "platform/vision/plugin_launcher/isolated_plugin"
    probe = runfiles / "machine-learning/scribe/tests/resource_resolver_probe"
    blobs = tmp_path / "blobs/sha256"
    blobs.mkdir(parents=True)

    def write_blob(data: bytes, kind: str) -> dict[str, str | int]:
        digest = hashlib.sha256(data).hexdigest()
        (blobs / digest).write_bytes(data)
        return {
            "mediaType": kind,
            "digest": f"sha256:{digest}",
            "size": len(data),
        }

    elf = probe.read_bytes()
    layer = write_blob(elf, "application/vnd.galadril.plugin.elf.v1")
    config = write_blob(b"{}", "application/vnd.oci.empty.v1+json")
    manifest = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "artifactType": "application/vnd.galadril.plugin.executable.v1",
            "config": config,
            "layers": [layer],
        }
    ).encode()
    digest = hashlib.sha256(manifest).hexdigest()
    (blobs / digest).write_bytes(manifest)
    return launcher, tmp_path, digest, blobs / hashlib.sha256(elf).hexdigest()


def _native_resolver(
    launcher: Path,
    layout: Path,
    digest: str,
    slots: asyncio.Semaphore | None = None,
) -> IsolatedResourceResolver:
    return _ProcessFixture(
        launcher=launcher,
        layout=layout,
        capability=ResourceCapability(
            capability_id=_CAPABILITY.capability_id,
            capability_version=_CAPABILITY.capability_version,
            artifact_sha256=digest,
        ),
        publication_sha256=_PUBLICATION_SHA256,
        approved_artifact_sha256=digest,
        slots=slots if slots is not None else asyncio.BoundedSemaphore(1),
    )


@pytest.mark.anyio
async def test_real_launcher_accepts_verified_artifact_and_rejects_substitution(
    native_layout: tuple[Path, Path, str, Path],
) -> None:
    launcher, layout, digest, blob = native_layout
    resolver = _native_resolver(launcher, layout, digest)
    reply = await resolver.resolve(_LOOKUP, _headers())
    assert _JSON_OBJECT.validate_json(reply.payload) == {"aliases": ["two"]}
    assert reply.completed_request_ids == (_REQUEST_ID,)

    with pytest.raises(GolUnavailable):
        await resolver.resolve(
            b'{"query":"invalid","aliases":["one","two"]}', _headers()
        )

    original = blob.read_bytes()
    blob.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    with pytest.raises(GolUnavailable):
        await resolver.resolve(_LOOKUP, _headers())


@pytest.mark.anyio
async def test_cancelled_waiter_never_returns_the_active_native_permit(
    native_layout: tuple[Path, Path, str, Path],
) -> None:
    launcher, layout, digest, _ = native_layout
    slots = asyncio.BoundedSemaphore(1)
    resolver = _native_resolver(launcher, layout, digest, slots)
    task = asyncio.create_task(
        resolver.resolve(
            b'{"query":"hold","aliases":["one","two"]}', _headers(5000)
        )
    )
    try:
        async with asyncio.timeout(2):
            while not slots.locked():
                await asyncio.sleep(0.005)
        # The public resolver translates the timeout (an OSError) into a bounded GOL failure.
        with pytest.raises(
            GolUnavailable, match="Resource workload execution unavailable"
        ):
            await resolver.resolve(_LOOKUP, _headers(150))
        assert slots.locked()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not slots.locked()
        reply = await resolver.resolve(_LOOKUP, _headers())
        assert reply.completed_request_ids == (_REQUEST_ID,)
        assert not slots.locked()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.anyio
async def test_real_launcher_reaps_on_cancellation(
    native_layout: tuple[Path, Path, str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher, layout, digest, _ = native_layout
    resolver = _native_resolver(launcher, layout, digest)
    children: asyncio.Queue[asyncio.subprocess.Process] = asyncio.Queue(1)
    execute_started = asyncio.Event()
    spawn = asyncio.create_subprocess_exec

    async def record_process(
        program: Path,
        /,
        *args: str | Path,
        stdin: int,
        stdout: int,
        stderr: int,
        env: dict[str, str],
        limit: int,
    ) -> asyncio.subprocess.Process:
        process = await spawn(
            program,
            *args,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            env=env,
            limit=limit,
        )
        pipe = process.stdout
        assert pipe is not None
        readline = pipe.readline
        exchanges = 0

        async def watch_execute() -> bytes:
            nonlocal exchanges
            exchanges += 1
            if exchanges != 3:
                return await readline()

            prefix = await pipe.readexactly(1)
            assert prefix == b"{"
            execute_started.set()
            return prefix + await readline()

        monkeypatch.setattr(pipe, "readline", watch_execute)
        children.put_nowait(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", record_process)
    request = asyncio.create_task(
        resolver.resolve(
            b'{"query":"hold","aliases":["one","two"]}', _headers(5000)
        )
    )
    try:
        async with asyncio.timeout(2):
            child = await children.get()
            await execute_started.wait()
        request.cancel()
        await asyncio.sleep(0)
        request.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request
        assert child.returncode is not None
        with pytest.raises(ProcessLookupError):
            os.kill(child.pid, 0)
    finally:
        if not request.done():
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)


if __name__ == "__main__":
    drop_supervisor_privileges()
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        raise SystemExit(
            pytest.main(
                [
                    __file__,
                    "--import-mode=importlib",
                    "-p",
                    "no:cacheprovider",
                    f"--basetemp={directory}/pytest",
                ]
            )
        )
