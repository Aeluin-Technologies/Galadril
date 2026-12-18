"""Checks isolated cluster cleanup when provisioning or tests fail."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from infrastructure.kubernetes.cluster import isolated_cluster


class CommandScript:
    def __init__(self, *results: str | subprocess.SubprocessError) -> None:
        self.results = iter(results)
        self.commands: list[tuple[list[str], bool, int]] = []

    def __call__(
        self, args: list[str], *, check: bool = True, timeout: int = 300
    ) -> str:
        self.commands.append((args, check, timeout))
        result = next(self.results)
        if isinstance(result, subprocess.SubprocessError):
            raise result
        return result


class ClusterLifecycleTest(unittest.TestCase):
    def test_cleanup_failure_fails_an_otherwise_successful_test(self) -> None:
        failure = subprocess.TimeoutExpired("k3d", 300)
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch(
                "infrastructure.kubernetes.cluster.run",
                side_effect=["", "", failure],
            ),
        ):
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                with isolated_cluster(Path("/tmp/tools"), Path(temporary)):
                    pass
        self.assertIs(raised.exception, failure)

    def test_cleanup_failure_does_not_replace_the_primary_failure(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch("infrastructure.kubernetes.cluster.run") as run,
        ):
            run.side_effect = ["", "", subprocess.TimeoutExpired("k3d", 300)]
            with self.assertRaisesRegex(ValueError, "primary failure"):
                with isolated_cluster(Path("/tmp/tools"), Path(temporary)):
                    raise ValueError("primary failure")

    def test_cleanup_runs_when_cluster_creation_fails(self) -> None:
        run = CommandScript(
            subprocess.CalledProcessError(1, "k3d"), "server diagnostics", ""
        )
        with patch("infrastructure.kubernetes.cluster.run", new=run):
            with self.assertRaises(subprocess.CalledProcessError):
                with isolated_cluster(Path("/tmp/tools"), Path("/tmp/state")):
                    self.fail("An unavailable cluster must not run tests")
        create, _, _ = run.commands[0]
        delete, check, _ = run.commands[-1]
        self.assertIn("--no-rollback", create)
        self.assertIn("--disable=servicelb@server:*", create)
        self.assertEqual(delete[1:], ["cluster", "delete", create[3]])
        self.assertTrue(check)
        self.assertEqual(
            run.commands[1],
            (
                [
                    "docker",
                    "logs",
                    "--tail",
                    "200",
                    f"k3d-{create[3]}-server-0",
                ],
                False,
                30,
            ),
        )

    def test_diagnostics_failure_preserves_cluster_creation_failure(
        self,
    ) -> None:
        failure = subprocess.CalledProcessError(1, "k3d")
        run = CommandScript(
            failure, subprocess.TimeoutExpired("docker", 30), ""
        )
        with patch("infrastructure.kubernetes.cluster.run", new=run):
            with self.assertRaises(subprocess.CalledProcessError) as raised:
                with isolated_cluster(Path("/tmp/tools"), Path("/tmp/state")):
                    self.fail("An unavailable cluster must not run tests")
        self.assertIs(raised.exception, failure)
        self.assertEqual(run.commands[-1][0][1:3], ["cluster", "delete"])

    def test_cleanup_preserves_test_failure_and_uses_a_unique_name(
        self,
    ) -> None:
        names: list[str] = []
        run = CommandScript("", "", "", "", "", "")
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch("infrastructure.kubernetes.cluster.run", new=run),
        ):
            for _ in range(2):
                with self.assertRaisesRegex(ValueError, "primary failure"):
                    with isolated_cluster(Path("/tmp/tools"), Path(temporary)):
                        names.append(run.commands[-2][0][3])
                        raise ValueError("primary failure")
        self.assertEqual(len(set(names)), 2)
        self.assertTrue(
            all(name.startswith("galadril-test-") for name in names)
        )


if __name__ == "__main__":
    unittest.main()
