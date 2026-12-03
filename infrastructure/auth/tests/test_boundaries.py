"""Protects credential ownership and private authentication transport contracts."""

import unittest
from collections.abc import Iterable
from pathlib import Path
from typing import cast

import yaml

ROOT = Path(__file__).absolute().parents[3]


def _mapping(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise AssertionError("Expected a mapping in the Kubernetes fixture")
    fields = cast(dict[object, object], value)
    return {key: item for key, item in fields.items() if isinstance(key, str)}


def _items(value: object) -> list[object]:
    if not isinstance(value, list):
        raise AssertionError("Expected a list in the Kubernetes fixture")
    return cast(list[object], value)


def _documents(filename: str) -> Iterable[dict[str, object]]:
    content = (ROOT / "infrastructure/kubernetes" / filename).read_text()
    return map(_mapping, cast(Iterable[object], yaml.safe_load_all(content)))


class AuthenticationBoundaryTest(unittest.TestCase):
    def test_kubernetes_studio_receives_only_explicit_secret_keys(self) -> None:
        documents = _documents("auth.yaml")
        deployment = next(
            document
            for document in documents
            if document.get("kind") == "Deployment"
        )
        template = _mapping(_mapping(deployment["spec"])["template"])
        containers = _items(_mapping(template["spec"])["containers"])
        studio = next(
            container
            for container in map(_mapping, containers)
            if container["name"] == "studio"
        )
        self.assertNotIn("envFrom", studio)
        environment = {
            entry["name"]: entry
            for entry in map(_mapping, _items(studio["env"]))
        }
        self.assertNotIn("AUTH_DATABASE_URL", environment)
        self.assertNotIn("DATABASE_URL", environment)
        self.assertEqual(
            _mapping(environment["AUTH_GATEWAY_KEY"]["valueFrom"])[
                "secretKeyRef"
            ],
            {"name": "gateway-auth-client", "key": "AUTH_GATEWAY_KEY"},
        )
        self.assertEqual(
            environment["NUXT_AGGREGATE_METRICS_ENABLED"]["value"], "false"
        )

    def test_authentication_mesh_identity_can_call_only_the_private_graphql_operation(
        self,
    ) -> None:
        documents = _documents("security.yaml")
        policy = next(
            document
            for document in documents
            if _mapping(document["metadata"])["name"] == "api-requests"
        )
        rules = [
            rule
            for rule in map(_mapping, _items(_mapping(policy["spec"])["rules"]))
            if any(
                "cluster.local/ns/galadril/sa/auth"
                in _items(_mapping(source["source"]).get("principals", []))
                for source in map(_mapping, _items(rule.get("from", [])))
            )
        ]
        self.assertEqual(len(rules), 1)
        self.assertEqual(
            rules[0]["to"],
            [
                {
                    "operation": {
                        "methods": ["POST"],
                        "paths": ["/internal/auth/graphql"],
                        "ports": ["8081"],
                    }
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
