"""Operate the packaged official applications in one isolated tenant."""

import json
from dataclasses import dataclass
from importlib.resources import files
from typing import Literal
from uuid import uuid4

import httpx
from clients import UPLOADER_ID, RelationshipSpec
from environment import runfile
from galadril_plugin_runtime.instances import GatewayInstances
from galadril_plugin_sdk.contracts import PluginManifest
from galadril_plugin_sdk.instances import (
    DocumentImport,
    Instance,
    InstanceBody,
    InstanceCommit,
)
from gateway_scenario import GatewayScenario
from gol_authoring import publish_gol_source
from plugin_application import (
    PluginApplication,
    grant_project,
    grant_source,
    resource_id,
)
from pydantic import JsonValue, TypeAdapter

type Distribution = Literal["law", "contentieux_administratif", "utils"]


def official_catalog() -> bytes:
    """Combine the packaged approval-tool outputs with isolated test digests."""
    releases: list[dict[str, JsonValue]] = []
    parser = TypeAdapter(dict[str, list[dict[str, JsonValue]]])
    for name in ("law", "administrative", "utils"):
        path = runfile(f"tests/compatibility/{name}-approval.json")
        releases.extend(parser.validate_json(path.read_bytes())["capabilities"])
    return json.dumps({"capabilities": releases}).encode()


@dataclass(frozen=True, slots=True)
class ApplicationSession:
    """Bind the host to the tenant, workspace, installation and publication."""

    scenario: GatewayScenario
    app: PluginApplication
    installation: str
    workspace: str
    release: str
    generation: str
    store: GatewayInstances
    project: bool = False

    @property
    def selector(self) -> str:
        """Only explicit project sessions may reserve a project resource."""
        return "project:" + self.workspace if self.project else self.workspace

    def grant(
        self, row: Instance, role: Literal["readers", "mailbox_owner_subject"]
    ) -> RelationshipSpec:
        """Return the exact tuple controlled by the isolated operator."""
        resource = resource_id(
            self.installation,
            self.workspace,
            row.instance_id,
            row.definition,
            tenant_id=self.scenario.tenant_id,
            owner=row.actor_id,
        )
        return RelationshipSpec(
            "gol_resource", resource, role, "user", UPLOADER_ID
        )

    async def command(
        self,
        symbol: str,
        body: InstanceBody,
        *,
        instance_id: str | None = None,
        document_import: DocumentImport | None = None,
        mailbox: bool = False,
    ) -> InstanceCommit:
        """Provision a writer with no transfer rights and pin the published definition."""
        pin = (await self.store.describe(symbol)).definition
        assert pin.generation == self.generation
        identifier = instance_id or await self.app.reserve(
            self.scenario, self.installation, self.selector, symbol
        )
        if mailbox:
            resource = resource_id(
                self.installation,
                self.workspace,
                identifier,
                pin,
                tenant_id=self.scenario.tenant_id,
                owner=self.selector if self.project else UPLOADER_ID,
            )
            await self.scenario.spicedb.touch(
                RelationshipSpec(
                    "gol_resource",
                    resource,
                    "mailbox_owner_subject",
                    "user",
                    UPLOADER_ID,
                )
            )
            for permission in ("read", "write", "mailbox_owner"):
                assert await self.scenario.spicedb.allowed(
                    resource_type="gol_resource",
                    resource_id=resource,
                    permission=permission,
                    user_id=UPLOADER_ID,
                ), permission
        return InstanceCommit(
            instance_id=identifier,
            request_id=str(uuid4()),
            expected_revision=0,
            definition=pin,
            body=body,
            document_import=document_import,
        )

    async def create(self, symbol: str, body: InstanceBody) -> Instance:
        """Commit a reviewed entity or relation through the public host adapter."""
        return await self.store.commit(await self.command(symbol, body))


def application(plugin: Distribution, capability: str) -> PluginApplication:
    """Load the selected frontend contract from its actual distribution."""
    package = files(f"galadril_plugins.{plugin}")
    manifest = PluginManifest.model_validate_json(
        package.joinpath("plugin.json").read_bytes()
    )
    context = manifest.frontend[capability].business_context
    assert context is not None
    return PluginApplication(capability, manifest.version, context)


async def install(
    plugin: Distribution,
    capability: str,
    scenario: GatewayScenario,
    http: httpx.AsyncClient,
    workspace: str,
    *,
    foundation: ApplicationSession | None = None,
    project: bool = False,
) -> ApplicationSession:
    """Activate the exact release and bind its provider's published generation."""
    app = application(plugin, capability)
    installation, release = await app.activate(
        scenario, "ACTIVE", installation_json="{}"
    )
    package = files(f"galadril_plugins.{plugin}")
    manifest = PluginManifest.model_validate_json(
        package.joinpath("plugin.json").read_bytes()
    )
    if foundation is not None:
        assert manifest.requires["law"] == foundation.app.version
        assert app.context.ontology_id == foundation.app.context.ontology_id
        assert installation != foundation.installation
        generation = foundation.generation
    else:
        (ontology,) = (
            item
            for item in manifest.ontologies
            if item.id == app.context.ontology_id
        )
        sources = tuple(
            (path, package.joinpath(path).read_bytes().decode("utf-8"))
            for path in ontology.files
        )
        publication = await publish_gol_source(
            scenario.gateway,
            scenario.uploader_token,
            app.context.ontology_id,
            sources,
        )
        generation = publication.generation
    await grant_project(scenario, installation)
    await grant_source(scenario, installation)
    store = app.client(
        http,
        scenario.uploader_token,
        installation,
        workspace,
        tenant_id=scenario.tenant_id,
        workspace_kind="project" if project else "personal",
    )
    return ApplicationSession(
        scenario,
        app,
        installation,
        workspace,
        release,
        generation,
        store,
        project,
    )
