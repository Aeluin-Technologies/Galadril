"""Install Prism with a separate activation and exercise real Gateway boundaries."""

import asyncio
import base64
import json
import secrets
from dataclasses import dataclass
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from assertions import (
    eventually,
    require_json_object,
    require_mapping,
    require_sequence,
)
from clients import (
    GATEWAY_URL,
    PIPELINE_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    GraphQLOperationError,
    RelationshipSpec,
    authenticated_token,
    gateway_tls_context,
)
from galadril_plugin_runtime.instances import (
    GatewayInstances,
    InstanceRejected,
)
from galadril_plugin_sdk.instances import (
    Assertion,
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceCommit,
    InstanceMigration,
    InstanceSearch,
    VaultIntent,
    VaultReference,
)
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    require_graphql_object_field,
    require_nonempty_string_field,
)
from gol_authoring import publish_gol_source
from pengolo_library import (
    execute_pengolo_mutation,
    execute_pengolo_object_mutation,
    upload_pengolo_file,
)
from pipeline_definition import attachment_source, pipeline_fixture
from pipeline_ingestion import upload_fixture_text
from pipeline_publication import publish_fixture_pipeline
from plugin_application import (
    PluginApplication,
    grant_project,
    grant_source,
    resource_id,
)
from prism.prism_host import (
    CAPABILITY,
    VERSION,
    approved_catalog,
    business_context,
    ontology_source,
    propose,
)
from pydantic import JsonValue, TypeAdapter

pytestmark = pytest.mark.anyio
_ISOLATED = "isolated_e2e_tenant"


@pytest.fixture
def anyio_backend() -> str:
    """The integration clients share the asyncio runtime."""
    return "asyncio"


async def test_project_identity_is_scoped_to_the_session_tenant() -> None:
    """Equal actor and object identifiers remain independent across tenants."""
    app = PluginApplication(CAPABILITY, VERSION, business_context())
    installation, workspace, instance = (str(uuid4()) for _ in range(3))
    pin = DefinitionPin(
        ontology_id=app.context.ontology_id,
        module_version=VERSION,
        source_revision="fixture",
        generation="a" * 32,
        sha256="b" * 64,
        symbol="Sample",
        kind="entity",
    )
    primary = resource_id(installation, workspace, instance, pin)
    secondary = resource_id(
        installation, workspace, instance, pin, tenant_id=_ISOLATED
    )
    assert primary.startswith(TENANT_ID.encode().hex() + "-")
    assert primary.partition("-")[2] == secondary.partition("-")[2]
    assert secondary.startswith(_ISOLATED.encode().hex() + "-")
    async with httpx.AsyncClient(trust_env=False) as http:
        for tenant, other in ((TENANT_ID, _ISOLATED), (_ISOLATED, TENANT_ID)):
            client = app.client(
                http,
                "fixture",
                installation,
                workspace,
                tenant_id=tenant,
                workspace_kind="project",
            )
            client.require_tenant(tenant)
            with pytest.raises(InstanceRejected):
                client.require_tenant(other)


