"""Run production control and native slot in separate private PID namespaces."""

import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

from worker_fixture import offline_bundle

LOADER = sys.argv.pop(1)
WORKER = sys.argv.pop(1)
MANIFEST = Path(sys.argv.pop(1))
IMAGE = "local/execution:qualification"


def docker(*args: str) -> str:
    """Return bounded synthetic test output from the isolated Docker daemon."""
    result = subprocess.run(
        ["docker", *args], capture_output=True, timeout=90, check=False
    )
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-600:])
    return result.stdout.decode().strip()


class RuntimeTest(unittest.TestCase):
    def test_real_private_execution(self) -> None:
        self.exercise("verdict")

    def test_sealed_executable(self) -> None:
        self.exercise("sealed")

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
        suffix = uuid4().hex
        volumes = ("state", "keys", "socket", "policy", "runtime", "artifacts")
        for volume in volumes:
            name = volume + suffix
            docker("volume", "create", name)
            self.addCleanup(docker, "volume", "rm", name)
        if mode == "workspace":
            self.install_workspace("artifacts" + suffix)
        mounts = tuple(
            arg for v in volumes for arg in ("-v", f"{v}{suffix}:/{v}")
        )
        docker(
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
            IMAGE,
            "prepare",
        )
        safe = (
            "--read-only",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            "--pids-limit=32",
            "--memory=1g" if mode == "workspace" else "--memory=512m",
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
