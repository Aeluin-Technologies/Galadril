"""Render the opt-in worker overlay and check actual workload and ingress boundaries."""

import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Iterable
from pathlib import Path

import yaml

from infrastructure.kubernetes.test_ambient import mapping, objects

ROOT = Path(__file__).absolute().parent
WORKER = "acquire-lab-north"
PATHS = ["/internal/acquisition/poll", "/internal/acquisition/finish"]


def objects_at(value: object, *keys: str) -> list[dict[str, object]]:
    """Read an object array in a rendered Kubernetes or Envoy document."""
    for key in keys:
        value = mapping(value)[key]
    return objects(value)


def documents(stream: str) -> Iterable[object]:
    """Keep parsed YAML opaque until the document shape is checked."""
    return yaml.safe_load_all(stream)


def render() -> list[dict[str, object]]:
    """Run the pinned client without establishing any connection to a cluster."""
    with tempfile.TemporaryDirectory() as work:
        for directory in (
            "infrastructure/kubernetes",
            "infrastructure/kubernetes/acquisition",
            "infrastructure/gol",
            "schemas/avro",
            "schemas/spicedb",
        ):
            target = Path(work) / directory
            target.mkdir(parents=True, exist_ok=True)
            for path in (ROOT.parents[1] / directory).iterdir():
                if path.suffix in {".yaml", ".json", ".avsc", ".zed"}:
                    shutil.copyfile(path, target / path.name)
        base = Path(work) / "infrastructure/kubernetes"
        overlay = base.parent / "overlay"
        overlay.mkdir()
        (overlay / "kustomization.yaml").write_text(
            "resources: [../kubernetes]\ncomponents: [../kubernetes/acquisition]\n"
        )
        result = subprocess.run(
            [
                ROOT / "bin/kubectl",
                "kustomize",
                overlay,
            ],
            check=True,
            text=True,
            stdout=subprocess.PIPE,
            timeout=30,
        )
        return [mapping(obj) for obj in documents(result.stdout)]