async def _reservation(
    scenario: GatewayScenario,
    app: PluginApplication,
    installation: str,
    http: httpx.AsyncClient,
) -> None:
    workspace = str(uuid4())
    with pytest.raises(GraphQLOperationError) as unprovisioned:
        await app.reserve(scenario, installation, workspace, "Sample")
    unprovisioned.value.require_forbidden(("reservePluginInstance",))
    store = app.client(http, scenario.uploader_token, installation, workspace)
    pin = (await store.describe("Sample")).definition
    await grant_project(scenario, installation)
    with pytest.raises(GraphQLOperationError) as missing_source:
        await app.reserve(scenario, installation, workspace, "Sample")
    missing_source.value.require_forbidden(("reservePluginInstance",))
    # A logical authoring source is installation-specific. Neither the real
    # uploaded observation nor a sibling installation's grant authorizes it.
    await grant_source(scenario, uuid4().hex)
    with pytest.raises(GraphQLOperationError) as sibling:
        await app.reserve(scenario, installation, workspace, "Sample")
    sibling.value.require_forbidden(("reservePluginInstance",))
    await grant_source(scenario, installation)
    source = f"{TENANT_ID}/gol-authoring/{installation}"
    assert await scenario.spicedb.allowed(
        resource_type="raw",
        resource_id=source,
        permission="view",
        user_id=UPLOADER_ID,
    )
    instance_id = await app.reserve(scenario, installation, workspace, "Sample")
    command = InstanceCommit(
        request_id=str(uuid4()),
        instance_id=instance_id,
        expected_revision=0,
        definition=pin,
        body=InstanceBody(fields={"code": "C", "title": "Cyan"}),
    )
    row = await store.commit(command)
    assert row.instance_id == instance_id and row.revision == 1
    assert await store.get(instance_id) == row
    with pytest.raises(InstanceRejected):
        await store.model_context(instance_id)

    # Remove the tenant link, since raw.view also includes parent->manage.
    parent = RelationshipSpec("raw", source, "parent", "tenant", TENANT_ID)
    await scenario.spicedb.delete(parent)
    assert not await scenario.spicedb.allowed(
        resource_type="raw",
        resource_id=source,
        permission="view",
        user_id=UPLOADER_ID,
    )
    with pytest.raises(GraphQLOperationError) as revoked:
        await app.reserve(scenario, installation, workspace, "Sample")
    revoked.value.require_forbidden(("reservePluginInstance",))
    await scenario.spicedb.touch(parent)
    await _project_reservation(scenario, app, installation, http, command)


async def _project_reservation(
    scenario: GatewayScenario,
    app: PluginApplication,
    installation: str,
    http: httpx.AsyncClient,
    personal: InstanceCommit,
) -> None:
    """Require independent grants on both project and concrete resource."""
    with pytest.raises(GraphQLOperationError) as denied:
        await app.reserve(
            scenario, installation, f"project:{uuid4()}", "Sample"
        )
    denied.value.require_forbidden(("reservePluginInstance",))
    project = await execute_pengolo_object_mutation(
        scenario.gateway,
        "savePengoloProject",
        {
            "name": "Prism workspace",
            "icon": "P",
            "color": "#008080",
            "contextMode": "project",
        },
    )
    compact = require_nonempty_string_field(project, "id")
    workspace = str(UUID(compact))
    selector = f"project:{workspace}"
    file = await upload_pengolo_file(scenario.gateway, project=compact)
    document = require_nonempty_string_field(file, "id")
    instance = await app.reserve(scenario, installation, selector, "Sample")
    client = app.client(
        http,
        scenario.uploader_token,
        installation,
        workspace,
        workspace_kind="project",
    )
    command = InstanceCommit(
        request_id=str(uuid4()),
        instance_id=instance,
        expected_revision=0,
        definition=personal.definition,
        body=InstanceBody(fields=personal.body.fields, documents=(document,)),
    )
    saved = await client.commit(command)
    assert saved.actor_id == selector
    private = app.client(http, scenario.uploader_token, installation, workspace)
    with pytest.raises(InstanceRejected):
        await private.get(instance)

    resource = resource_id(
        installation, workspace, instance, command.definition, owner=selector
    )
    writer = RelationshipSpec(
        "gol_resource", resource, "writers", "user", UPLOADER_ID
    )
    await scenario.spicedb.delete(writer)
    with pytest.raises(InstanceRejected):
        await client.get(instance)
    with pytest.raises(InstanceRejected):
        await client.commit(command)
    await scenario.spicedb.touch(writer)
    assert await client.get(instance) == saved
    # A tombstone must override still-present structural grants.
    assert (
        await execute_pengolo_mutation(
            scenario.gateway,
            "deletePengoloProject",
            {"id": compact, "revision": project["revision"]},
        )
        is True
    )
    assert await scenario.spicedb.allowed(
        resource_type="project",
        resource_id=f"{TENANT_ID}/{compact}",
        permission="view",
        user_id=UPLOADER_ID,
    )
    with pytest.raises(InstanceRejected):
        await client.get(instance)
    with pytest.raises(GraphQLOperationError) as deleted:
        await app.reserve(scenario, installation, selector, "Sample")
    deleted.value.require_forbidden(("reservePluginInstance",))


def _create(pin: DefinitionPin, body: InstanceBody) -> InstanceCommit:
    return InstanceCommit(
        request_id=str(uuid4()),
        instance_id=str(uuid4()),
        expected_revision=0,
        definition=pin,
        body=body,
    )


