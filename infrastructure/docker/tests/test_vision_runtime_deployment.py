"""Deployment contracts for the isolated Vision Ray network."""

from __future__ import annotations

import unittest
from pathlib import Path

from infrastructure.docker.tests.configuration import (
    load_json,
    load_yaml,
    load_yaml_documents,
    mapping,
    records,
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
                                        "app.kubernetes.io/name": "vision-native",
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

    def test_ray_cluster_stays_suspended_until_configured(self) -> None:
        cluster = load_yaml(RAY / "ray-cluster.yaml")
        self.assertEqual(cluster["apiVersion"], "ray.io/v1")
        self.assertEqual(cluster["kind"], "RayCluster")
        self.assertEqual(
            cluster["metadata"], {"name": "vision", "namespace": "vision-ray"}
        )
        spec = mapping(cluster["spec"])
        self.assertIs(spec["suspend"], True)
        self.assertEqual(spec["rayVersion"], "2.59.0")
        self.assertEqual(
            spec["authOptions"],
            {"mode": "token", "secretName": "vision-ray-token"},
        )
        self.assertEqual(spec["tlsOptions"], {"enabled": True})
        self.assertIs(spec["enableInTreeAutoscaling"], True)
        self.assertEqual(mapping(spec["autoscalerOptions"])["version"], "v2")

    def test_head_ports_and_worker_autoscaling_are_bounded(self) -> None:
        spec = mapping(load_yaml(RAY / "ray-cluster.yaml")["spec"])
        head = mapping(spec["headGroupSpec"])
        self.assertEqual(head["serviceType"], "ClusterIP")
        self.assertIs(head["enableIngress"], False)
        start = mapping(head["rayStartParams"])
        self.assertEqual((start["num-cpus"], start["num-gpus"]), ("0", "0"))
        head_pod = mapping(mapping(head["template"])["spec"])
        (head_container,) = records(head_pod["containers"])
        self.assertEqual(
            head_container["ports"],
            [
                {"containerPort": 6379, "name": "gcs"},
                {"containerPort": 10001, "name": "client"},
            ],
        )

        (worker,) = records(spec["workerGroupSpecs"])
        self.assertEqual(
            (worker["replicas"], worker["minReplicas"], worker["maxReplicas"]),
            (0, 0, 4),
        )
        worker_pod = mapping(mapping(worker["template"])["spec"])
        self.assertEqual(worker_pod["restartPolicy"], "Never")
        self.assertNotIn("volumes", mapping(spec["autoscalerOptions"]))
        for pod in (head_pod, worker_pod):
            self.assertIs(pod["automountServiceAccountToken"], False)
            (container,) = records(pod["containers"])
            self.assertEqual(
                container["image"],
                "example.invalid/galadril-vision-ray-node:configure",
            )
            self.assertIs(
                mapping(container["securityContext"])[
                    "allowPrivilegeEscalation"
                ],
                False,
            )
            self.assertEqual(
                mapping(container["securityContext"])["capabilities"],
                {"drop": ["ALL"]},
            )

        api_mounts = records(mapping(spec["autoscalerOptions"])["volumeMounts"])
        api_mount = next(
            mount for mount in api_mounts if mount["name"] == "autoscaler-api"
        )
        self.assertIs(api_mount["readOnly"], True)
        self.assertEqual(
            api_mount["mountPath"],
            "/var/run/secrets/kubernetes.io/serviceaccount",
        )
        self.assertTrue(
            all(
                mount["name"] != "autoscaler-api"
                for mount in records(head_container["volumeMounts"])
            )
        )

    def test_candidate_controller_is_inert_and_uses_private_inputs(
        self,
    ) -> None:
        deployment = load_yaml(RAY / "controller.yaml")
        spec = mapping(deployment["spec"])
        self.assertEqual(spec["replicas"], 0)
        self.assertEqual(mapping(spec["strategy"])["type"], "Recreate")
        template = mapping(spec["template"])
        labels = mapping(mapping(template["metadata"])["labels"])
        self.assertEqual(labels["app.kubernetes.io/component"], "controller")
        self.assertEqual(labels["app.kubernetes.io/name"], "vision-native")
        pod = mapping(template["spec"])
        self.assertEqual(pod["serviceAccountName"], "vision")
        self.assertIs(pod["automountServiceAccountToken"], False)
        (controller,) = records(pod["containers"])
        self.assertEqual(controller["args"], ["/etc/galadril/vision.json"])
        environment = {
            entry["name"]: entry for entry in records(controller["env"])
        }
        journal = mapping(environment["VISION_RAY_JOURNAL_DATABASE_URL"])
        self.assertEqual(
            mapping(journal["valueFrom"])["secretKeyRef"],
            {
                "name": "vision-native-ray-journal",
                "key": "url",
                "optional": True,
            },
        )
        for mount in records(controller["volumeMounts"]):
            if mount["name"] not in {"tmp", "shm"}:
                self.assertIs(mount["readOnly"], True)

    def test_modes_reuse_profile_bindings_and_external_uses_tls(self) -> None:
        config = load_json(RAY / "worker-local.example.json")
        self.assertEqual(config["role"], "worker")
        (binding,) = records(config["publications"])
        profiles = load_json(RAY / "profiles.example.json")
        profile = mapping(profiles[str(binding["profile"])])
        self.assertEqual(profile["tenant_id"], binding["tenant"])
        self.assertEqual(profile["pipeline_id"], binding["pipeline"])
        self.assertEqual(profile["revision_id"], binding["revision"])
        self.assertEqual(profile["step_id"], binding["step"])
        local = mapping(config["runtime"])
        self.assertEqual(local["program"], "/app")
        self.assertEqual(local["mode"], "local")
        self.assertNotIn("--address", strings(local["args"]))
        managed = mapping(
            load_json(RAY / "worker-managed.patch.json")["runtime"]
        )
        self.assertEqual(managed["mode"], "ray-managed")
        self.assertNotIn("args", managed)
        external = mapping(
            load_json(RAY / "worker-external.patch.json")["runtime"]
        )
        self.assertEqual(external["mode"], "distributed")
        self.assertNotEqual(managed["journal_scope"], external["journal_scope"])
        self.assertNotIn("journal_scope", local)
        self.assertEqual(strings(external["args"])[:4], strings(local["args"]))
        self.assertEqual(
            strings(external["args"])[4:],
            [
                "--address",
                "ray://vision-head-svc.vision-ray.svc.cluster.local:10001",
            ],
        )
        environment = mapping(external["environment"])
        self.assertEqual(environment["RAY_USE_TLS"], "1")
        self.assertEqual(environment["RAY_AUTH_MODE"], "token")
        self.assertNotIn("RAY_AUTH_TOKEN", environment)
        self.assertNotIn("VISION_RAY_JOURNAL_DATABASE_URL", environment)

    def _policy(self, name: str) -> dict[str, object]:
        for doc in load_yaml_documents(RAY / "network-policy.yaml"):
            if mapping(doc["metadata"])["name"] == name:
                self.assertEqual(doc["kind"], "NetworkPolicy")
                self.assertEqual(doc["apiVersion"], "networking.k8s.io/v1")
                return mapping(doc["spec"])
        self.fail(f"Missing Ray policy {name}")


if __name__ == "__main__":
    unittest.main()
