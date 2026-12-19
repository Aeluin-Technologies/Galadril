"""Deployment contracts for the staged native Vision controller."""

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


class VisionLocalDeploymentTest(unittest.TestCase):
    def test_model_workloads_share_only_their_own_keys(self) -> None:
        services = mapping(load_yaml(ROOT / "docker/models.yaml")["services"])
        self.assertEqual(
            set(services), {"registry", "gateway", "scribe", "vision-worker"}
        )
        for name, peers in (
            ("gateway", {"ray", "scribe", "vision"}),
            ("scribe", {"scribe"}),
            ("vision-worker", {"vision", "ray"}),
            ("registry", set[str]()),
        ):
            workload = mapping(services[name])
            self.assertNotIn("ports", workload)
            keys: set[str] = set()
            for volume in records(workload["volumes"]):
                target = str(volume["target"])
                if target.startswith("/run/model-secrets/"):
                    self.assertTrue(volume["read_only"])
                    keys.add(target.split("/")[-1].removesuffix("-key"))
                if target == "/var/lib/galadril/model-snapshots":
                    self.assertEqual(volume["read_only"], name != "registry")
            self.assertEqual(keys, peers)
        self.assertIn("registry", str(services["scribe"]))
        policy = load_yaml_documents(
            ROOT / "kubernetes-overlays/models/transport.yaml"
        )
        self.assertEqual(len(policy), 2)
        self.assertIn(
            "cluster.local/ns/galadril/sa/api-waypoint", str(policy[1])
        )
        self.assertNotIn("public-gateway", str(policy))

    def test_compose_separates_local_ingress_worker_relay_and_migrations(
        self,
    ) -> None:
        services = mapping(
            load_yaml(ROOT / "docker/streaming.yaml")["services"]
        )
        ingress = mapping(services["vision"])
        worker = mapping(services["vision-worker"])
        relay = mapping(services["vision-authz-relay"])
        admin = mapping(services["vision-postgres-admin"])
        self.assertIn("galadril-vision-native-ingress", str(ingress["image"]))
        self.assertIn("galadril-vision-native-local", str(worker["image"]))
        self.assertIn("galadril-vision-authz-relay", str(relay["image"]))
        self.assertIn("galadril-vision-postgres-admin", str(admin["image"]))
        for workload in (worker, relay):
            dependencies = mapping(workload["depends_on"])
            self.assertEqual(
                mapping(dependencies["vision-postgres-admin"])["condition"],
                "service_completed_successfully",
            )
        self.assertNotIn("VISION_DATABASE_URL", mapping(ingress["environment"]))
        self.assertIn("VISION_DATABASE_URL", mapping(worker["environment"]))
        for workload in (ingress, worker, relay, admin):
            self.assertNotIn("ports", workload)
            self.assertNotIn("shm_size", workload)
            self.assertNotIn("UTILS_SERVICE", str(workload))
            self.assertNotIn("RAY_", str(workload))

    def test_kubernetes_preserves_transport_identity_without_shared_secrets(
        self,
    ) -> None:
        manifests = load_yaml_documents(ROOT / "kubernetes/vision.yaml")
        deployments = {
            str(mapping(manifest["metadata"])["name"]): mapping(
                manifest["spec"]
            )
            for manifest in manifests
            if manifest["kind"] == "Deployment"
        }
        self.assertEqual(
            set(deployments), {"vision", "vision-worker", "vision-authz-relay"}
        )
        for name, spec in deployments.items():
            template = mapping(spec["template"])
            pod = mapping(template["spec"])
            (container,) = records(pod["containers"])
            self.assertFalse(pod["automountServiceAccountToken"])
            self.assertNotIn("ports", container)
            self.assertNotIn("envFrom", container)
            secrets = {
                mapping(volume["secret"])["secretName"]
                for volume in records(pod["volumes"])
                if "secret" in volume
            }
            if name == "vision-authz-relay":
                self.assertEqual(secrets, {"vision-authz-relay"})
                self.assertNotEqual(pod["serviceAccountName"], "vision")
            else:
                self.assertEqual(pod["serviceAccountName"], "vision")
                self.assertIn("gol-worker-key", secrets)
                self.assertNotIn("vision-authz-relay", secrets)
                self.assertFalse(
                    any("ray" in str(secret) for secret in secrets)
                )

    def test_kubernetes_migration_is_explicit_and_credentials_rotate_by_role(
        self,
    ) -> None:
        kube = ROOT / "kubernetes"
        migration_manifest = "vision-postgres-job.yaml"
        self.assertNotIn(
            migration_manifest,
            strings(load_yaml(kube / "kustomization.yaml")["resources"]),
        )
        (job,) = (
            manifest
            for manifest in load_yaml_documents(kube / migration_manifest)
            if manifest["kind"] == "Job"
        )
        self.assertEqual(mapping(job["spec"])["backoffLimit"], 0)
        vault_secrets = {
            mapping(secret["metadata"])["name"]: mapping(secret["spec"])
            for secret in load_yaml_documents(kube / "vault/secrets.yaml")
            if secret["kind"] == "VaultStaticSecret"
        }
        for secret, deployment in (
            ("vision-local-scientific", "vision-worker"),
            ("vision-local-worker", "vision-worker"),
            ("vision-runtime", "vision-worker"),
            ("vision-authz-relay", "vision-authz-relay"),
        ):
            self.assertEqual(
                records(vault_secrets[secret]["rolloutRestartTargets"]),
                [{"kind": "Deployment", "name": deployment}],
            )


class VisionRayDeploymentTest(unittest.TestCase):
    def test_candidate_is_outside_default_deployment(self) -> None:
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
                "ray://ray.example.invalid:10001",
            ],
        )
        environment = mapping(external["environment"])
        self.assertEqual(environment["RAY_USE_TLS"], "1")
        self.assertEqual(environment["RAY_AUTH_MODE"], "token")
        self.assertNotIn("RAY_AUTH_TOKEN", environment)
        self.assertNotIn("VISION_RAY_JOURNAL_DATABASE_URL", environment)


if __name__ == "__main__":
    unittest.main()