@dataclass(frozen=True)
class FixtureAuthority:
    """Provision exact grants as the isolated fixture operator, outside the plugin."""

    scenario: GatewayScenario
    installation: str
    workspace: str
    source: str

    def _variables(
        self, request: str, workspace: str | None = None
    ) -> dict[str, str]:
        return {
            "capability": CAPABILITY,
            "version": VERSION,
            "revision": self.installation,
            "workspace": workspace or self.workspace,
            "request": request,
        }

    async def read(
        self,
        instance: str,
        *,
        token: str | None = None,
        workspace: str | None = None,
        operation: str = "context",
    ) -> dict[str, object]:
        """Send a scoped read through the authenticated public interface."""
        result = await self.scenario.gateway.execute(
            token or self.scenario.uploader_token,
            """
            query Read($capability:String!, $version:String!, $revision:String!, $workspace:String!, $request:JSON!) {
              pluginContext(capabilityId:$capability,version:$version,revision:$revision,workspaceId:$workspace,request:$request)
            }
            """,
            self._variables(
                json.dumps({"operation": operation, "instance_id": instance}),
                workspace,
            ),
        )
        return TypeAdapter(dict[str, object]).validate_json(
            require_nonempty_string_field(result, "pluginContext")
        )

    async def denied(
        self,
        instance: str,
        *,
        token: str | None = None,
        workspace: str | None = None,
        operation: str = "context",
    ) -> None:
        """Require an authorization denial on the exact GraphQL field."""
        with pytest.raises(GraphQLOperationError) as rejected:
            await self.read(
                instance, token=token, workspace=workspace, operation=operation
            )
        rejected.value.require_forbidden(("pluginContext",))

    async def evidence(
        self, root: str, *, files: tuple[str, ...] | None = None
    ) -> set[str]:
        """Run the Library index against the authorized GOL neighborhood."""
        app = PluginApplication(CAPABILITY, VERSION, business_context())
        return await app.evidence(
            self.scenario,
            self.installation,
            self.workspace,
            root,
            "Amber",
            files=files,
        )

    async def rejected_evidence(
        self, root: str, *, files: tuple[str, ...] | None = None
    ) -> None:
        """Distinguish a refused field from a transport or schema failure."""
        with pytest.raises(GraphQLOperationError) as rejected:
            await self.evidence(root, files=files)
        assert rejected.value.status_code == 200
        (error,) = rejected.value.errors
        assert error.get("path") == ["documentSearch"]
        assert (
            require_mapping(error.get("extensions"), "extensions").get("code")
            == "REQUEST_FAILED"
        )

    async def published(self) -> bool:
        """Observe only verified publication receipts from the fixture operator."""
        async with await psycopg.AsyncConnection.connect(
            POSTGRES_DSN
        ) as connection:
            cursor = await connection.execute(
                """
                SELECT 1
                FROM gol_instance_archives a
                LEFT JOIN gol_instance_archive_schedule s
                  USING (tenant_id, archive_id)
                WHERE a.tenant_id = %s AND a.owner_id = %s
                  AND a.workspace_id = %s AND a.capability_id = %s
                  AND a.installation_id = %s AND NOT a.retired
                HAVING count(*) = 4 AND count(DISTINCT a.instance_id) = 3
                   AND count(DISTINCT a.pin) = 4 AND count(s.archive_id) = 0
                """,
                (
                    TENANT_ID,
                    UPLOADER_ID,
                    self.workspace,
                    CAPABILITY,
                    self.installation,
                ),
            )
            return await cursor.fetchone() is not None

    async def write(self, command: InstanceCommit) -> Instance:
        """Keep transport, authorization and concurrency failures distinct."""
        result = await self.scenario.gateway.execute(
            self.scenario.uploader_token,
            """
            mutation Write($capability:String!, $version:String!, $revision:String!, $workspace:String!, $request:JSON!) {
              commitPluginInstance(capabilityId:$capability,version:$version,revision:$revision,workspaceId:$workspace,request:$request)
            }
            """,
            self._variables(command.model_dump_json(exclude_none=True)),
        )
        return Instance.model_validate_json(
            require_nonempty_string_field(result, "commitPluginInstance")
        )

    async def provision(self, command: InstanceCommit) -> RelationshipSpec:
        """Bind the owner and the real ingestion source to this proposed identity."""
        pin = command.definition
        resource = resource_id(
            self.installation, self.workspace, command.instance_id, pin
        )
        owner = RelationshipSpec(
            "gol_resource", resource, "owner", "user", UPLOADER_ID
        )
        await self.scenario.spicedb.touch(
            owner,
            RelationshipSpec(
                "gol_resource", resource, "scope", "tenant", TENANT_ID
            ),
            RelationshipSpec(
                "gol_resource",
                resource,
                "ontology",
                "ontology",
                f"{TENANT_ID}/{pin.ontology_id}",
            ),
            RelationshipSpec(
                "gol_resource", resource, "source", "raw", self.source
            ),
        )
        return owner


