"""Run production control and native slot in separate private PID namespaces."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

from worker_fixture import offline_bundle

LOADER = sys.argv.pop(1)
VISION_LOADER = sys.argv.pop(1)
VISION_IMAGE = "local/execution:vision-qualification"
WORKER = sys.argv.pop(1)
MANIFEST = Path(sys.argv.pop(1))
IMAGE = "local/execution:qualification"


def docker(*args: str, timeout: int = 90) -> str:
    """Return bounded synthetic test output from the isolated Docker daemon."""
    result = subprocess.run(
        ["docker", *args], capture_output=True, timeout=timeout, check=False
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-600:])
    return result.stdout.decode().strip()


class RuntimeTest(unittest.TestCase):
    def test_real_private_execution(self) -> None:
        self.exercise("verdict")

    def test_sealed_executable(self) -> None:
        self.exercise("sealed")

    def test_sealed_scribe_client(self) -> None:
        self.exercise("scribe")

    def test_vision_algorithm(self) -> None:
        self.exercise("vision")

    def test_compiler(self) -> None:
        self.exercise("workspace")

    def install_workspace(self, volume: str) -> None:
        subprocess.run(
            ["bash", WORKER], check=True, capture_output=True, timeout=180
        )
        with tempfile.TemporaryDirectory() as directory:
            bundle = Path(directory) / "bundle.ttb"
            offline_bundle(MANIFEST, bundle)
            subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "-i",
                    "--network=none",
                    "--cap-drop=ALL",
                    "-v",
                    f"{volume}:/bundle",
                    "busybox:1.37.0-musl",
                    "sh",
                    "-ec",
                    "cat > /bundle/bundle.ttb; sha256sum /bundle/bundle.ttb | cut -d ' ' -f 1 > /bundle/bundle.sha256; chmod 644 /bundle/bundle.ttb /bundle/bundle.sha256",
                ],
                input=bundle.read_bytes(),
                check=True,
                capture_output=True,
                timeout=90,
            )
        docker(
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "-v",
            f"{volume}:/bundle-source:ro",
            "-v",
            f"{volume}:/artifacts",
            "local/document-worker:test",
            "--install-rootfs",
            "/artifacts/runtime",
        )

    def exercise(self, mode: str) -> None:
        subprocess.run(
            ["bash", LOADER], check=True, timeout=180, capture_output=True
        )
        if mode == "vision":
            subprocess.run(
                ["bash", VISION_LOADER],
                check=True,
                timeout=180,
                capture_output=True,
            )
        suffix = uuid4().hex
        volumes = (
            "state",
            "keys",
            "socket",
            "policy",
            "runtime",
            "artifacts",
            "caller",
        )
        for volume in volumes:
            name = volume + suffix
            docker("volume", "create", name)
            self.addCleanup(docker, "volume", "rm", name)
        if mode == "workspace":
            self.install_workspace("artifacts" + suffix)
        mounts = tuple(
            arg for v in volumes for arg in ("-v", f"{v}{suffix}:/{v}")
        )
        metadata = docker(
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--cap-add=CHOWN",
            "--user=0:0",
            *mounts,
            "-e",
            f"TEST_PROFILE={mode}",
            "--entrypoint=/live",
            VISION_IMAGE if mode == "vision" else IMAGE,
            "prepare",
        )
        safe = (
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=32",
            {
                "workspace": "--memory=1g",
                "scribe": "--memory=256m",
                "vision": "--memory=256m",
            }.get(mode, "--memory=512m"),
            "--cpus=0.5",
        )
        slot = docker(
            "run",
            "-d",
            *safe,
            "--network=none",
            "--user=1000:1000",
            "-v",
            f"artifacts{suffix}:/artifacts:ro",
            *(
                [
                    "--tmpfs",
                    "/scratch:size=64m,mode=0700,uid=1000,gid=1000,noexec",
                ]
                if mode == "workspace"
                else []
            ),
            "-v",
            f"socket{suffix}:/run/slot",
            "-v",
            f"runtime{suffix}:/etc/execution:ro",
            IMAGE,
            "slot",
        )
        self.addCleanup(docker, "rm", "-f", slot)
        controller = docker(
            "run",
            "-d",
            *safe,
            "--network=none",
            "--user=10001:1000",
            "-e",
            "EXECUTION_BIND=127.0.0.1:50071",
            "-v",
            f"socket{suffix}:/run/slots/slot-a:ro",
            "-v",
            f"policy{suffix}:/etc/execution:ro",
            "-v",
            f"keys{suffix}:/run/credentials:ro",
            "-v",
            f"state{suffix}:/var/lib/execution",
            IMAGE,
            "control",
        )
        self.addCleanup(docker, "rm", "-f", controller)
        client = (
            *safe,
            "--user=10001:1000",
            f"--network=container:{controller}",
            "-e",
            f"TEST_PROFILE={mode}",
            "-v",
            f"keys{suffix}:/keys:ro",
            "-v",
            f"policy{suffix}:/policy:ro",
            "--entrypoint=/live",
            IMAGE,
        )
        try:
            docker("run", "--rm", *client)
            if mode == "vision":
                self.check_vision(safe, controller, suffix)
            elif mode == "scribe":
                self.check_scribe(safe, controller, suffix, metadata)
            elif os.getenv("GALADRIL_EXECUTION_BENCH") == "1":
                print(docker("run", "--rm", *client, "bench", timeout=360))
                for role, container in (
                    ("slot", slot),
                    ("controller", controller),
                ):
                    print(
                        "EXECUTION_MEMORY",
                        mode,
                        role,
                        docker(
                            "stats",
                            "--no-stream",
                            "--format={{.MemUsage}}",
                            container,
                        ),
                    )
            if mode == "sealed":
                self.interrupt(controller, slot, client)
                self.revoke(controller, slot, client, suffix)
            else:
                docker("restart", controller)
            docker("run", "--rm", *client)
        except RuntimeError as error:
            for container in (slot, controller):
                print(
                    docker(
                        "inspect",
                        "--format={{.State.Status}} {{.State.ExitCode}}",
                        container,
                    )
                )
                output = subprocess.run(
                    ["docker", "logs", "--tail", "8", container],
                    timeout=10,
                    check=False,
                    capture_output=True,
                )
                print(output.stderr.decode(errors="replace")[-500:])
                print(output.stdout.decode(errors="replace")[-500:])
            self.fail(str(error))

    def check_vision(
        self, safe: tuple[str, ...], controller: str, suffix: str
    ) -> None:
        """Run the actual Vision host with no authority key or layout mounted."""
        result = docker(
            "run",
            "--rm",
            *safe,
            "--user=10001:1000",
            f"--network=container:{controller}",
            "-v",
            f"caller{suffix}:/run/credentials:ro",
            "-e",
            "GALADRIL_EXECUTION_ENDPOINT=http://127.0.0.1:50071",
            "-e",
            "SIGNALPROBE_QUALIFICATION=1",
            VISION_IMAGE,
            "--exact",
            "remote_plugin::tests::sealed_invocation_requires_a_deployment_and_a_receipt",
            "--nocapture",
        )
        self.assertIn("Signalprobe reservation retired", result)

    def check_scribe(
        self, safe: tuple[str, ...], controller: str, suffix: str, metadata: str
    ) -> None:
        """Exercise the packaged client using only a caller key and a permit."""
        base = (
            "run",
            "--rm",
            *safe,
            "--user=10001:1000",
            f"--network=container:{controller}",
            "-v",
            f"caller{suffix}:/run/credentials:ro",
        )
        payload = (
            b'{"version":1,"id":1,"type":"start"}\n'
            b'{"version":1,"id":2,"type":"load"}\n'
            b'{"version":1,"id":3,"type":"execute","data":{"query":"two","aliases":["one","two"]}}\n'
            b'{"version":1,"id":4,"type":"destroy"}\n'
        )
        self.assertIn("tenant-a", metadata)
        permit = "/run/credentials/permit.json"
        for location, record, accepted in (
            (permit, metadata.replace("tenant-a", "tenant-b"), False),
            ("/run/credentials/./permit.json", metadata, False),
            (permit, metadata + "{}", False),
            (permit, metadata, True),
        ):
            result = subprocess.run(
                [
                    "docker",
                    *base,
                    "-i",
                    "--entrypoint=/execution-client",
                    "-e",
                    "GALADRIL_EXECUTION_ENDPOINT=http://127.0.0.1:50071",
                    "-e",
                    f"GALADRIL_EXECUTION_PERMIT={location}",
                    "-e",
                    f"GALADRIL_EXECUTION_METADATA={record}",
                    IMAGE,
                ],
                input=payload,
                timeout=30,
                check=False,
                capture_output=True,
            )
            if not accepted:
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(result.stdout)
                continue
            self.assertEqual(result.returncode, 0, result.stderr[-200:])
            self.assertEqual(len(result.stdout.splitlines()), 4)
            self.assertIn(b'"proposal":{"aliases":["two"]}', result.stdout)
            self.assertTrue(
                result.stdout.endswith(b'"id":4,"outcome":{"type":"ack"}}\n')
            )

    def expect_members(self, slot: str, expected: int) -> None:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if (
                len(docker("top", slot, "-eo", "pid").splitlines())
                == expected + 1
            ):
                return
            time.sleep(0.05)
        self.fail(f"Expected {expected} slot processes")

    def revoke(
        self, controller: str, slot: str, client: tuple[str, ...], suffix: str
    ) -> None:
        """Withdraw a running authorization and roll back the file after restart."""
        pending = docker("run", "-d", *client, "interrupt")
        self.addCleanup(docker, "rm", "-f", pending)
        self.expect_members(slot, 2)
        update = (
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--user=0:0",
            "-v",
            f"policy{suffix}:/policy",
            "--entrypoint=/live",
            IMAGE,
        )
        docker(*update, "withdraw")
        self.expect_members(slot, 1)
        self.assertNotEqual(docker("wait", pending), "0")
        docker("run", "--rm", *client, "denied")
        docker("stop", "-t", "1", controller)
        docker(*update, "rollback")
        docker("start", controller)
        docker("run", "--rm", *client, "denied")

    def interrupt(
        self, controller: str, slot: str, client: tuple[str, ...]
    ) -> None:
        """Hold an actual sealed process across cancellation and controller death."""
        for victim in ("caller", "controller"):
            pending = docker("run", "-d", *client, "delay")
            self.addCleanup(docker, "rm", "-f", pending)
            self.expect_members(slot, 2)
            docker("run", "--rm", *client, "saturation")
            self.expect_members(slot, 2)
            docker("kill", pending if victim == "caller" else controller)
            self.expect_members(slot, 1)
            self.assertNotEqual(docker("wait", pending), "0")
            if victim == "caller":
                docker("run", "--rm", *client)
            else:
                docker("start", controller)


if __name__ == "__main__":
    unittest.main()
