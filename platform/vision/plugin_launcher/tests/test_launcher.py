"""Verify the sealed executable and the real Linux child lifetime."""

from __future__ import annotations

import hashlib
import json
import os
import select
import subprocess
import tempfile
import unittest
from io import BufferedReader
from pathlib import Path

from native_measurement import measure
from native_startup import inherited_attributes
from unprivileged_supervisor import drop_supervisor_privileges


def digest(contents: bytes) -> str:
    return hashlib.sha256(contents).hexdigest()


class LauncherTest(unittest.TestCase):
    def setUp(self) -> None:
        runfiles = (
            Path(os.environ["TEST_SRCDIR"]) / os.environ["TEST_WORKSPACE"]
        )
        binaries = runfiles / "platform" / "vision" / "plugin_launcher"
        self.launcher = binaries / "isolated_plugin"
        self.probe_path = binaries / "kernel_probe"
        self.probe = self.probe_path.read_bytes()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.layout = Path(temporary.name)
        self.blobs = self.layout / "blobs" / "sha256"
        self.blobs.mkdir(parents=True)
        self.blob = self.blobs / digest(self.probe)
        self.blob.write_bytes(self.probe)
        empty = b"{}"
        (self.blobs / digest(empty)).write_bytes(empty)
        manifest = json.dumps(
            {
                "schemaVersion": 2,
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "artifactType": "application/vnd.galadril.plugin.executable.v1",
                "config": {
                    "mediaType": "application/vnd.oci.empty.v1+json",
                    "digest": f"sha256:{digest(empty)}",
                    "size": len(empty),
                },
                "layers": [
                    {
                        "mediaType": "application/vnd.galadril.plugin.elf.v1",
                        "digest": f"sha256:{self.blob.name}",
                        "size": len(self.probe),
                    },
                ],
            }
        ).encode()
        self.artifact = digest(manifest)
        (self.blobs / self.artifact).write_bytes(manifest)

    def launch(self, mode: str, *args: str) -> list[str]:
        return [
            str(self.launcher),
            "--layout",
            str(self.layout),
            "--artifact-sha256",
            self.artifact,
            "--parent-pid",
            str(os.getpid()),
            "--",
            mode,
            *args,
        ]

    def test_static_probe_runs_before_confinement(self) -> None:
        result = subprocess.run(
            [self.probe_path, "hold"],
            env={},
            capture_output=True,
            input=b"",
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip().isdigit())

    def test_exact_child_is_executed_without_extra_fds_and_reaped(self) -> None:
        measure("sealed", self.check_descriptor_lifetime)

    def check_descriptor_lifetime(self) -> None:
        extra_read, extra_write = os.pipe()
        try:
            with subprocess.Popen(
                self.launch("hold"),
                env={"GALADRIL_TEST_CREDENTIAL": "synthetic"},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                pass_fds=(extra_read, extra_write),
            ) as child:
                assert child.stdout is not None
                assert child.stdin is not None

                ready, _, _ = select.select([child.stdout], [], [], 10)
                self.assertTrue(ready, "sealed child did not report readiness")
                stdout = child.stdout
                assert isinstance(stdout, BufferedReader)
                pid_frame = stdout.readline()
                self.assertEqual(
                    pid_frame, f"{child.pid}\n".encode(), child.poll()
                )
                process = Path("/proc") / str(child.pid)
                self.assertIn(
                    "memfd:galadril-plugin", os.readlink(process / "exe")
                )
                self.assertEqual(os.readlink(process / "fd" / "2"), "/dev/null")
                self.assertEqual(
                    {fd.name for fd in (process / "fd").iterdir()},
                    {"0", "1", "2"},
                )
                child.stdin.close()
                self.assertEqual(child.wait(timeout=10), 0)
                with self.assertRaises(ChildProcessError):
                    os.waitpid(child.pid, os.WNOHANG)
        finally:
            os.close(extra_read)
            os.close(extra_write)

    def test_denies_files_sockets_and_descendants(self) -> None:
        sensitive = self.layout / "synthetic-credential"
        sensitive.write_bytes(b"synthetic test credential")
        for mode, args in [
            ("file", (str(sensitive),)),
            ("socket", ()),
            ("child", ()),
        ]:
            with self.subTest(mode=mode):
                result = subprocess.run(
                    self.launch(mode, *args),
                    capture_output=True,
                    input=b"",
                    timeout=10,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, b"reached\n")

    def test_partial_install_cannot_reach_the_sealed_entrypoint(self) -> None:
        for mode, allowed, command in inherited_attributes(self.launch("hold")):
            with self.subTest(mode=mode):
                result = subprocess.run(
                    command,
                    env={},
                    input=b"",
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
                self.assertEqual(result.returncode == 0, allowed, result.stderr)
                self.assertEqual(result.stdout.strip().isdigit(), allowed)

    def test_wrong_parent_fails_before_executing_payload(self) -> None:
        command = self.launch("hold")
        command[command.index("--parent-pid") + 1] = "0"
        result = subprocess.run(
            command, input=b"", capture_output=True, timeout=5, check=False
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)

    def test_rejects_mismatched_blob_before_execution(self) -> None:
        self.blob.write_bytes(self.probe[:-1] + bytes([self.probe[-1] ^ 1]))
        result = subprocess.run(
            self.launch("hold"),
            capture_output=True,
            input=b"",
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, b"")
        self.assertIn(b"artifact rejected", result.stderr)


if __name__ == "__main__":
    drop_supervisor_privileges()
    unittest.main()