def _sample(code: str, title: str, document: str) -> InstanceBody:
    return InstanceBody(
        fields={"code": code, "title": title},
        documents=(document,),
        assertions=(Assertion(field="title", document=document),),
    )


def _conflict(error: GraphQLOperationError) -> None:
    assert error.status_code == 200
    (entry,) = error.errors
    assert (
        require_graphql_object_field(entry, "extensions")["code"]
        == "INSTANCE_CONFLICT"
    )
    assert entry["path"] == ["commitPluginInstance"]


async def _race(
    store: GatewayInstances,
    row: Instance,
    document: str,
    authority: FixtureAuthority,
) -> None:
    async def change(title: str) -> Instance | None:
        try:
            return await authority.write(
                InstanceCommit(
                    request_id=str(uuid4()),
                    instance_id=row.instance_id,
                    expected_revision=row.revision,
                    definition=row.definition,
                    body=_sample("A", title, document),
                )
            )
        except GraphQLOperationError as error:
            _conflict(error)
            return None

    contenders = await asyncio.gather(change("Indigo"), change("Teal"))
    (winner,) = [item for item in contenders if item is not None]
    assert winner.revision == 2 and await store.get(row.instance_id) == winner
    assert (
        await store.search(
            InstanceSearch(
                symbol="Sample",
                fields={"title": "Blue sample"},
            )
        )
        == ()
    )
    assert await store.search(
        InstanceSearch(
            symbol="Sample",
            fields={"code": "A"},
        )
    ) == (winner,)


async def _vault(
    http: httpx.AsyncClient,
    token: str,
    installation: str,
    workspace: str,
    resource: str,
    store: GatewayInstances,
) -> VaultIntent:
    async def request(
        command: dict[str, JsonValue],
        resource_id: str = resource,
        *,
        slot: str = "annotation",
    ) -> httpx.Response:
        return await http.post(
            GATEWAY_URL.removesuffix("/graphql") + "/plugin-vault/v1",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "capability_id": CAPABILITY,
                "version": VERSION,
                "installation_id": installation,
                "workspace_id": workspace,
                "resource_id": resource_id,
                "slot": slot,
                "command": command,
            },
        )

    sentinel = str(uuid4())
    created = await request({"operation": "create", "value": sentinel})
    created.raise_for_status()
    assert "no-store" in created.headers["cache-control"]
    ref = VaultReference.model_validate_json(created.content)
    assert ref.revision == 1
    read: dict[str, JsonValue] = {
        "operation": "human_read",
        "reference": ref.reference,
        "revision": ref.revision,
    }
    assert (await request(read, str(uuid4()))).status_code == 403
    response = await request(read)
    response.raise_for_status()
    assert (
        TypeAdapter(dict[str, JsonValue]).validate_json(response.content)[
            "value"
        ]
        == sentinel
    )
    projection = await store.context(resource)
    assert sentinel not in projection.model_dump_json()
    revoked = await request({**read, "operation": "revoke"})
    revoked.raise_for_status()
    assert VaultReference.model_validate_json(revoked.content).revision == 2
    assert (await request({**read, "revision": 2})).status_code == 403
    key = base64.b64encode(secrets.token_bytes(32)).decode("ascii")
    created = await request(
        {"operation": "create", "value": key}, slot="alias_key"
    )
    created.raise_for_status()
    handle = VaultReference.model_validate_json(created.content)
    intent = VaultIntent(
        resource_id=resource,
        slot="alias_key",
        secret=handle,
        purpose="service_use",
    )
    result = await store.pseudonymize(intent, resource)
    assert result == await store.pseudonymize(intent, resource)
    assert result != await store.pseudonymize(intent, str(uuid4()))
    assert key not in result.model_dump_json()
    denied = await request(
        {
            "operation": "human_read",
            "reference": handle.reference,
            "revision": handle.revision,
        },
        slot="alias_key",
    )
    assert denied.status_code == 403
    return intent


