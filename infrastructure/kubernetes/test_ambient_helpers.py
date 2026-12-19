"""Verifies Ambient orchestration without requiring a Kubernetes cluster."""

from __future__ import annotations

import os
import subprocess
import unittest
from unittest.mock import patch

from infrastructure.kubernetes import test_ambient


class KubectlCommandTest(unittest.TestCase):
    def test_ingress_starts_only_after_waypoint_and_backends_are_ready(
        self,
    ) -> None:
        manifests: list[dict[str, object]] = [
            {"kind": "Gateway", "metadata": {"name": "public-gateway"}},
            {"kind": "Gateway", "metadata": {"name": "api-waypoint"}},
            {"kind": "Deployment", "metadata": {"name": "gateway"}},
        ]
        calls: list[tuple[tuple[str, ...], str]] = []

        def record(*args: str, payload: str = "") -> str:
            calls.append((args, payload))
            return ""

        with patch.object(test_ambient, "kubectl", record):
            test_ambient.apply_mesh(manifests)
        (_, backends), (waypoint, _), (pods, _), (_, ingress), (gateway, _) = (
            calls
        )
        self.assertIn("api-waypoint", backends)
        self.assertNotIn("public-gateway", backends)
        self.assertIn("--for=condition=Programmed", waypoint)
        self.assertIn(
            "gateways.gateway.networking.k8s.io/api-waypoint", waypoint
        )
        self.assertIn("--for=condition=Ready", pods)
        self.assertIn("public-gateway", ingress)
        self.assertIn("ClusterIP", ingress)
        self.assertIn(
            "gateways.gateway.networking.k8s.io/public-gateway", gateway
        )

    def test_port_forward_uses_the_port_allocated_by_kubectl(self) -> None:
        self.assertEqual(
            test_ambient.forwarded_port(
                "Forwarding from 127.0.0.1:51234 -> 443\n"
            ),
            51234,
        )
        self.assertIsNone(test_ambient.forwarded_port("Waiting for ingress"))

    def test_port_forward_requires_a_valid_loopback_listener(self) -> None:
        for line in (
            "Forwarding from 127.0.0.1:0 -> 443",
            "Forwarding from 127.0.0.1:65536 -> 443",
            "error: Forwarding from 127.0.0.1:51234 -> 443",
            "Forwarding from 127.0.0.1:51234 -> 4430",
        ):
            with self.subTest(line=line):
                self.assertIsNone(test_ambient.forwarded_port(line))

    def test_environment_cannot_replace_the_kubectl_executable(self) -> None:
        """Prevents environment values from becoming executable commands."""
        with (
            patch.dict(os.environ, {"GALADRIL_KUBECTL": "/tmp/untrusted-tool"}),
            patch.object(
                test_ambient.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, stdout="ready"),
            ) as run,
        ):
            self.assertEqual(
                test_ambient.kubectl("apply", "-f", "-", payload="fixture"),
                "ready",
            )
        run.assert_called_once_with(
            ["kubectl", "apply", "-f", "-"],
            input="fixture",
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=210,
            check=False,
        )

    def test_curl_status_is_read_from_the_write_out_record(self) -> None:
        self.assertEqual(
            test_ambient.probe_status(
                "body ending in 200\nGALADRIL_HTTP_STATUS=403\n"
            ),
            403,
        )
        self.assertEqual(
            test_ambient.probe_status(
                "curl: no HTTP response\nGALADRIL_HTTP_STATUS=000\n"
                "command terminated with exit code 28\n"
            ),
            0,
        )
        for output in ("kubectl failed: 000", "GALADRIL_HTTP_STATUS=999", ""):
            with self.subTest(output=output), self.assertRaises(AssertionError):
                test_ambient.probe_status(output)

    def test_probe_keeps_curl_diagnostics_out_of_the_status_stream(
        self,
    ) -> None:
        """A transport failure can write stderr after curl's status line."""
        with patch.object(
            test_ambient.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                [],
                28,
                stdout="GALADRIL_HTTP_STATUS=000\n",
                stderr="curl: (28) timeout\ncommand terminated with exit code 28\n",
            ),
        ) as run:
            output = test_ambient.kubectl("exec", "caller-plain", check=False)
        self.assertEqual(run.call_args.kwargs["stderr"], subprocess.PIPE)
        self.assertEqual(test_ambient.probe_status(output), 0)

    def test_failed_command_preserves_the_primary_diagnostic(self) -> None:
        """Keeps cluster failures actionable after restricting the executable."""
        with patch.object(
            test_ambient.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(
                [], 1, stdout="cluster unavailable"
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "cluster unavailable"):
                test_ambient.kubectl("get", "pods")
            self.assertEqual(
                test_ambient.kubectl("get", "pods", check=False),
                "cluster unavailable",
            )


if __name__ == "__main__":
    unittest.main()
