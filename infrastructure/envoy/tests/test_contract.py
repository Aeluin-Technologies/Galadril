"""Checks that proxy configuration cannot create an authentication bypass."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path

import yaml
from cryptography import x509
from pydantic import TypeAdapter

from infrastructure.dev.galadril_dev.identity import certificates

ROOT = Path(__file__).absolute().parents[1]
_MAPPING = TypeAdapter(dict[str, object])
_MAPPINGS = TypeAdapter(list[dict[str, object]])
_SEQUENCE = TypeAdapter(list[object])
_STRINGS = TypeAdapter(list[str])
_GATEWAY_REGISTRY_RPCS = {
    f"/galadril.registry.v1.Registry/{method}"
    for method in (
        "PutAnalyticArtifact",
        "GetAnalyticArtifact",
        "ListAnalyticArtifacts",
        "GetModelProfile",
        "GetSources",
        "ChangeSource",
        "PutModelProfile",
        "ResolveModel",
        "ListEmbeddingProfiles",
        "ListExecutableCapabilities",
        "ResolveExecutableCapability",
        "SetExecutableCapabilityActivation",
        "ImportPluginArchive",
    )
}


def mapping(value: object) -> dict[str, object]:
    """Require a configuration mapping with string keys."""
    return _MAPPING.validate_python(value, strict=True)


def mappings(value: object) -> list[dict[str, object]]:
    """Require a YAML sequence of configuration mappings."""
    return _MAPPINGS.validate_python(value, strict=True)


def load_yaml(path: Path) -> dict[str, object]:
    """Decode and validate the root of a single YAML document."""
    (document,) = load_yaml_documents(path)
    return document


def load_yaml_documents(path: Path) -> list[dict[str, object]]:
    """Decode and validate the roots of a multi-document YAML file."""
    documents: object = list[object](yaml.safe_load_all(path.read_text()))
    return mappings(documents)


def configuration_at(value: object, *path: str | int) -> object:
    """Read a required field, validating each container along its YAML path."""
    for key in path:
        if isinstance(key, int):
            value = _SEQUENCE.validate_python(value, strict=True)[key]
        else:
            value = mapping(value)[key]

    return value


def listener_rbac_policies(
    configuration: dict[str, object],
) -> Iterator[tuple[dict[str, object], dict[str, object]]]:
    """Yield policies with their listeners so callers can verify network scope."""
    resources = mapping(configuration["static_resources"])
    for listener in mappings(resources["listeners"]):
        for chain in mappings(listener.get("filter_chains", [])):
            for network_filter in mappings(chain["filters"]):
                manager = mapping(network_filter.get("typed_config", {}))
                for http_filter in mappings(manager.get("http_filters", [])):
                    config = mapping(http_filter.get("typed_config", {}))
                    rules = config.get("rules", {})
                    if not isinstance(rules, dict):
                        continue

                    # JWT filters also have rules, but store them as a sequence.
                    rule_mapping = _MAPPING.validate_python(rules, strict=True)
                    for policy in mapping(
                        rule_mapping.get("policies", {})
                    ).values():
                        yield listener, mapping(policy)


class TrustBoundaryTest(unittest.TestCase):
    def test_node_upstreams_retire_idle_connections_before_the_server(
        self,
    ) -> None:
        resources = mapping(load_yaml(ROOT / "local.yaml")["static_resources"])
        clusters = {
            cluster["name"]: cluster
            for cluster in mappings(resources["clusters"])
        }
        for name in ("studio", "polis"):
            with self.subTest(cluster=name):
                self.assertEqual(
                    configuration_at(
                        clusters[name],
                        "typed_extension_protocol_options",
                        "envoy.extensions.upstreams.http.v3.HttpProtocolOptions",
                        "common_http_protocol_options",
                        "idle_timeout",
                    ),
                    "4s",
                )

    def test_configuration_mapping_rejects_non_string_keys(self) -> None:
        with self.assertRaises(ValueError):
            mapping({1: "invalid key"})

    def test_local_gol_runtime_routes_are_exact_post_only(self) -> None:
        configuration = load_yaml(ROOT / "local.yaml")
        listener = next(
            item
            for item in mappings(
                configuration_at(configuration, "static_resources", "listeners")
            )
            if item["name"] == "egress_tools"
        )
        manager = configuration_at(
            listener["filter_chains"], 0, "filters", 0, "typed_config"
        )
        routes = configuration_at(
            manager, "route_config", "virtual_hosts", 0, "routes"
        )
        for path in ("/internal/gol/runtime", "/internal/gol/effect"):
            route = next(
                item
                for item in mappings(routes)
                if mapping(item["match"]).get("path") == path
            )
            self.assertEqual(
                configuration_at(route, "match", "headers"),
                [{"name": ":method", "string_match": {"exact": "POST"}}],
            )
            self.assertEqual(
                configuration_at(route, "route", "cluster"), "gateway_tools"
            )

    def test_only_gateway_can_resolve_gol_bindings(self) -> None:
        method = "/galadril.registry.v1.Registry/GetGolBinding"
        for filename in ("registry.yaml", "local.yaml"):
            config = load_yaml(ROOT / filename)
            grants: list[dict[str, object]] = []
            for listener, policy in listener_rbac_policies(config):
                if method not in json.dumps(policy):
                    continue

                if policy["principals"] == [{"any": True}]:
                    # Local workloads share a proxy namespace; Registry
                    # separately requires the Gateway-only credential.
                    self.assertEqual(filename, "local.yaml")
                    self.assertEqual(
                        configuration_at(
                            listener, "address", "socket_address", "address"
                        ),
                        "127.0.0.1",
                    )
                else:
                    grants.append(policy)

            self.assertTrue(grants, filename)
            self.assertTrue(
                all(
                    "spiffe://galadril/gateway"
                    in json.dumps(policy["principals"])
                    for policy in grants
                )
            )
            self.assertTrue(
                all(
                    "spiffe://galadril/vision"
                    not in json.dumps(policy["principals"])
                    for policy in grants
                )
            )
            self.assertNotIn("GetOntologySlice", (ROOT / filename).read_text())

    def test_privileged_registry_routes_are_exact_and_gateway_scoped(
        self,
    ) -> None:
        gateway: list[dict[str, object]] = [
            {
                "authenticated": {
                    "principal_name": {"exact": "spiffe://galadril/gateway"}
                }
            }
        ]
        for filename, authenticated_listener in (
            ("local.yaml", "registry_tls"),
            ("registry.yaml", "internal"),
        ):
            with self.subTest(configuration=filename):
                expected: dict[str, list[dict[str, object]]] = {
                    authenticated_listener: gateway,
                }
                if filename == "local.yaml":
                    expected["local_registry"] = [{"any": True}]
                seen: set[str] = set()
                for listener, policy in listener_rbac_policies(
                    load_yaml(ROOT / filename)
                ):
                    name = str(listener["name"])
                    if (
                        name not in expected
                        and "/galadril.registry.v1.Registry/"
                        not in json.dumps(policy)
                    ):
                        continue
                    (permission,) = mappings(policy["permissions"])
                    guards = mappings(
                        configuration_at(permission, "and_rules", "rules")
                    )
                    paths = {
                        configuration_at(rule, "url_path", "path", "exact")
                        for guard in guards
                        if "or_rules" in guard
                        for rule in mappings(
                            configuration_at(guard, "or_rules", "rules")
                        )
                    }
                    if not _GATEWAY_REGISTRY_RPCS.intersection(paths):
                        continue
                    self.assertNotIn(name, seen)
                    self.assertEqual(policy["principals"], expected.get(name))
                    self.assertCountEqual(
                        guards,
                        [
                            {
                                "header": {
                                    "name": ":method",
                                    "string_match": {"exact": "POST"},
                                }
                            },
                            next(
                                guard for guard in guards if "or_rules" in guard
                            ),
                        ],
                    )
                    if name == "local_registry":
                        self.assertEqual(
                            configuration_at(
                                listener, "address", "socket_address"
                            ),
                            {"address": "127.0.0.1", "port_value": 50054},
                        )
                    self.assertLessEqual(_GATEWAY_REGISTRY_RPCS, paths)
                    seen.add(name)
                self.assertEqual(seen, set(expected))

    def test_only_ambient_gateway_can_call_privileged_registry_rpcs(
        self,
    ) -> None:
        grants: list[set[str]] = []
        for document in load_yaml_documents(
            ROOT.parent / "kubernetes/security.yaml"
        ):
            if document["kind"] != "AuthorizationPolicy":
                continue
            for rule in mappings(mapping(document["spec"]).get("rules", [])):
                for target in mappings(rule.get("to", [])):
                    operation = mapping(target["operation"])
                    paths = _STRINGS.validate_python(
                        operation.get("paths", []), strict=True
                    )
                    if "50053" in _STRINGS.validate_python(
                        operation.get("ports", []), strict=True
                    ):
                        self.assertTrue(paths)
                        self.assertTrue(
                            all(
                                "*" not in path and "{" not in path
                                for path in paths
                            )
                        )
                    if not _GATEWAY_REGISTRY_RPCS.intersection(paths):
                        continue
                    self.assertEqual(
                        mapping(document["metadata"])["name"], "api-requests"
                    )
                    self.assertEqual(
                        rule["from"],
                        [
                            {
                                "source": {
                                    "principals": [
                                        "cluster.local/ns/galadril/sa/gateway"
                                    ]
                                }
                            }
                        ],
                    )
                    self.assertEqual(operation["methods"], ["POST"])
                    self.assertEqual(operation["ports"], ["50053"])
                    grants.append(_GATEWAY_REGISTRY_RPCS.intersection(paths))
        self.assertEqual(grants, [_GATEWAY_REGISTRY_RPCS])

    def test_workspace_oauth_cannot_authenticate_graphql_or_the_native_grant_route(
        self,
    ) -> None:
        configuration = load_yaml(ROOT / "local.yaml")
        listeners = configuration_at(
            configuration, "static_resources", "listeners"
        )
        manager = configuration_at(
            next(
                item
                for item in mappings(listeners)
                if item["name"] == "egress_tools"
            ),
            "filter_chains",
            0,
            "filters",
            0,
            "typed_config",
        )
        filters = configuration_at(manager, "http_filters")
        auth = next(
            item["typed_config"]
            for item in mappings(filters)
            if item["name"] == "envoy.filters.http.jwt_authn"
        )
        self.assertEqual(
            configuration_at(auth, "providers", "workspace", "audiences"),
            [
                "https://mcp.gravitalia.com/",
                "https://mcp.gravitalia.com/workspace/mcp",
            ],
        )
        self.assertEqual(
            configuration_at(auth, "rules"),
            [
                {
                    "match": {"path": "/internal/mcp/tools"},
                    "requires": {"provider_name": "workspace"},
                }
            ],
        )
        mutations = mappings(
            configuration_at(
                filters, 0, "typed_config", "mutations", "request_mutations"
            )
        )
        self.assertIn({"remove": "x-galadril-mcp-scopes"}, mutations)
        self.assertIn({"remove": "x-galadril-mcp-client"}, mutations)
        routes = configuration_at(
            manager, "route_config", "virtual_hosts", 0, "routes"
        )
        for path in ("/internal/mcp/tools", "/internal/mcp/delegated"):
            self.assertTrue(
                any(
                    mapping(item["match"]).get("path") == path
                    for item in mappings(routes)
                )
            )

    def test_tenant_discovery_is_reserved_to_pipeline_workloads(self) -> None:
        method = "/galadril.registry.v1.Registry/ListTenants"
        for filename in ("registry.yaml", "local.yaml"):
            config = load_yaml(ROOT / filename)
            grants = [
                policy
                for _, policy in listener_rbac_policies(config)
                if method in json.dumps(policy)
            ]
            self.assertEqual(len(grants), 1, filename)
            self.assertEqual(
                grants[0]["principals"],
                [
                    {
                        "authenticated": {
                            "principal_name": {
                                "exact": "spiffe://galadril/" + caller
                            }
                        }
                    }
                    for caller in ("intake", "vision")
                ],
            )
        root = ROOT.parent / "kubernetes"
        policies = load_yaml_documents(root / "security.yaml")
        grants = [
            rule
            for policy in policies
            for rule in mappings(
                mapping(policy.get("spec", {})).get("rules", [])
            )
            if method in json.dumps(rule)
        ]
        self.assertEqual(len(grants), 1)
        self.assertEqual(
            grants[0]["from"],
            [
                {
                    "source": {
                        "principals": [
                            "cluster.local/ns/galadril/sa/" + caller
                            for caller in ("intake", "vision")
                        ]
                    }
                }
            ],
        )

    def test_tool_proxy_outlives_the_library_tool_budget(self) -> None:
        for filename in ("local.yaml", "scribe.yaml", "gateway.yaml"):
            config = load_yaml(ROOT / filename)
            matches = 0
            for listener in mappings(
                configuration_at(config, "static_resources", "listeners")
            ):
                for chain in mappings(listener["filter_chains"]):
                    for item in mappings(chain["filters"]):
                        manager = item.get("typed_config", {})
                        for host in mappings(
                            mapping(
                                mapping(manager).get("route_config", {})
                            ).get("virtual_hosts", [])
                        ):
                            for route in mappings(host["routes"]):
                                if (
                                    mapping(route["match"]).get("path")
                                    == "/internal/chat/tools"
                                ):
                                    self.assertEqual(
                                        configuration_at(
                                            route, "route", "timeout"
                                        ),
                                        "120s",
                                    )
                                    matches += 1
            self.assertEqual(matches, 1, filename)

    def test_structured_generation_is_restricted_to_vision(self) -> None:
        config = load_yaml(ROOT / "scribe.yaml")
        listener = next(
            item
            for item in mappings(
                configuration_at(config, "static_resources", "listeners")
            )
            if item["name"] == "internal"
        )
        manager = configuration_at(
            listener["filter_chains"], 0, "filters", 0, "typed_config"
        )
        rbac = next(
            item
            for item in mappings(configuration_at(manager, "http_filters"))
            if item["name"] == "envoy.filters.http.rbac"
        )
        policy = configuration_at(
            rbac, "typed_config", "rules", "policies", "pipeline_generation"
        )
        self.assertEqual(
            configuration_at(policy, "principals"),
            [
                {
                    "authenticated": {
                        "principal_name": {"exact": "spiffe://galadril/vision"}
                    }
                }
            ],
        )
        self.assertEqual(
            configuration_at(policy, "permissions"),
            [
                {
                    "and_rules": {
                        "rules": [
                            {
                                "header": {
                                    "name": ":method",
                                    "string_match": {"exact": "POST"},
                                }
                            },
                            {
                                "url_path": {
                                    "path": {"exact": "/pipeline/generate"}
                                }
                            },
                        ]
                    }
                }
            ],
        )

    def test_utils_email_routes_remain_private_and_identity_scoped(
        self,
    ) -> None:
        config = load_yaml(ROOT / "scribe.yaml")
        listener = next(
            item
            for item in mappings(
                configuration_at(config, "static_resources", "listeners")
            )
            if item["name"] == "internal"
        )
        manager = configuration_at(
            listener["filter_chains"], 0, "filters", 0, "typed_config"
        )
        rbac = next(
            item
            for item in mappings(configuration_at(manager, "http_filters"))
            if item["name"] == "envoy.filters.http.rbac"
        )
        matches = [
            policy
            for policy in mapping(
                configuration_at(rbac, "typed_config", "rules", "policies")
            ).values()
            if "/internal/extensions/v1/parse" in json.dumps(policy)
        ]
        self.assertEqual(len(matches), 1)
        self.assertEqual(
            configuration_at(matches, 0, "principals"),
            [
                {
                    "authenticated": {
                        "principal_name": {
                            "exact": "spiffe://galadril/extension-bridge"
                        }
                    }
                }
            ],
        )
        local = load_yaml(ROOT / "local.yaml")
        public = next(
            item
            for item in mappings(
                configuration_at(local, "static_resources", "listeners")
            )
            if item["name"] == "public"
        )
        self.assertNotIn(
            "/internal/extensions/v1/authorize", json.dumps(public)
        )
        self.assertNotIn("/utils/draft", json.dumps(public))
        self.assertNotIn("/internal/extensions/v1/parse", json.dumps(public))
        self.assertIn("/internal/extensions/v1/parse", json.dumps(matches[0]))
        for name in ("local.yaml", "gateway.yaml", "scribe.yaml"):
            self.assertIn(
                "/internal/extensions/v1/parse", (ROOT / name).read_text()
            )

    def test_only_the_private_extension_identity_routes_credentials(
        self,
    ) -> None:
        path = "/internal/extensions/v1/credential"
        gateway = load_yaml(ROOT / "gateway.yaml")
        policies = [
            (listener["name"], policy["principals"])
            for listener, policy in listener_rbac_policies(gateway)
            if path in json.dumps(policy)
        ]
        self.assertEqual(
            policies,
            [
                (
                    "internal",
                    [
                        {
                            "authenticated": {
                                "principal_name": {
                                    "exact": "spiffe://galadril/extension-bridge"
                                }
                            }
                        }
                    ],
                )
            ],
        )
        for config, name in (
            (gateway, "internal"),
            (load_yaml(ROOT / "local.yaml"), "egress_tools"),
        ):
            listeners = mappings(
                configuration_at(config, "static_resources", "listeners")
            )
            self.assertEqual(
                [
                    item["name"]
                    for item in listeners
                    if path in json.dumps(item)
                ],
                [name],
            )

    def test_pipeline_validation_is_a_gateway_only_private_operation(
        self,
    ) -> None:
        for name in ("gateway.yaml", "local.yaml", "scribe.yaml"):
            self.assertIn("/pipeline/validate", (ROOT / name).read_text())
        config = load_yaml(ROOT / "scribe.yaml")
        internal = next(
            item
            for item in mappings(
                configuration_at(config, "static_resources", "listeners")
            )
            if item["name"] == "internal"
        )
        manager = configuration_at(
            internal["filter_chains"], 0, "filters", 0, "typed_config"
        )
        rbac = next(
            item
            for item in mappings(configuration_at(manager, "http_filters"))
            if item["name"] == "envoy.filters.http.rbac"
        )
        matching = [
            policy
            for policy in mapping(
                configuration_at(rbac, "typed_config", "rules", "policies")
            ).values()
            if "/pipeline/validate" in json.dumps(policy)
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(
            configuration_at(matching, 0, "principals"),
            [
                {
                    "authenticated": {
                        "principal_name": {"exact": "spiffe://galadril/gateway"}
                    }
                }
            ],
        )

    def test_native_routing_is_a_vision_only_private_operation(self) -> None:
        self._assert_vision_operation("pipeline_routing", "/pipeline/route")

    def test_entity_indexing_is_a_vision_only_private_operation(self) -> None:
        self._assert_vision_operation("pipeline_embedding", "/pipeline/embed")

    def _assert_vision_operation(self, name: str, path: str) -> None:
        config = load_yaml(ROOT / "scribe.yaml")
        internal = next(
            item
            for item in mappings(
                configuration_at(config, "static_resources", "listeners")
            )
            if item["name"] == "internal"
        )
        manager = configuration_at(
            internal["filter_chains"], 0, "filters", 0, "typed_config"
        )
        rbac = next(
            item
            for item in mappings(configuration_at(manager, "http_filters"))
            if item["name"] == "envoy.filters.http.rbac"
        )
        policy = configuration_at(
            rbac, "typed_config", "rules", "policies", name
        )
        self.assertEqual(
            configuration_at(policy, "principals"),
            [
                {
                    "authenticated": {
                        "principal_name": {"exact": "spiffe://galadril/vision"}
                    }
                }
            ],
        )
        self.assertEqual(
            configuration_at(policy, "permissions"),
            [
                {
                    "and_rules": {
                        "rules": [
                            {
                                "header": {
                                    "name": ":method",
                                    "string_match": {"exact": "POST"},
                                }
                            },
                            {"url_path": {"path": {"exact": path}}},
                        ]
                    }
                }
            ],
        )
        worker = load_yaml(ROOT / "egress.yaml")
        listener = next(
            item
            for item in mappings(
                configuration_at(worker, "static_resources", "listeners")
            )
            if item["name"] == "egress_scribe"
        )
        self.assertEqual(
            configuration_at(listener, "address", "socket_address"),
            {"address": "127.0.0.1", "port_value": 8092},
        )
        routes = mappings(
            configuration_at(
                listener,
                "filter_chains",
                0,
                "filters",
                0,
                "typed_config",
                "route_config",
                "virtual_hosts",
                0,
                "routes",
            )
        )
        self.assertIn(
            {
                "path": path,
                "headers": [
                    {"name": ":method", "string_match": {"exact": "POST"}}
                ],
            },
            [route["match"] for route in routes],
        )
        self.assertNotIn(path, (ROOT / "gateway.yaml").read_text())
        policies = load_yaml_documents(ROOT.parent / "kubernetes/security.yaml")
        rules = [
            rule
            for item in policies
            if item["kind"] == "AuthorizationPolicy"
            for rule in mappings(mapping(item["spec"]).get("rules", []))
            if any(
                path
                in _STRINGS.validate_python(
                    mapping(target.get("operation", {})).get("paths", []),
                    strict=True,
                )
                for target in mappings(rule.get("to", []))
            )
        ]
        self.assertEqual(len(rules), 1)
        self.assertEqual(
            configuration_at(rules, 0, "from"),
            [
                {
                    "source": {
                        "principals": ["cluster.local/ns/galadril/sa/vision"]
                    }
                }
            ],
        )
        self.assertEqual(
            configuration_at(rules, 0, "to"),
            [
                {
                    "operation": {
                        "methods": ["POST"],
                        "paths": [path],
                        "ports": ["8091"],
                    }
                }
            ],
        )

    def test_human_answers_and_capability_discovery_cross_every_private_proxy(
        self,
    ) -> None:
        answer = "/generations/" + "a" * 32 + "/answers"
        for name in ("local", "gateway", "scribe"):
            content = (ROOT / f"{name}.yaml").read_text()
            expressions = [
                match[1] for match in re.finditer(r"regex: '([^']+)'", content)
            ]
            self.assertTrue(
                any(re.fullmatch(pattern, answer) for pattern in expressions),
                name,
            )
            self.assertFalse(
                any(
                    re.fullmatch(
                        pattern, "/generations/not-a-generation/answers"
                    )
                    for pattern in expressions
                ),
                name,
            )
            for path in (
                "/capabilities",
                "/pipeline-capabilities",
                "/teams",
                "/plugin-ontologies",
            ):
                self.assertIn("path: " + path, content, name)
        scribe = (ROOT / "scribe.yaml").read_text()
        self.assertIn("spiffe://galadril/gateway", scribe)
        self.assertIn("exact: /capabilities", scribe)
        self.assertIn("exact: /pipeline-capabilities", scribe)
        self.assertIn(
            "^/documents/(?:parse|embed|extract|recognize|rank|redact)$", scribe
        )
        self.assertIn("exact: /teams", scribe)
        ambient = (ROOT.parent / "kubernetes/security.yaml").read_text()
        self.assertIn("- /documents/redact", ambient)
        self.assertIn("- /generations/{*}/answers", ambient)
        self.assertIn("- /openai/accounts", ambient)
        for name in ("scribe", "gateway", "local"):
            self.assertIn(
                "path: /openai/accounts", (ROOT / f"{name}.yaml").read_text()
            )

    def test_scribe_detached_routes_keep_gateway_workload_identity(
        self,
    ) -> None:
        scribe = (ROOT / "scribe.yaml").read_text()
        self.assertIn("path: /generations", scribe)
        self.assertIn("spiffe://galadril/gateway", scribe)
        self.assertIn("^/generations/[a-f0-9]{32}/(?:cancel|answers)$", scribe)

    def test_vault_keeps_owner_jwt_and_browser_origin(self) -> None:
        for name in ("local", "gateway"):
            public = next(
                item
                for item in mappings(
                    configuration_at(
                        load_yaml(ROOT / f"{name}.yaml"),
                        "static_resources",
                        "listeners",
                    )
                )
                if item["name"] == "public"
            )
            manager = configuration_at(
                public, "filter_chains", 0, "filters", 0, "typed_config"
            )
            routes = mappings(
                configuration_at(
                    manager, "route_config", "virtual_hosts", 0, "routes"
                )
            )
            vault = [
                route
                for route in routes
                if mapping(route["match"]).get("path") == "/plugin-vault/v1"
            ]
            self.assertEqual(len(vault), 1)
            self.assertEqual(
                configuration_at(
                    vault[0], "match", "headers", 0, "string_match", "exact"
                ),
                "POST",
            )
            self.assertEqual(
                configuration_at(vault[0], "route", "cluster"), "application"
            )
            self.assertIn("envoy.filters.http.jwt_authn", json.dumps(manager))
        ingress = (ROOT.parent / "kubernetes/ingress.yaml").read_text()
        self.assertIn(
            'path == "/plugin-vault/v1" or headers:get(":method") == "PUT"',
            ingress,
        )
        local = (ROOT / "local.yaml").read_text()
        self.assertIn('or path:match("^/plugin%-vault/v1") then', local)
        self.assertIn(
            "match: {path: /plugin-vault/v1}\n                requires: {provider_name: identity}",
            local,
        )

    def test_model_credentials_are_post_only_and_isolated_from_internal_calls(
        self,
    ) -> None:
        for name in ("local", "gateway"):
            config = load_yaml(ROOT / f"{name}.yaml")
            public = next(
                item
                for item in mappings(
                    configuration_at(config, "static_resources", "listeners")
                )
                if item["name"] == "public"
            )
            manager = configuration_at(
                public, "filter_chains", 0, "filters", 0, "typed_config"
            )
            routes = mappings(
                configuration_at(
                    manager, "route_config", "virtual_hosts", 0, "routes"
                )
            )
            (credential,) = [
                route
                for route in routes
                if mapping(route["match"]).get("path")
                == "/model-credentials/v1"
            ]
            self.assertEqual(
                configuration_at(
                    credential, "match", "headers", 0, "string_match", "exact"
                ),
                "POST",
            )
            self.assertEqual(
                configuration_at(credential, "route", "cluster"), "application"
            )
            self.assertEqual(
                configuration_at(
                    credential, "tracing", "overall_sampling", "numerator"
                ),
                0,
            )
            self.assertNotIn("/internal/models/", json.dumps(routes))
        for path in [
            ROOT / "local.yaml",
            ROOT.parent / "kubernetes/ingress.yaml",
        ]:
            source = path.read_text()
            self.assertIn('path == "/model-credentials/v1"', source)
            self.assertIn("/model-credentials/v1", source)

    def test_pengolo_browser_files_are_authenticated_on_every_public_route(
        self,
    ) -> None:
        for name in ("local", "gateway"):
            config = load_yaml(ROOT / f"{name}.yaml")
            public = next(
                item
                for item in mappings(
                    configuration_at(config, "static_resources", "listeners")
                )
                if item["name"] == "public"
            )
            manager = configuration_at(
                public, "filter_chains", 0, "filters", 0, "typed_config"
            )
            routes = configuration_at(
                manager, "route_config", "virtual_hosts", 0, "routes"
            )
            self.assertTrue(
                any(
                    mapping(route["match"]).get("prefix") == "/pengolo/files/"
                    and configuration_at(route, "route", "cluster")
                    == "application"
                    for route in mappings(routes)
                )
            )
            self.assertIn("envoy.filters.http.jwt_authn", json.dumps(manager))
        ingress = (ROOT.parent / "kubernetes/ingress.yaml").read_text()
        self.assertIn("value: /pengolo/files", ingress)
        self.assertIn("notPaths: [/pengolo/files/*]", ingress)

    def test_detached_generation_routes_remain_private_and_workload_bound(
        self,
    ) -> None:
        gateway = (ROOT / "gateway.yaml").read_text()
        self.assertIn("path: /internal/chat/events", gateway)
        self.assertIn("exact: /internal/chat/events", gateway)
        for name in ("local", "gateway", "scribe"):
            config = (ROOT / f"{name}.yaml").read_text()
            callback = config.split("path: /internal/chat/events", 1)[1]
            self.assertEqual(callback.split("timeout:", 1)[1].split()[0], "35s")
        for name in ("local", "gateway"):
            self.assertIn(
                "path: /generations", (ROOT / f"{name}.yaml").read_text()
            )
        ambient = (ROOT.parent / "kubernetes/security.yaml").read_text()
        self.assertIn("- /internal/chat/events", ambient)
        self.assertIn("- /generations", ambient)

    def test_ambient_catalog_keeps_gateway_identity_and_exact_method(
        self,
    ) -> None:
        policies = load_yaml_documents(ROOT.parent / "kubernetes/security.yaml")
        operations = [
            (rule["from"], target["operation"])
            for policy in policies
            if configuration_at(policy, "kind") == "AuthorizationPolicy"
            for rule in mappings(
                mapping(configuration_at(policy, "spec")).get("rules", [])
            )
            for target in mappings(rule.get("to", []))
            if "/models"
            in _STRINGS.validate_python(
                mapping(target.get("operation", {})).get("paths", []),
                strict=True,
            )
        ]
        self.assertEqual(len(operations), 1)
        sources, operation = operations[0]
        self.assertEqual(
            sources,
            [
                {
                    "source": {
                        "principals": ["cluster.local/ns/galadril/sa/gateway"]
                    }
                }
            ],
        )
        self.assertEqual(
            operation,
            {
                "methods": ["GET"],
                "paths": [
                    "/models",
                    "/capabilities",
                    "/pipeline-capabilities",
                    "/document-templates",
                    "/plugin-ontologies",
                    "/teams",
                ],
                "ports": ["8091"],
            },
        )

    def test_model_catalog_is_routed_only_on_the_private_scribe_path(
        self,
    ) -> None:
        for name, listener_name in (
            ("local", "egress_scribe"),
            ("gateway", "egress_scribe"),
            ("scribe", "internal"),
        ):
            config = load_yaml(ROOT / f"{name}.yaml")
            listeners = mapping(config["static_resources"])["listeners"]
            listener = next(
                item
                for item in mappings(listeners)
                if item["name"] == listener_name
            )
            manager = configuration_at(
                listener["filter_chains"], 0, "filters", 0, "typed_config"
            )
            routes = configuration_at(
                manager, "route_config", "virtual_hosts", 0, "routes"
            )
            self.assertIn(
                "/models",
                [
                    mapping(route["match"]).get("path")
                    for route in mappings(routes)
                ],
            )
            if name == "scribe":
                rbac = next(
                    item
                    for item in mappings(
                        configuration_at(manager, "http_filters")
                    )
                    if item["name"] == "envoy.filters.http.rbac"
                )
                policies = configuration_at(
                    rbac, "typed_config", "rules", "policies"
                )
                catalog = configuration_at(policies, "models")
                self.assertIn(
                    "spiffe://galadril/gateway",
                    json.dumps(configuration_at(catalog, "principals")),
                )
                self.assertIn(
                    '"exact": "GET"',
                    json.dumps(configuration_at(catalog, "permissions")),
                )
                self.assertIn(
                    '"exact": "/models"',
                    json.dumps(configuration_at(catalog, "permissions")),
                )

    def test_development_certificates_can_be_renewed_without_replacing_identity_keys(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "identity"
            certificates(directory)
            keys = {
                path.relative_to(directory): path.read_bytes()
                for path in directory.rglob("*key.pem")
            }
            certificates(directory)
            certificates(directory, renew=True)
            self.assertEqual(
                keys,
                {
                    path.relative_to(directory): path.read_bytes()
                    for path in directory.rglob("*key.pem")
                },
            )
            ca = x509.load_pem_x509_certificate(
                (directory / "ca.pem").read_bytes()
            )
            for workload in (
                "gateway",
                "registry",
                "intake",
                "vision",
                "scribe",
                "hydra",
                "document-compiler",
            ):
                leaf = x509.load_pem_x509_certificate(
                    (directory / workload / "cert.pem").read_bytes()
                )
                leaf.verify_directly_issued_by(ca)
                algorithm = leaf.signature_hash_algorithm
                assert algorithm is not None
                self.assertEqual(algorithm.name, "sha256")
            algorithm = ca.signature_hash_algorithm
            assert algorithm is not None
            self.assertEqual(algorithm.name, "sha256")

    def test_mfa_claim_headers_cannot_be_supplied_by_callers(self) -> None:
        for name in (
            "local.yaml",
            "gateway.yaml",
            "registry.yaml",
            "scribe.yaml",
        ):
            source = (ROOT / name).read_text()
            for header in ("x-galadril-acr", "x-galadril-mfa-generation"):
                self.assertIn(f"remove: {header}", source, name)

    def test_kubernetes_sso_telemetry_does_not_retain_login_payloads(
        self,
    ) -> None:
        documents = load_yaml_documents(ROOT.parent / "kubernetes/auth.yaml")
        deployment = next(
            item for item in documents if item["kind"] == "Deployment"
        )
        containers = configuration_at(
            deployment, "spec", "template", "spec", "containers"
        )
        hydra = next(
            item for item in mappings(containers) if item["name"] == "hydra"
        )
        environment = {
            item["name"]: item["value"] for item in mappings(hydra["env"])
        }
        self.assertEqual(
            mapping(environment).get("TRACING_PROVIDERS_OTLP_SERVER_URL"),
            "otel-collector.observability.svc.cluster.local:4318",
        )
        self.assertEqual(
            mapping(environment).get("TRACING_PROVIDERS_OTLP_INSECURE"), "true"
        )
        polis = next(
            item for item in mappings(containers) if item["name"] == "polis"
        )
        environment = {
            item["name"]: item["value"] for item in mappings(polis["env"])
        }
        self.assertEqual(mapping(environment).get("SSO_TRACES_DISABLE"), "true")

    def test_browser_graphql_stays_on_the_cookie_origin(self) -> None:
        config = (
            ROOT.parents[1] / "front/dashboard/apollo/default.ts"
        ).read_text()
        self.assertIn('httpEndpoint: "/graphql"', config)
        self.assertIn('wsEndpoint: "/graphql"', config)
        self.assertNotIn('tokenName: "token"', config)

    def test_local_registry_rechecks_cold_unhealthy_backend(self) -> None:
        resources = mapping(load_yaml(ROOT / "local.yaml")["static_resources"])
        registry = next(
            item
            for item in mappings(resources["clusters"])
            if item["name"] == "registry"
        )
        health = mapping(configuration_at(registry, "health_checks", 0))
        self.assertEqual(health["no_traffic_interval"], "3s")
        self.assertEqual(health["no_traffic_healthy_interval"], "60s")
        self.assertEqual(health["grpc_health_check"], {})
        self.assertEqual(
            configuration_at(
                registry, "common_lb_config", "healthy_panic_threshold", "value"
            ),
            0,
        )

    def test_private_gateway_recovers_before_first_worker_admission(
        self,
    ) -> None:
        """A cold worker has no earlier traffic to wake its health checks."""
        resources = mapping(load_yaml(ROOT / "local.yaml")["static_resources"])
        private = next(
            item
            for item in mappings(resources["clusters"])
            if item["name"] == "gateway_tools"
        )
        health = mapping(configuration_at(private, "health_checks", 0))
        self.assertEqual(health["no_traffic_interval"], "3s")
        self.assertEqual(health["no_traffic_healthy_interval"], "60s")
        self.assertEqual(health["http_health_check"], {"path": "/healthz"})
        self.assertEqual(
            configuration_at(
                private, "common_lb_config", "healthy_panic_threshold", "value"
            ),
            0,
        )

    def test_sso_jwks_are_fetched_from_a_pinned_tls_upstream(self) -> None:
        config = load_yaml(ROOT / "local.yaml")
        resources = mapping(config["static_resources"])
        listeners = mappings(resources["listeners"])
        public = configuration_at(
            listeners, 0, "filter_chains", 0, "filters", 0, "typed_config"
        )
        filters = mappings(mapping(public)["http_filters"])
        jwt = next(
            item
            for item in filters
            if item["name"] == "envoy.filters.http.jwt_authn"
        )
        identity = mapping(
            mapping(mapping(jwt["typed_config"])["providers"])["identity"]
        )
        self.assertNotIn("local_jwks", identity)
        remote = mapping(identity["remote_jwks"])
        self.assertNotIn("async_fetch", remote)
        self.assertEqual(mapping(remote["http_uri"])["cluster"], "hydra")
        self.assertEqual(identity["from_cookies"], ["__Host-galadril-token"])
        clusters = mappings(resources["clusters"])
        application = next(
            item for item in clusters if item["name"] == "application"
        )
        self.assertEqual(
            configuration_at(
                application, "health_checks", 0, "no_traffic_interval"
            ),
            "3s",
        )
        hydra = next(item for item in clusters if item["name"] == "hydra")
        tls = mapping(mapping(hydra["transport_socket"])["typed_config"])
        self.assertEqual(tls["sni"], "hydra-proxy")
        self.assertIn(
            "trusted_ca",
            mapping(mapping(tls["common_tls_context"])["validation_context"]),
        )

    def test_vault_synchronizes_only_workload_secrets_and_restarts_consumers(
        self,
    ) -> None:
        root = ROOT.parent / "kubernetes/vault"
        documents = load_yaml_documents(root / "secrets.yaml")
        secrets = {
            mapping(mapping(item["spec"])["destination"])["name"]: mapping(
                item["spec"]
            )
            for item in documents
            if item["kind"] == "VaultStaticSecret"
        }
        vision_consumers = {
            "vision-local-scientific": "vision-worker",
            "vision-local-worker": "vision-worker",
            "vision-runtime": "vision-worker",
            "vision-authz-relay": "vision-authz-relay",
        }
        self.assertEqual(
            set(secrets),
            {
                "gateway-connectors",
                "registry-connectors",
                "intake-connectors",
                "gateway-runtime",
                "registry-runtime",
                "scribe-runtime",
                "spicedb-bootstrap",
                *vision_consumers,
            },
        )
        for secret, deployment in vision_consumers.items():
            with self.subTest(secret=secret, deployment=deployment):
                self.assertEqual(
                    secrets[secret]["rolloutRestartTargets"],
                    [{"kind": "Deployment", "name": deployment}],
                )

        for name, spec in secrets.items():
            with self.subTest(secret=name):
                self.assertEqual(spec["vaultAuthRef"], "galadril")
                self.assertEqual(spec["type"], "kv-v2")
                self.assertEqual(spec["path"], f"galadril/{name}")
                self.assertTrue(spec["rolloutRestartTargets"])
                destination = mapping(spec["destination"])
                self.assertTrue(
                    mapping(destination["transformation"])["excludeRaw"]
                )

    def test_vault_provisions_ingress_tls_with_kubernetes_authentication(
        self,
    ) -> None:
        root = ROOT.parent / "kubernetes/vault"
        documents = load_yaml_documents(root / "secrets.yaml")
        authentication = next(
            item for item in documents if item["kind"] == "VaultAuth"
        )
        spec = mapping(authentication["spec"])
        self.assertEqual(spec["method"], "kubernetes")
        kubernetes = mapping(spec["kubernetes"])
        self.assertEqual(kubernetes["serviceAccount"], "vault-secrets")
        self.assertEqual(kubernetes["audiences"], ["vault"])
        connection = next(
            item for item in documents if item["kind"] == "VaultConnection"
        )
        self.assertTrue(
            str(mapping(connection["spec"])["address"]).startswith("https://")
        )
        self.assertFalse(mapping(connection["spec"])["skipTLSVerify"])
        certificate = next(
            item for item in documents if item["kind"] == "VaultPKISecret"
        )
        spec = mapping(certificate["spec"])
        self.assertEqual(spec["vaultAuthRef"], "galadril")
        self.assertIn("expiryOffset", spec)
        destination = mapping(spec["destination"])
        self.assertEqual(destination["name"], "galadril-public-tls")
        self.assertEqual(destination["type"], "kubernetes.io/tls")
        self.assertTrue(destination["create"])

    def test_local_proxy_keeps_internal_listeners_on_shared_loopback(
        self,
    ) -> None:
        config = load_yaml(ROOT / "local.yaml")
        listeners = mappings(mapping(config["static_resources"])["listeners"])
        ports = {
            str(item["name"]): mapping(
                mapping(item["address"])["socket_address"]
            )
            for item in listeners
        }
        self.assertEqual(ports["public"]["port_value"], 8080)
        for name, port in (
            ("local_registry", 50054),
            ("egress_scribe", 8092),
            ("egress_tools", 8082),
        ):
            self.assertEqual(
                ports[name], {"address": "127.0.0.1", "port_value": port}
            )
        clusters = mappings(mapping(config["static_resources"])["clusters"])
        for cluster in clusters:
            if cluster["name"] != "hydra":
                self.assertNotIn("transport_socket", cluster)

    def test_kubernetes_uses_ambient_and_shared_waypoint(self) -> None:
        root = ROOT.parent / "kubernetes"
        namespace = load_yaml(root / "namespace.yaml")
        self.assertEqual(
            mapping(mapping(namespace["metadata"])["labels"])[
                "istio.io/dataplane-mode"
            ],
            "ambient",
        )
        for name in ("gateway", "registry", "intake", "vision", "scribe"):
            documents = load_yaml_documents(root / f"{name}.yaml")
            deployment = next(
                item for item in documents if item["kind"] == "Deployment"
            )
            pod = mapping(
                mapping(mapping(deployment["spec"])["template"])["spec"]
            )
            self.assertEqual(pod["serviceAccountName"], name)
            expected = {
                "gateway": ["gateway", "upload-antivirus"],
                "vision": ["ingress"],
            }.get(name, [name])
            self.assertCountEqual(
                [item["name"] for item in mappings(pod["containers"])],
                expected,
            )
        security = (root / "security.yaml").read_text()
        self.assertIn("mode: STRICT", security)
        self.assertIn("api-waypoint", security)
        self.assertIn("targetRefs:", security)
        self.assertIn("/galadril.registry.v1.Registry/GetPipeline", security)
        self.assertNotIn("paths: ['*']", security)
        ingress = (root / "ingress.yaml").read_text()
        self.assertIn("RequestAuthentication", ingress)
        self.assertIn("outputClaimToHeaders", ingress)
        self.assertIn("envoy.filters.http.header_mutation", ingress)
        self.assertIn("require_expiration: true", ingress)
        self.assertIn("certificateRefs", ingress)

    def test_ambient_preserves_native_jwt_and_rpc_contracts(self) -> None:
        root = ROOT.parent / "kubernetes"
        ingress = load_yaml_documents(root / "ingress.yaml")
        authentication = next(
            item for item in ingress if item["kind"] == "RequestAuthentication"
        )
        rule = mappings(mapping(authentication["spec"])["jwtRules"])[0]
        self.assertEqual(
            rule["jwksUri"],
            "http://auth.galadril.svc.cluster.local:4444/.well-known/jwks.json",
        )
        istiod = load_yaml(root / "istio/istiod.yaml")
        self.assertEqual(
            mapping(mapping(istiod["pilot"])["env"])[
                "PILOT_JWT_ENABLE_REMOTE_JWKS"
            ],
            "envoy",
        )
        extension = next(
            item for item in ingress if item["kind"] == "EnvoyFilter"
        )
        patches = mappings(mapping(extension["spec"])["configPatches"])
        typed = mapping(
            mapping(
                mapping(
                    next(
                        item["patch"]
                        for item in patches
                        if mapping(item["patch"])["operation"] == "MERGE"
                    )
                )["value"]
            )["typed_config"]
        )
        provider = mapping(mapping(typed["providers"])["origins-0"])
        self.assertEqual(provider["issuer"], rule["issuer"])
        self.assertEqual(provider["audiences"], rule["audiences"])
        self.assertEqual(provider["payload_in_metadata"], "payload")
        self.assertTrue(provider["require_expiration"])
        self.assertEqual(provider["clock_skew_seconds"], 1)
        expiration = next(
            item
            for item in patches
            if mapping(mapping(item["patch"])["value"]).get("name")
            == "galadril.jwt_expiration"
        )
        self.assertEqual(
            mapping(expiration["patch"])["operation"], "INSERT_AFTER"
        )
        self.assertEqual(
            mapping(
                mapping(
                    mapping(mapping(expiration["match"])["listener"])[
                        "filterChain"
                    ]
                )["filter"]
            )["subFilter"],
            {"name": "envoy.filters.http.jwt_authn"},
        )
        headers = mappings(rule["outputClaimToHeaders"])
        self.assertEqual(
            provider["claim_to_headers"],
            [
                {"header_name": item["header"], "claim_name": item["claim"]}
                for item in headers
            ],
        )
        security = load_yaml_documents(root / "security.yaml")
        policy = next(
            item
            for item in security
            if mapping(item["metadata"])["name"] == "api-requests"
        )
        rules = mappings(mapping(policy["spec"])["rules"])
        native = (
            (ROOT / "registry.yaml")
            .read_text()
            .split("                  gateway:\n", 1)[1]
        )
        gateway, runtime = native.split("                  runtime:\n", 1)
        registry_rules = [
            item
            for item in rules
            if any(
                mapping(operation["operation"]).get("ports") == ["50053"]
                for operation in mappings(item["to"])
            )
        ]
        self.assertEqual(len(registry_rules), 2)
        for source, principal in (
            (gateway, "cluster.local/ns/galadril/sa/gateway"),
            (
                runtime.split("          - name:", 1)[0],
                "cluster.local/ns/galadril/sa/intake",
            ),
        ):
            mesh_rule = next(
                item
                for item in registry_rules
                if any(
                    principal
                    in _STRINGS.validate_python(
                        mapping(origin["source"]).get("principals", []),
                        strict=True,
                    )
                    for origin in mappings(item["from"])
                )
            )
            expected = set(re.findall(r"exact: (/galadril[^\n]+)", source))
            operations = mappings(mesh_rule["to"])
            operation = mapping(operations[0]["operation"])
            self.assertEqual(
                set(_STRINGS.validate_python(operation["paths"], strict=True))
                - {"/grpc.health.v1.Health/Check"},
                expected,
            )
            self.assertEqual(operation["ports"], ["50053"])
        values = load_yaml(root / "istio/istiod.yaml")
        providers = mappings(
            mapping(values["meshConfig"])["extensionProviders"]
        )
        logging = mapping(
            next(item for item in providers if item["name"] == "otlp-logs")[
                "envoyOtelAls"
            ]
        )
        format = mapping(logging["logFormat"])
        self.assertEqual(format["text"], "galadril-api")
        self.assertNotIn("AUTHORIZATION", json.dumps(format).upper())
        self.assertNotIn(":PATH", json.dumps(format).upper())

    def test_each_proxy_exports_metrics_over_otlp(self) -> None:
        for name in ("gateway", "registry", "egress", "scribe"):
            config = load_yaml(ROOT / f"{name}.yaml")
            self.assertIn(
                "envoy.stat_sinks.open_telemetry",
                json.dumps(config["stats_sinks"]),
            )

    def test_public_listener_removes_identity_before_verifying_jwt(
        self,
    ) -> None:
        gateway = load_yaml(ROOT / "gateway.yaml")
        listeners = mappings(mapping(gateway["static_resources"])["listeners"])
        public = next(item for item in listeners if item["name"] == "public")
        chains = mappings(public["filter_chains"])
        chain = next(iter(chains))
        self.assertIn("transport_socket", chain)
        filters = mappings(chain["filters"])
        manager = mapping(next(iter(filters))["typed_config"])
        http_filters = mappings(manager["http_filters"])
        names = [item["name"] for item in http_filters]
        self.assertLess(
            names.index("envoy.filters.http.header_mutation"),
            names.index("envoy.filters.http.jwt_authn"),
        )
        self.assertLess(
            names.index("envoy.filters.http.jwt_authn"),
            names.index("galadril.jwt_expiration"),
        )
        jwt = mapping(
            next(
                item
                for item in http_filters
                if item["name"] == "envoy.filters.http.jwt_authn"
            )["typed_config"]
        )
        provider = mapping(mapping(jwt["providers"])["identity"])
        self.assertTrue(provider["require_expiration"])
        self.assertEqual(provider["clock_skew_seconds"], 1)
        self.assertFalse(provider["forward"])
        self.assertNotIn("allow_missing", json.dumps(jwt))
        routes = json.dumps(manager["route_config"])
        self.assertIn('"path": "/graphql"', routes)
        self.assertNotIn("/internal/chat/tools", routes)

    def test_all_remote_api_clusters_verify_exact_workload_identity(
        self,
    ) -> None:
        for name in ("gateway", "registry", "egress", "scribe"):
            config = load_yaml(ROOT / f"{name}.yaml")
            resources = mapping(config["static_resources"])
            clusters = mappings(resources["clusters"])
            for cluster in clusters:
                if cluster["name"] not in {
                    "registry",
                    "scribe",
                    "gateway_tools",
                }:
                    continue
                context = mapping(
                    mapping(cluster["transport_socket"])["typed_config"]
                )
                tls = mapping(context["common_tls_context"])
                self.assertIn("tls_certificates", tls)
                validation = mapping(tls["validation_context"])
                self.assertIn("trusted_ca", validation)
                matchers = mappings(validation["match_typed_subject_alt_names"])
                self.assertEqual(len(matchers), 1)
                self.assertTrue(
                    str(
                        mapping(next(iter(matchers))["matcher"])["exact"]
                    ).startswith("spiffe://galadril/")
                )
                self.assertIn("outlier_detection", cluster)

    def test_internal_servers_require_client_identity_and_deny_by_default(
        self,
    ) -> None:
        for name in ("gateway", "registry", "scribe"):
            config = load_yaml(ROOT / f"{name}.yaml")
            listeners = mappings(
                mapping(config["static_resources"])["listeners"]
            )
            internal = next(
                item for item in listeners if item["name"] == "internal"
            )
            chains = mappings(internal["filter_chains"])
            chain = next(iter(chains))
            context = mapping(
                mapping(chain["transport_socket"])["typed_config"]
            )
            self.assertTrue(context["require_client_certificate"])
            self.assertIn(
                "match_typed_subject_alt_names",
                mapping(
                    mapping(context["common_tls_context"])["validation_context"]
                ),
            )
            self.assertIn("envoy.filters.http.rbac", json.dumps(chain))

    def test_admin_and_egress_listeners_are_loopback_only(self) -> None:
        for name in ("gateway", "registry", "egress", "scribe"):
            config = load_yaml(ROOT / f"{name}.yaml")
            self.assertEqual(
                mapping(
                    mapping(mapping(config["admin"])["address"])[
                        "socket_address"
                    ]
                )["address"],
                "127.0.0.1",
            )
            listeners = mappings(
                mapping(config["static_resources"])["listeners"]
            )
            for listener in listeners:
                if str(listener["name"]).startswith("egress"):
                    self.assertEqual(
                        mapping(mapping(listener["address"])["socket_address"])[
                            "address"
                        ],
                        "127.0.0.1",
                    )


if __name__ == "__main__":
    unittest.main()