async def _pair_definition(
    authority: FixtureAuthority, relation: Instance
) -> str:
    """Bind the authorized installation to the plugin's published template."""
    data = await authority.scenario.gateway.execute(
        authority.scenario.uploader_token, "query { extensionUi }"
    )
    (release,) = TypeAdapter(list[dict[str, object]]).validate_json(
        require_nonempty_string_field(data, "extensionUi")
    )
    assert release.get("capabilityId") == CAPABILITY
    assert release.get("version") == VERSION
    assert release.get("revision") == authority.installation
    frontend = require_graphql_object_field(release, "frontend")
    analytics = require_graphql_object_field(frontend, "analytics")
    (template,) = require_sequence(analytics.get("dashboards"), "dashboards")
    dashboard = require_mapping(template, "dashboard")
    assert dashboard.get("id") == "sample-pairs"
    definition = require_graphql_object_field(dashboard, "definition")
    (source,) = require_sequence(definition.get("sources"), "template sources")
    selector = require_graphql_object_field(
        require_mapping(source, "pair source"), "input"
    )
    assert selector == {
        "kind": "instances",
        "fields": ["pair_id=@id", "left=@role.first", "right=@role.second"],
    }
    selector["installation"] = {
        "capability_id": CAPABILITY,
        "version": VERSION,
        "revision": authority.installation,
        "workspace_id": authority.workspace,
    }
    selector["ids"] = [relation.instance_id]
    return json.dumps(definition)


async def _pair_snapshot(
    authority: FixtureAuthority,
    definition: str,
    known: str | None = None,
) -> dict[str, object]:
    result = await authority.scenario.gateway.execute(
        authority.scenario.uploader_token,
        """query Pairs($definition:String!, $known:String) {
            analyticalSnapshot(definition:$definition, known:$known)
        }""",
        {"definition": definition, "known": known},
    )
    snapshot = require_json_object(
        require_nonempty_string_field(result, "analyticalSnapshot"),
        "analytical snapshot",
    )
    return require_mapping(snapshot.get("sources"), "analytical sources")


async def _project_pair(
    authority: FixtureAuthority, relation: Instance, definition: str
) -> str:
    """Prove that a live incremental read can omit the unchanged projection."""
    sources = await _pair_snapshot(authority, definition)
    pairs = require_mapping(sources.get("pairs"), "pair projection")
    assert pairs.get("generation") == relation.definition.generation
    assert pairs.get("ids") == [relation.instance_id]
    assert pairs.get("rows") == [
        {
            "pair_id": relation.instance_id,
            "left": list(relation.body.roles["first"]),
            "right": list(relation.body.roles["second"]),
        }
    ]
    known = json.dumps(
        {"pairs": require_nonempty_string_field(pairs, "snapshot")}
    )
    assert await _pair_snapshot(authority, definition, known) == {}
    return known


