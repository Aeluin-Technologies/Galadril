"""Deployment contracts for the staged native Vision controller."""

from __future__ import annotations

import unittest
from pathlib import Path

from infrastructure.docker.tests.configuration import (
    load_json,
    load_yaml,
    mapping,
    records,
    strings,
)

ROOT = Path(__file__).resolve().parents[2]
RAY = ROOT / "kubernetes-overlays/vision-ray"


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
