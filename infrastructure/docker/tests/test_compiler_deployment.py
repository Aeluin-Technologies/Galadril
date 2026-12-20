"""Deployment contracts keep orchestration shared and worker resources restricted."""

from __future__ import annotations

import unittest
from pathlib import Path

from infrastructure.docker.tests.configuration import (
    load_yaml,
    load_yaml_documents,
    mapping,
    records,
    strings,
)

ROOT = Path(__file__).resolve().parents[2]


class CompilerDeploymentTest(unittest.TestCase):
    def test_compose_runs_only_one_permanent_compiler_container(self) -> None:
        services = mapping(
            load_yaml(ROOT / "docker/document-compiler.yaml")["services"]
        )
        self.assertNotIn("document-supervisor", services)
        api = mapping(services["document-compiler"])
        self.assertEqual(api["container_name"], "document-compiler")
        environment = mapping(api["environment"])
        self.assertNotIn("DOCUMENT_COMPILER_WORKER_SOCKET", environment)
        self.assertNotIn("DOCUMENT_COMPILER_WORKER_ROOTFS", environment)
        self.assertNotIn("DOCUMENT_COMPILER_WORKER_STATE", environment)
        self.assertNotIn(
            "document-worker-root:/worker-root:ro", strings(api["volumes"])
        )
        self.assertNotIn("document-worker-rootfs", mapping(api["depends_on"]))
        overlay = mapping(load_yaml(ROOT / "docker/execution.yaml")["services"])
        slot = mapping(overlay["execution-workspace"])
        self.assertIn(
            "document-worker-root:/worker-root:ro", strings(slot["volumes"])
        )
        self.assertIn("document-worker-rootfs", mapping(slot["depends_on"]))
        self.assertTrue(slot["tmpfs"])
        self.assertEqual(slot["network_mode"], "none")
        self.assertEqual(slot["cap_drop"], ["ALL"])
        self.assertEqual(api["mem_limit"], "3072m")
        self.assertEqual(api["cpus"], 3)
        self.assertIs(api["read_only"], True)
        self.assertEqual(api["cap_drop"], ["ALL"])
        self.assertNotIn("tmpfs", api)
        initializer = mapping(services["document-worker-rootfs"])
        self.assertEqual(initializer["network_mode"], "none")
        self.assertNotIn(
            "DOCUMENT_COMPILER_S3_SECRET_KEY",
            mapping(initializer["environment"]),
        )

    def test_kubernetes_keeps_only_initializer_and_combined_api(self) -> None:
        documents = load_yaml_documents(
            ROOT / "kubernetes-overlays/document-compiler/sandbox.yaml"
        )
        deployment = next(
            doc for doc in documents if doc["kind"] == "Deployment"
        )
        pod = mapping(mapping(mapping(deployment["spec"])["template"])["spec"])
        containers = records(pod["containers"])
        self.assertEqual(
            [container["name"] for container in containers], ["api"]
        )
        api = containers[0]
        mounts = {
            entry["name"]: entry for entry in records(api["volumeMounts"])
        }
        self.assertIs(mounts["worker-root"]["readOnly"], True)
        self.assertEqual(
            mounts["state"]["mountPath"], "/run/document-compiler-state"
        )
        self.assertNotIn("ipc", mounts)
        env = {entry["name"]: entry for entry in records(api["env"])}
        self.assertEqual(
            env["DOCUMENT_COMPILER_WORKER_ROOTFS"]["value"], "/worker-root"
        )
        self.assertNotIn("DOCUMENT_COMPILER_WORKER_SOCKET", env)
        limits = mapping(mapping(api["resources"])["limits"])
        self.assertEqual(limits["memory"], "3Gi")
        self.assertEqual(str(limits["cpu"]), "3")
        self.assertEqual(
            mapping(api["securityContext"])["capabilities"], {"drop": ["ALL"]}
        )
        self.assertEqual(
            [entry["name"] for entry in records(pod["initContainers"])],
            ["tex-bundle", "worker-rootfs"],
        )
        self.assertNotIn("envFrom", records(pod["initContainers"])[0])
        self.assertNotIn(
            "ipc", [entry["name"] for entry in records(pod["volumes"])]
        )


if __name__ == "__main__":
    unittest.main()