async def _objects(
    store: GatewayInstances,
    document: str,
    generation: str,
    authority: FixtureAuthority,
    release: str,
) -> str:
    sample = await store.describe("Sample")
    pair = await store.describe("Pair")
    assert (
        sample.definition.generation == pair.definition.generation == generation
    )
    assert {role.name for role in pair.projection.roles} == {"first", "second"}
    command = _create(sample.definition, _sample("A", "Blue sample", document))
    output = await asyncio.to_thread(
        propose,
        {"code": "A", "title": "  Blue   sample  ", "document": document},
        release,
    )
    with pytest.raises(GraphQLOperationError) as ungranted:
        await authority.write(command)
    ungranted.value.require_forbidden(("commitPluginInstance",))
    await authority.provision(command)
    first = await store.commit_proposal(
        output, output_key="sample", approved=command
    )
    assert first.revision == 1 and await store.commit(command) == first
    duplicate = _create(sample.definition, first.body)
    await authority.provision(duplicate)
    with pytest.raises(GraphQLOperationError) as conflict:
        await authority.write(duplicate)
    _conflict(conflict.value)
    await _race(store, first, document, authority)

    candidate = _create(sample.definition, _sample("B", "Amber", document))
    second_owner = await authority.provision(candidate)
    second = await store.commit(candidate)
    by_document = await store.search(
        InstanceSearch(
            symbol="Sample",
            document_id=document,
            limit=8,
        )
    )
    assert {row.instance_id for row in by_document} == {
        first.instance_id,
        second.instance_id,
    }

    def link(target: str) -> InstanceCommit:
        return _create(
            pair.definition,
            InstanceBody(
                roles={"first": (first.instance_id,), "second": (target,)},
            ),
        )

    dangling = link(str(uuid4()))
    await authority.provision(dangling)
    with pytest.raises(GraphQLOperationError) as missing:
        await authority.write(dangling)
    missing.value.require_forbidden(("commitPluginInstance",))
    edge = link(second.instance_id)
    await authority.provision(edge)
    relation = await store.commit(edge)
    reference = await authority.read(
        first.instance_id, operation="entity_reference"
    )
    assert reference == {
        "tenant_id": TENANT_ID,
        "ontology_id": sample.definition.ontology_id,
        "ontology_version": sample.definition.module_version,
        "source_revision": sample.definition.source_revision,
        "generation_id": generation,
        "symbol_key": "prism.samples::Sample",
        "symbol_kind": "entity",
    }
    await authority.denied(relation.instance_id, operation="entity_reference")
    context = await store.context(first.instance_id)
    assert {item.instance_id for item in context.instances} == {
        first.instance_id,
        second.instance_id,
        relation.instance_id,
    }
    unrelated = await upload_pengolo_file(
        authority.scenario.gateway,
        name="unrelated.txt",
        content=b"Amber unrelated item",
    )
    unlinked = require_nonempty_string_field(unrelated, "id")

    async def scoped_evidence() -> bool:
        result = await authority.scenario.gateway.execute(
            authority.scenario.uploader_token,
            """query($input:DocumentSearchInput!) {
                documentSearch(input:$input) { hits { sourceId } }
            }""",
            {
                "input": {
                    "query": "Amber",
                    "mode": "lexical",
                    "fileIds": [document, unlinked],
                }
            },
        )
        page = require_mapping(result.get("documentSearch"), "unscoped search")
        ids = {
            require_nonempty_string_field(
                require_mapping(hit, "hit"), "sourceId"
            )
            for hit in require_sequence(page.get("hits"), "hits")
        }
        return ids == {document, unlinked}

    await eventually(
        scoped_evidence,
        timeout_seconds=90,
        description="two indexed Library candidates",
    )
    assert await authority.evidence(first.instance_id) == {document}
    await authority.rejected_evidence(first.instance_id, files=(unlinked,))
    definition = await _pair_definition(authority, relation)
    known = await _project_pair(authority, relation, definition)
    await authority.scenario.spicedb.delete(second_owner)
    with pytest.raises(GraphQLOperationError) as revoked:
        await _pair_snapshot(authority, definition, known)
    revoked.value.require_forbidden(("analyticalSnapshot",))
    await authority.rejected_evidence(first.instance_id)
    await authority.denied(first.instance_id)
    await authority.denied(relation.instance_id, operation="get")
    assert await store.get(first.instance_id)
    await authority.scenario.spicedb.touch(second_owner)
    return first.instance_id


