"""Keep the public tunnel on a bounded Envoy ingress, away from PISTE secrets."""

import re
import unittest
from pathlib import Path

import yaml
from pydantic import JsonValue, TypeAdapter

_OBJECT = TypeAdapter(dict[str, JsonValue])
_OBJECTS = TypeAdapter(list[dict[str, JsonValue]])
_TEXT = TypeAdapter(str)
_TEXTS = TypeAdapter(list[str])
_ROOT = Path(__file__).absolute().parents[2]


def _configuration(path: str) -> dict[str, JsonValue]:
    """Decode checked-in YAML as JSON-compatible deployment data."""
    return _OBJECT.validate_python(
        yaml.safe_load((_ROOT / path).read_text(encoding="utf-8")), strict=True
    )


class MCPDeploymentTest(unittest.TestCase):
    def test_workspace_mcp_starts_without_legal_provider_credentials(
        self,
    ) -> None:
        base = _configuration("infrastructure/docker/mcp.yaml")
        services = _OBJECT.validate_python(base["services"])
        service = _OBJECT.validate_python(services["mcp"])
        environment = _OBJECT.validate_python(service["environment"])
        volumes = _OBJECTS.validate_python(service["volumes"])

        self.assertEqual(service["network_mode"], "service:api-proxy")
        self.assertIs(service["read_only"], True)
        self.assertNotIn("ports", service)
        self.assertNotIn("LAW_PISTE_API_KEY", environment)
        self.assertNotIn("LIBREJUSTICE_API_KEY", environment)
        self.assertNotIn("LAW_PISTE_CREDENTIALS_FILE", environment)
        self.assertNotIn("LAW_PISTE_OAUTH_FILE", environment)
        self.assertTrue(
            all(
                not _TEXT.validate_python(volume["target"]).startswith(
                    "/run/secrets/"
                )
                for volume in volumes
            )
        )
        namespaces = _OBJECTS.validate_json(
            _TEXT.validate_python(environment["MCP_NAMESPACES"]), strict=True
        )
        root_namespace = next(
            item for item in namespaces if item["path"] == "/"
        )
        self.assertEqual(root_namespace["capability_id"], "core.mcp.workspace")
        self.assertEqual(
            {_TEXT.validate_python(item["provider"]) for item in namespaces},
            {"workspace"},
        )
        compose = _configuration("infrastructure/docker/docker-compose.yaml")
        self.assertIn(
            {"path": "mcp.yaml"}, _OBJECTS.validate_python(compose["include"])
        )

    def test_tunnel_only_reaches_envoy_and_secrets_only_reach_the_service(
        self,
    ) -> None:
        compose = _configuration("infrastructure/docker/law-provider.yaml")
        overlay_services = _OBJECT.validate_python(compose["services"])
        self.assertEqual(set(overlay_services), {"mcp"})
        overlay = _OBJECT.validate_python(overlay_services["mcp"])
        environment = _OBJECT.validate_python(overlay["environment"])
        self.assertEqual(
            environment["GALADRIL_PLUGIN_ALLOWLIST"],
            "law,recours_contentieux_administratif",
        )
        self.assertEqual(
            environment["LAW_PISTE_API_KEY"],
            "${LAW_PISTE_API_KEY:-}",
        )
        namespaces = _OBJECTS.validate_json(
            _TEXT.validate_python(environment["MCP_NAMESPACES"])
        )
        by_path = {
            _TEXT.validate_python(item["path"]): item for item in namespaces
        }
        self.assertEqual(set(by_path), {"/", "/workspace/mcp", "/law/mcp"})
        research = "recours_contentieux_administratif.mcp.research"
        pinned = research + "@0.4.0"
        self.assertEqual(by_path["/"]["provider"], "workspace+" + pinned)
        self.assertEqual(by_path["/"]["scopes"], ["workspace:use"])
        self.assertEqual(by_path["/workspace/mcp"]["provider"], "workspace")
        self.assertEqual(by_path["/law/mcp"]["provider"], pinned)
        self.assertEqual(by_path["/law/mcp"]["capability_id"], research)
        self.assertEqual(by_path["/law/mcp"]["scopes"], ["legal:read"])
        base = _configuration("infrastructure/docker/mcp.yaml")
        service = _OBJECT.validate_python(
            _OBJECT.validate_python(base["services"])["mcp"]
        )
        self.assertNotIn("ports", service)
        self.assertIs(service["read_only"], True)
        self.assertNotIn("volumes", overlay)
        secrets = _configuration("infrastructure/docker/law-mcp.yaml")
        overlay = _OBJECT.validate_python(
            _OBJECT.validate_python(secrets["services"])["mcp"]
        )
        environment = _OBJECT.validate_python(overlay["environment"])
        secret_volumes = _OBJECTS.validate_python(overlay["volumes"])
        self.assertCountEqual(
            [volume["target"] for volume in secret_volumes],
            [
                environment["LAW_PISTE_CREDENTIALS_FILE"],
                environment["LAW_PISTE_OAUTH_FILE"],
            ],
        )
        for volume in [
            *_OBJECTS.validate_python(service["volumes"]),
            *secret_volumes,
        ]:
            self.assertIs(volume["read_only"], True)
            self.assertIs(
                _OBJECT.validate_python(volume["bind"])["create_host_path"],
                False,
            )

        proxy = _configuration("infrastructure/envoy/local.yaml")
        static = _OBJECT.validate_python(proxy["static_resources"])
        listeners = _OBJECTS.validate_python(static["listeners"])
        listener = next(
            item for item in listeners if item["name"] == "cloudflare_mcp"
        )
        address = _OBJECT.validate_python(listener["address"])
        self.assertEqual(
            _OBJECT.validate_python(address["socket_address"])["address"],
            "127.0.0.1",
        )
        (chain,) = _OBJECTS.validate_python(listener["filter_chains"])
        (filter_,) = _OBJECTS.validate_python(chain["filters"])
        config = _OBJECT.validate_python(filter_["typed_config"])
        route_config = _OBJECT.validate_python(config["route_config"])
        (host,) = _OBJECTS.validate_python(route_config["virtual_hosts"])
        self.assertEqual(host["domains"], ["mcp.gravitalia.com"])
        self.assertLessEqual(
            {"cookie", "x-forwarded-user", "x-forwarded-email"},
            set(_TEXTS.validate_python(host["request_headers_to_remove"])),
        )
        routes = _OBJECTS.validate_python(host["routes"])
        matches = [_OBJECT.validate_python(route["match"]) for route in routes]
        paths = [match.get("path") for match in matches]
        self.assertIn("/", paths)
        self.assertIn("/.well-known/oauth-protected-resource", paths)
        legacy, match = next(
            (route, match)
            for route, match in zip(routes, matches, strict=True)
            if "safe_regex" in match
        )
        pattern = _TEXT.validate_python(
            _OBJECT.validate_python(match["safe_regex"])["regex"]
        )
        self.assertIsNotNone(re.fullmatch(pattern, "/law/mcp"))
        self.assertIsNotNone(re.fullmatch(pattern, "/another/mcp"))
        self.assertIsNone(re.fullmatch(pattern, "/admin"))
        self.assertNotIn(
            "prefix_rewrite", _OBJECT.validate_python(legacy["route"])
        )
        self.assertEqual(
            _OBJECT.validate_python(routes[-1]["direct_response"])["status"],
            404,
        )


if __name__ == "__main__":
    unittest.main()
