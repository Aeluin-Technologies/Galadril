"""Deployment contracts for the isolated Vision Ray network."""

from __future__ import annotations

import unittest
from pathlib import Path

from infrastructure.docker.tests.configuration import (
    load_yaml,
    load_yaml_documents,
    mapping,
    strings,
)

ROOT = Path(__file__).resolve().parents[2]
RAY = ROOT / "kubernetes-overlays/vision-ray"


class VisionRayDeploymentTest(unittest.TestCase):
    def test_isolation_is_opt_in(self) -> None:
        self.assertEqual(
            load_yaml(RAY / "kustomization.yaml")["resources"],
            ["namespace.yaml", "network-policy.yaml"],
        )
        self.assertIn(
            "vision.yaml",
            strings(
                load_yaml(ROOT / "kubernetes/kustomization.yaml")["resources"]
            ),
        )
        self.assertNotIn(
            "vision-ray",
            (ROOT / "kubernetes/kustomization.yaml").read_text(
                encoding="utf-8"
            ),
        )

    def test_all_ray_namespace_pods_start_isolated(self) -> None:
        namespace = load_yaml(RAY / "namespace.yaml")
        self.assertEqual(namespace["kind"], "Namespace")
        metadata = mapping(namespace["metadata"])
        self.assertEqual(metadata["name"], "vision-ray")
        self.assertEqual(
            mapping(metadata["labels"])["pod-security.kubernetes.io/enforce"],
            "restricted",
        )
        self.assertEqual(
            self._policy("default-deny"),
            {"podSelector": {}, "policyTypes": ["Ingress", "Egress"]},
        )

    def test_ray_members_can_reach_only_cluster_peers_and_dns(self) -> None:
        member = {"podSelector": {"matchLabels": {"ray.io/cluster": "vision"}}}
        dns = {
            "namespaceSelector": {
                "matchLabels": {"kubernetes.io/metadata.name": "kube-system"}
            },
            "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}},
        }
        self.assertEqual(
            self._policy("ray-peers"),
            {
                **member,
                "policyTypes": ["Ingress", "Egress"],
                "ingress": [{"from": [member]}],
                "egress": [
                    {"to": [member]},
                    {
                        "to": [dns],
                        "ports": [
                            {"port": 53, "protocol": "UDP"},
                            {"port": 53, "protocol": "TCP"},
                        ],
                    },
                ],
            },
        )

    def test_only_the_controller_gets_the_ray_client_port(self) -> None:
        self.assertEqual(
            self._policy("vision-ray-client"),
            {
                "podSelector": {
                    "matchLabels": {
                        "ray.io/cluster": "vision",
                        "ray.io/node-type": "head",
                    }
                },
                "policyTypes": ["Ingress"],
                "ingress": [
                    {
                        "from": [
                            {
                                "namespaceSelector": {
                                    "matchLabels": {
                                        "kubernetes.io/metadata.name": "galadril"
                                    }
                                },
                                "podSelector": {
                                    "matchLabels": {
                                        "app.kubernetes.io/name": "vision",
                                        "app.kubernetes.io/component": "controller",
                                    }
                                },
                            }
                        ],
                        "ports": [{"port": 10001, "protocol": "TCP"}],
                    }
                ],
            },
        )
        self.assertEqual(
            {
                mapping(doc["metadata"])["name"]
                for doc in load_yaml_documents(RAY / "network-policy.yaml")
            },
            {"default-deny", "ray-peers", "vision-ray-client"},
        )

    def _policy(self, name: str) -> dict[str, object]:
        for doc in load_yaml_documents(RAY / "network-policy.yaml"):
            if mapping(doc["metadata"])["name"] == name:
                self.assertEqual(doc["kind"], "NetworkPolicy")
                self.assertEqual(doc["apiVersion"], "networking.k8s.io/v1")
                return mapping(doc["spec"])
        self.fail(f"Missing Ray policy {name}")


if __name__ == "__main__":
    unittest.main()