async def _upgrade_linked_records(
    store: GatewayInstances, authority: FixtureAuthority, root: str
) -> None:
    """Replace both samples and their relation in one generation transition."""
    rows = (await store.context(root)).instances
    previous = rows[0].definition
    source = ontology_source().replace('version "1.0.0"', 'version "2.0.0"')
    publication = await publish_gol_source(
        authority.scenario.gateway,
        authority.scenario.uploader_token,
        previous.ontology_id,
        source,
        expected_revision=previous.source_revision,
        expected_generation=previous.generation,
    )
    await authority.denied(root, operation="get")
    pins = {
        name: (await store.describe(name)).definition
        for name in ("Sample", "Pair")
    }
    commands = tuple(
        InstanceCommit(
            instance_id=row.instance_id,
            request_id=str(uuid4()),
            definition=pins[row.definition.symbol],
            migrate_from=row.definition,
            expected_revision=row.revision,
            body=row.body,
        )
        for row in rows
    )
    samples = tuple(c for c in commands if c.definition.symbol == "Sample")
    with pytest.raises(InstanceRejected):
        await store.migrate(InstanceMigration(replacements=samples))
    migration = InstanceMigration(replacements=commands)
    updated = await store.migrate(migration)
    assert updated == await store.migrate(migration)
    assert all(
        row.definition.generation == publication.generation
        and row.definition.module_version == "2.0.0"
        for row in updated
    )
    assert (await store.context(root)).instances == updated


async def test_plugin_instance_lifecycle() -> None:
    """Migrate a linked graph, recover it on resume and isolate a fresh install."""
    async with (
        gateway_scenario(
            approved_catalog=approved_catalog(), tenant_aliases=(_ISOLATED,)
        ) as scenario,
        httpx.AsyncClient(
            verify=gateway_tls_context(), timeout=60, trust_env=False
        ) as http,
    ):
        await scenario.spicedb.touch(
            *(
                RelationshipSpec("tenant", _ISOLATED, role, "user", UPLOADER_ID)
                for role in ("member", "administrator")
            )
        )
        app = PluginApplication(CAPABILITY, VERSION, business_context())
        installation, release = await app.activate(scenario, "ACTIVE")
        # Publish evidence before pinning the tenant revision for the
        # plugin's later compare-and-swap migration.
        graph = pipeline_fixture(scenario.tenant_id, PIPELINE_ID)
        graph["sources"] = [attachment_source(scenario.tenant_id, "E2EEntity")]
        infer, *_ = require_sequence(graph["pipeline"], "steps")
        graph["pipeline"] = [infer]
        await publish_fixture_pipeline(scenario, graph)
        publication = await publish_gol_source(
            scenario.gateway,
            scenario.uploader_token,
            business_context().ontology_id,
            ontology_source(),
        )
        file = await upload_pengolo_file(
            scenario.gateway,
            name="samples.txt",
            content=b"A Blue sample\nB Amber\n",
        )
        document = require_nonempty_string_field(file, "id")
        workspace = str(uuid4())
        owner = scenario.uploader_token
        store = app.client(http, owner, installation, workspace)
        source = await upload_fixture_text(
            scenario, b"Two color observations", "observations.txt"
        )
        authority = FixtureAuthority(scenario, installation, workspace, source)
        root = await _objects(
            store, document, publication.generation, authority, release
        )
        intent = await _vault(http, owner, installation, workspace, root, store)
        alias = await store.pseudonymize(intent, root)
        await _reservation(scenario, app, installation, http)
        await eventually(
            authority.published,
            timeout_seconds=150,
            description="verified publication of the four committed revisions",
        )
        await authority.denied(root, workspace=str(uuid4()))
        await authority.denied(root, token=scenario.outsider_token)
        await authority.denied(
            root, token=authenticated_token(UPLOADER_ID, tenant_id=_ISOLATED)
        )
        assert await store.get(root)
        await _upgrade_linked_records(store, authority, root)
        before = await store.get(root)
        revoked, _ = await app.activate(scenario, "REVOKED", installation)
        await authority.denied(root)
        resumed, _ = await app.activate(
            scenario, "ACTIVE", revoked, resume=True
        )
        assert resumed != installation
        await authority.denied(root)
        recovered = app.client(
            http, owner, installation, workspace, revision=resumed
        )
        assert await recovered.get(root) == before
        assert await recovered.pseudonymize(intent, root) == alias
        revoked, _ = await app.activate(scenario, "REVOKED", resumed)
        replacement, _ = await app.activate(scenario, "ACTIVE", revoked)
        assert replacement != installation
        fresh = app.client(http, owner, replacement, workspace)
        assert await fresh.search(InstanceSearch(symbol="Sample")) == ()
        with pytest.raises(InstanceRejected):
            await fresh.pseudonymize(intent, root)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
