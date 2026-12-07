"""Exercise the packaged Signalprobe ELF through the actual Linux launcher."""

from __future__ import annotations

import hashlib
import json
import os
import select
import subprocess
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from typing import Final
from uuid import uuid4

from pydantic import JsonValue, TypeAdapter

_JSON = TypeAdapter(JsonValue)
_PUBLICATION: Final = "1" * 64
_CAPABILITY: Final = "signalprobe.algorithm.count"
_RELEASE: Final = "7.2.1"


def _exchange(
    child: subprocess.Popen[bytes],
    request_id: int,
    operation: dict[str, JsonValue],
) -> JsonValue:
    if child.stdin is None or child.stdout is None:
        raise AssertionError("Signalprobe stdio is unavailable")
    frame = json.dumps({"version": 1, "id": request_id, "operation": operation})
    child.stdin.write(frame.encode("utf-8") + b"\n")
    child.stdin.flush()
    descriptor = child.stdout.fileno()
    deadline = time.monotonic() + 10
    response = bytearray()
    while not response.endswith(b"\n"):
        if len(response) >= 4096:
            raise AssertionError(
                "Signalprobe response exceeded the fixture limit"
            )
        if not select.select(
            [descriptor], [], [], max(0, deadline - time.monotonic())
        )[0]:
            raise AssertionError(f"Signalprobe request {request_id} timed out")
        part = os.read(descriptor, 4096 - len(response))
        if not part:
            raise AssertionError(
                f"Signalprobe closed stdout at request {request_id}"
            )
        response.extend(part)
    envelope = _JSON.validate_json(response)
    if (
        not isinstance(envelope, dict)
        or set(envelope) != {"version", "id", "outcome"}
        or envelope.get("version") != 1
        or envelope.get("id") != request_id
    ):
        raise AssertionError("Signalprobe returned an uncorrelated response")
    return envelope["outcome"]


class SignalprobeLauncherTest(unittest.TestCase):
    def test_runs_and_reaps_the_exact_packaged_elf(self) -> None:
        """The process that execs the sealed artifact completes and is reaped."""
        runfiles = (
            Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
        )
        package = runfiles / "tests/e2e/fixtures/signalprobe"
        launcher = runfiles / "platform/vision/plugin_launcher/isolated_plugin"
        digest = (
            (package / "signalprobe-manifest.sha256")
            .read_text(encoding="ascii")
            .strip()
        )
        worker = str(uuid4())
        with tempfile.TemporaryDirectory() as temporary:
            layout = Path(temporary)
            with tarfile.open(package / "signalprobe-layout.tar") as archive:
                archive.extractall(layout, filter="data")
            manifest = (layout / "blobs/sha256" / digest).read_bytes()
            self.assertEqual(hashlib.sha256(manifest).hexdigest(), digest)
            arguments = [
                str(launcher),
                "--layout",
                str(layout),
                "--artifact-sha256",
                digest,
                "--parent-pid",
                str(os.getpid()),
                "--",
                "--profile",
                "signalprobe",
                "--entrypoint",
                "count_words",
                "--capability-id",
                _CAPABILITY,
                "--capability-version",
                _RELEASE,
                "--publication-sha256",
                _PUBLICATION,
                "--artifact-sha256",
                digest,
            ]
            with subprocess.Popen(
                arguments,
                env={},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as child:
                try:
                    self._check_lifecycle(child, worker, digest)
                    assert child.stdin is not None
                    child.stdin.close()
                    self.assertEqual(child.wait(timeout=10), 0)
                    with self.assertRaises(ChildProcessError):
                        os.waitpid(child.pid, os.WNOHANG)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=10)

    def _check_lifecycle(
        self, child: subprocess.Popen[bytes], worker: str, digest: str
    ) -> None:
        start: dict[str, JsonValue] = {
            "type": "start",
            "worker": worker,
            "profile": "signalprobe",
            "resources": {
                "cpu_millis": 1000,
                "memory_bytes": 1048576,
                "gpu_millis": 0,
                "vram_bytes": 0,
            },
        }
        self.assertEqual(_exchange(child, 1, start), {"type": "ack"})
        self.assertIn(
            "memfd:galadril-plugin", os.readlink(f"/proc/{child.pid}/exe")
        )
        self.assertEqual(
            _exchange(
                child,
                2,
                {"type": "load", "worker": worker, "model": "no-model"},
            ),
            {"type": "ack"},
        )
        self.assertEqual(
            _exchange(
                child,
                3,
                {
                    "type": "execute",
                    "worker": worker,
                    "entrypoint": "count_words",
                    "input": {
                        "plugin_binding": {
                            "capability_id": _CAPABILITY,
                            "capability_version": _RELEASE,
                            "publication_sha256": _PUBLICATION,
                            "artifact_sha256": digest,
                        },
                        "data": "One leaf falls beside two stones.",
                        "parameters": {},
                    },
                },
            ),
            {
                "type": "result",
                "output": {
                    "type": "completed",
                    "output": {"proposal": {"words": 6}},
                },
            },
        )
        self.assertEqual(
            _exchange(child, 4, {"type": "destroy", "worker": worker}),
            {"type": "ack"},
        )
        self.assertEqual(
            _exchange(child, 5, {"type": "status", "worker": worker}),
            {"type": "status", "state": "absent"},
        )


if __name__ == "__main__":
    # Match the production launcher contract even when the test VM starts as root.
    if os.getuid() == 0:
        os.setgroups([])
        os.setgid(65534)
        os.setuid(65534)
    unittest.main()