class AcquisitionPolicyTest(unittest.TestCase):
    """Check deployment isolation separately from application authorization."""

    documents: list[dict[str, object]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.documents = render()

    def resource(self, kind: str, name: str) -> dict[str, object]:
        """Require one object of this kind and name."""
        selected = [
            obj
            for obj in self.documents
            if obj["kind"] == kind and mapping(obj["metadata"])["name"] == name
        ]
        self.assertEqual(len(selected), 1, (kind, name))
        return selected[0]

    def spec(self, kind: str, name: str) -> dict[str, object]:
        """Read a unique resource's specification."""
        return mapping(self.resource(kind, name)["spec"])

    def test_single_bronze_consumer(self) -> None:
        spec = self.spec("Deployment", "intake")
        self.assertEqual(spec["replicas"], 1)
        self.assertEqual(spec["strategy"], {"type": "Recreate"})
        pod = mapping(mapping(spec["template"])["spec"])
        self.assertEqual(pod["serviceAccountName"], "intake")
        self.assertIs(pod["automountServiceAccountToken"], False)
        self.assertIs(pod["enableServiceLinks"], False)
        self.assertEqual(pod["nodeSelector"], {"kubernetes.io/os": "linux"})
        security = mapping(pod["securityContext"])
        for field in ("runAsUser", "runAsGroup", "fsGroup"):
            self.assertEqual(security[field], 65532)
        (consumer,) = objects(pod["containers"])
        self.assertEqual(
            consumer["image"],
            "ghcr.io/aeluin-technologies/galadril-intake-jvm:latest",
        )
        for field in ("args", "command", "ports", "envFrom"):
            self.assertNotIn(field, consumer)
        mounts = {
            entry["name"]: entry["mountPath"]
            for entry in objects(consumer["volumeMounts"])
        }
        self.assertEqual(mounts["runtime"], "/run/intake-runtime")
        self.assertNotIn("spicedb-schema", mounts)
        volumes = {entry["name"]: entry for entry in objects(pod["volumes"])}
        self.assertEqual(
            volumes["runtime"]["emptyDir"],
            {"medium": "Memory", "sizeLimit": "4Mi"},
        )
        for name, key in (
            ("connectors", "connectors.yaml"),
            ("ingestion-secrets", "intake-key"),
            ("ingestion-delivery", "kafka-key"),
        ):
            secret = mapping(volumes[name]["secret"])
            self.assertEqual(secret["defaultMode"], 0o440)
            self.assertEqual(secret["items"], [{"key": key, "path": key}])

    def test_worker(self) -> None:
        namespaced = [
            obj["kind"]
            for obj in self.documents
            if mapping(obj["metadata"]).get("namespace") == WORKER
        ]
        self.assertCountEqual(
            namespaced, ["ServiceAccount", "NetworkPolicy", "Deployment"]
        )
        self.assertIs(
            self.resource("ServiceAccount", WORKER)[
                "automountServiceAccountToken"
            ],
            False,
        )
        template = mapping(self.spec("Deployment", WORKER)["template"])
        pod = mapping(template["spec"])
        self.assertEqual(pod["serviceAccountName"], WORKER)
        self.assertIs(pod["automountServiceAccountToken"], False)
        self.assertIs(pod["enableServiceLinks"], False)
        (worker,) = objects(pod["containers"])
        self.assertEqual(worker["args"], ["--acquire"])
        self.assertNotIn("command", worker)
        self.assertNotIn("envFrom", worker)
        self.assertNotIn("ports", worker)
        self.assertEqual(
            {item["name"] for item in objects(worker["env"])},
            {"OTEL_EXPORTER_OTLP_ENDPOINT", "OTEL_EXPORTER_OTLP_PROTOCOL"},
        )
        self.assertEqual(
            worker["securityContext"],
            {
                "runAsNonRoot": True,
                "allowPrivilegeEscalation": False,
                "readOnlyRootFilesystem": True,
                "capabilities": {"drop": ["ALL"]},
            },
        )
        self.assertNotIn("initContainers", pod)
        security = mapping(pod["securityContext"])
        for field in ("runAsUser", "runAsGroup", "fsGroup"):
            self.assertEqual(security[field], 65532)
        credentials, scratch, runtime = objects(pod["volumes"])
        self.assertEqual(
            runtime,
            {
                "name": "runtime",
                "emptyDir": {"medium": "Memory", "sizeLimit": "4Mi"},
            },
        )
        self.assertEqual(
            scratch["emptyDir"], {"medium": "Memory", "sizeLimit": "32Mi"}
        )
        self.assertEqual(
            credentials["secret"],
            {
                "secretName": "north-v1",
                "defaultMode": 0o440,
                "items": [
                    {"key": field, "path": field}
                    for field in ("profile.json", "worker-key")
                ],
            },
        )
        profile, temporary, extraction = objects(worker["volumeMounts"])
        self.assertEqual(temporary, {"name": "scratch", "mountPath": "/tmp"})
        self.assertEqual(
            extraction, {"name": "runtime", "mountPath": "/run/intake-runtime"}
        )
        self.assertEqual(
            profile,
            {
                "name": "worker",
                "mountPath": "/run/acquisition",
                "readOnly": True,
            },
        )
        self.assertNotIn(
            "acquisition", (ROOT / "kustomization.yaml").read_text()
        )

    def test_gateway_generation(self) -> None:
        template = mapping(self.spec("Deployment", "gateway")["template"])
        pod = mapping(template["spec"])
        (volume,) = [
            entry
            for entry in objects(pod["volumes"])
            if entry["name"] == "acquisition"
        ]
        self.assertEqual(
            volume["secret"],
            {
                "secretName": "acquisition-policy-v1",
                "defaultMode": 0o440,
                "items": [
                    {"key": "policy.json", "path": "policy.json"},
                    {"key": "north", "path": "keys/north"},
                ],
            },
        )
        for container in objects(pod["containers"]):
            mounts = [
                mount
                for mount in objects(container["volumeMounts"])
                if mount["name"] == "acquisition"
            ]
            if container["name"] != "gateway":
                self.assertEqual(mounts, [])
                continue
            self.assertEqual(
                mounts,
                [
                    {
                        "name": "acquisition",
                        "mountPath": "/run/acquisition",
                        "readOnly": True,
                    }
                ],
            )
            self.assertIn(
                {
                    "name": "GALADRIL_ACQUISITION_POLICY_FILE",
                    "value": "/run/acquisition/policy.json",
                },
                objects(container["env"]),
            )

    def test_egress(self) -> None:
        control = self.spec("NetworkPolicy", WORKER)
        self.assertEqual(control["policyTypes"], ["Ingress", "Egress"])
        self.assertEqual(control.get("ingress", []), [])
        self.assertEqual(control["podSelector"], {})
        dns, gateway, collector, peer = objects(control["egress"])
        self.assertEqual(
            peer,
            {
                "ports": [{"port": 443, "protocol": "TCP"}],
                "to": [{"ipBlock": {"cidr": "192.0.2.17/32"}}],
            },
        )
        for rule, ns, label, name, ports in (
            (dns, "kube-system", "k8s-app", "kube-dns", ["UDP", "TCP"]),
            (
                gateway,
                "galadril",
                "gateway.networking.k8s.io/gateway-name",
                "acquisition",
                ["TCP"],
            ),
            (
                collector,
                "observability",
                "app.kubernetes.io/name",
                "otel-collector",
                ["TCP"],
            ),
        ):
            (target,) = objects(rule["to"])
            self.assertEqual(
                target,
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": ns}
                    },
                    "podSelector": {"matchLabels": {label: name}},
                },
            )
            port = {"galadril": 8443, "observability": 4317, "kube-system": 53}[
                ns
            ]
            self.assertEqual(
                rule["ports"], [{"protocol": p, "port": port} for p in ports]
            )

    def test_control_channel(self) -> None:
        metadata = mapping(self.resource("Gateway", "acquisition")["metadata"])
        self.assertEqual(
            mapping(metadata["annotations"])[
                "networking.istio.io/service-type"
            ],
            "ClusterIP",
        )
        policy = self.spec("NetworkPolicy", "acquisition-clients")
        (inbound,) = objects(policy["ingress"])
        self.assertEqual(inbound["ports"], [{"protocol": "TCP", "port": 8443}])
        self.assertEqual(
            inbound["from"],
            [
                {
                    "namespaceSelector": {
                        "matchLabels": {"kubernetes.io/metadata.name": WORKER}
                    },
                    "podSelector": {
                        "matchLabels": {"app.kubernetes.io/name": WORKER}
                    },
                }
            ],
        )
        gateway = self.spec("Gateway", "acquisition")
        (listener,) = objects(gateway["listeners"])
        self.assertEqual(listener["protocol"], "HTTPS")
        self.assertEqual(listener["port"], 8443)
        route = self.spec("HTTPRoute", "acquisition")
        self.assertEqual(route["parentRefs"], [{"name": "acquisition"}])
        (rule,) = objects(route["rules"])
        self.assertEqual(
            rule["matches"],
            [
                {"path": {"type": "Exact", "value": path}, "method": "POST"}
                for path in PATHS
            ],
        )
        self.assertEqual(
            rule["backendRefs"], [{"name": "gateway", "port": 8081}]
        )
        (allow,) = objects(
            self.spec("AuthorizationPolicy", "acquisition")["rules"]
        )
        self.assertEqual(
            allow["from"],
            [
                {
                    "source": {
                        "principals": [
                            "cluster.local/ns/galadril/sa/acquisition-istio"
                        ]
                    }
                }
            ],
        )
        self.assertEqual(
            allow["to"],
            [
                {
                    "operation": {
                        "paths": PATHS,
                        "ports": ["8081"],
                        "methods": ["POST"],
                    }
                }
            ],
        )
        for public in ("ingress.yaml", "security.yaml"):
            self.assertNotIn(
                "/internal/acquisition", (ROOT / public).read_text()
            )

    def test_public_envoy(self) -> None:
        for file in ("gateway.yaml", "local.yaml"):
            raw = (ROOT.parent / "envoy" / file).read_text()
            (document,) = documents(raw)
            listeners = objects_at(document, "static_resources", "listeners")
            (public,) = [item for item in listeners if item["name"] == "public"]
            (chain,) = objects(public["filter_chains"])
            (config,) = objects(chain["filters"])
            (host,) = objects_at(
                config, "typed_config", "route_config", "virtual_hosts"
            )
            routed: list[object] = []
            for rule in objects(host["routes"]):
                if (
                    mapping(rule.get("route", {})).get("cluster")
                    == "application"
                ):
                    match = mapping(rule["match"])
                    routed.append(match.get("path", match.get("prefix")))
            self.assertTrue(routed)
            for path in routed:
                self.assertIsInstance(path, str)
                self.assertFalse(
                    any(value.startswith(str(path)) for value in PATHS)
                )


if __name__ == "__main__":
    unittest.main()
