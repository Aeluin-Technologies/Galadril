"""Install a reviewed business application through the real control plane."""

import hashlib
import json
from dataclasses import dataclass
from typing import Literal

import httpx
from assertions import require_mapping, require_sequence
from clients import GATEWAY_URL, TENANT_ID, UPLOADER_ID, RelationshipSpec
from galadril_plugin_runtime.instances import GatewayInstances, InstanceSettings
from galadril_plugin_sdk.frontend import BusinessContext
from galadril_plugin_sdk.instances import DefinitionPin
from gateway_scenario import (
    GatewayScenario,
    require_graphql_object_field,
    require_nonempty_string_field,
)
from pydantic import JsonValue, TypeAdapter


@dataclass(frozen=True, slots=True)
class PluginApplication:
    """Reviewed release selectors and expected projection for one application."""

    capability: str
    version: str
    context: BusinessContext

    async def activate(
        self,
        scenario: GatewayScenario,
        state: Literal["ACTIVE", "REVOKED"],
        expected: str | None = None,
        *,
        resume: bool = False,
        installation_json: str | None = None,
    ) -> tuple[str, str]:
        """Select exactly one marketplace release and verify the CAS receipt."""
        catalog = await scenario.gateway.execute(
            scenario.uploader_token, "query { pluginMarketplace }"
        )
        raw = catalog["pluginMarketplace"]
        cards = (
            TypeAdapter(JsonValue).validate_json(raw)
            if isinstance(raw, str)
            else raw
        )
        entries = (
            require_mapping(item, "release")
            for item in require_sequence(cards, "approved releases")
        )
        (card,) = (
            item
            for item in entries
            if item["capabilityId"] == self.capability
            and item["version"] == self.version
        )
        assert card.get("revision") == expected
        digest = require_nonempty_string_field(card, "releaseSha256")
        response = await scenario.gateway.execute(
            scenario.uploader_token,
            """
            mutation Change($input:ExecutableCapabilityActivationInput!) {
              administration {
                setExecutableCapabilityActivation(input:$input) {
                  activationRevision state
                }
              }
            }
            """,
            {
                "input": {
                    "capabilityId": self.capability,
                    "capabilityVersion": self.version,
                    "state": state,
                    "expectedActivationRevision": expected,
                    "expectedReleaseSha256": digest,
                    "resumeInstallation": resume,
                    "installationJson": installation_json,
                }
            },
        )
        receipt = require_graphql_object_field(
            require_graphql_object_field(response, "administration"),
            "setExecutableCapabilityActivation",
        )
        assert receipt["state"] == state
        return require_nonempty_string_field(
            receipt, "activationRevision"
        ), digest

    async def reserve(
        self,
        scenario: GatewayScenario,
        revision: str,
        workspace: str,
        symbol: str,
    ) -> str:
        """Ask the authenticated host to allocate a writable identity."""
        response = await scenario.gateway.execute(
            scenario.uploader_token,
            """
            mutation Reserve($capability:String!, $version:String!, $revision:String!, $workspace:String!, $symbol:String!) {
              reservePluginInstance(capabilityId:$capability,version:$version,revision:$revision,workspaceId:$workspace,symbol:$symbol)
            }
            """,
            {
                "capability": self.capability,
                "version": self.version,
                "revision": revision,
                "workspace": workspace,
                "symbol": symbol,
            },
        )
        return require_nonempty_string_field(response, "reservePluginInstance")

    async def evidence(
        self,
        scenario: GatewayScenario,
        revision: str,
        workspace: str,
        root: str,
        query: str,
        *,
        files: tuple[str, ...] | None = None,
    ) -> set[str]:
        """Run lexical Library search within the current authorized GOL neighborhood."""
        parameters: dict[str, object] = {
            "query": query,
            "mode": "lexical",
            "pluginContext": {
                "capabilityId": self.capability,
                "version": self.version,
                "revision": revision,
                "workspaceId": workspace,
                "instanceId": root,
            },
        }
        if files is not None:
            parameters["fileIds"] = files
        result = await scenario.gateway.execute(
            scenario.uploader_token,
            """query($input:DocumentSearchInput!) {
                documentSearch(input:$input) { hits { sourceId } lexicalBackend }
            }""",
            {"input": parameters},
        )
        page = require_mapping(result.get("documentSearch"), "search")
        assert page.get("lexicalBackend") == "postgres_text"
        return {
            require_nonempty_string_field(
                require_mapping(hit, "hit"), "sourceId"
            )
            for hit in require_sequence(page.get("hits"), "hits")
        }

    def client(
        self,
        transport: httpx.AsyncClient,
        token: str,
        installation: str,
        workspace: str,
        *,
        tenant_id: str = TENANT_ID,
        revision: str | None = None,
        workspace_kind: Literal["personal", "project"] = "personal",
    ) -> GatewayInstances:
        """Bind requests to a live activation and responses to durable identity."""

        async def credential() -> str:
            return token

        return GatewayInstances(
            InstanceSettings(
                gateway_url=GATEWAY_URL,
                tenant_id=tenant_id,
                actor_id=UPLOADER_ID,
                capability_id=self.capability,
                version=self.version,
                installation_id=installation,
                activation_revision=revision,
                workspace_id=workspace,
                workspace_kind=workspace_kind,
                context=self.context,
                timeout_seconds=60.0,
            ),
            transport,
            credential,
        )


def resource_id(
    installation: str,
    workspace: str,
    instance: str,
    pin: DefinitionPin,
    *,
    tenant_id: str = TENANT_ID,
    owner: str = UPLOADER_ID,
) -> str:
    """Derive the isolated operator's concrete resource for an independent grant."""
    identity = json.dumps(
        [owner, installation, workspace, instance],
        separators=(",", ":"),
    ).encode()
    return "-".join(
        part.encode().hex()
        for part in (
            tenant_id,
            pin.ontology_id,
            pin.symbol,
            "instance:" + hashlib.sha256(identity).hexdigest(),
        )
    )


async def grant_project(scenario: GatewayScenario, installation: str) -> None:
    """Enable installation-scoped authoring without granting the source."""
    project = f"{scenario.tenant_id}/gol-{installation}"
    await scenario.spicedb.touch(
        RelationshipSpec(
            "project", project, "parent", "tenant", scenario.tenant_id
        ),
        RelationshipSpec("project", project, "editor", "user", UPLOADER_ID),
    )


async def grant_source(scenario: GatewayScenario, installation: str) -> None:
    """Bind the host-selected raw authoring source to the same tenant and user."""
    source = f"{scenario.tenant_id}/gol-authoring/{installation}"
    await scenario.spicedb.touch(
        RelationshipSpec("raw", source, "parent", "tenant", scenario.tenant_id),
        RelationshipSpec("raw", source, "reader", "user", UPLOADER_ID),
    )
