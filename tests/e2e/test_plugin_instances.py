"""Install Prism with a separate activation and exercise real Gateway boundaries."""

import asyncio
import base64
import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

import httpx
import psycopg
import pytest
from assertions import eventually, require_mapping, require_sequence
from clients import (
    GATEWAY_URL,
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
    InstanceSettings,
)
from galadril_plugin_sdk.instances import (
    Assertion,
    DefinitionPin,
    Instance,
    InstanceBody,
    InstanceCommit,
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
from pengolo_library import upload_pengolo_file
from pipeline_ingestion import upload_fixture_text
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


async def _activate(
    scenario: GatewayScenario,
    state: Literal["ACTIVE", "REVOKED"],
    expected: str | None = None,
) -> tuple[str, str]:
    catalog = await scenario.gateway.execute(
        scenario.uploader_token, "query { pluginMarketplace }"
    )
    raw = catalog["pluginMarketplace"]
    cards = (
        TypeAdapter(JsonValue).validate_json(raw)
        if isinstance(raw, str)
        else raw
    )
    (item,) = require_sequence(cards, "approved releases")
    card = require_mapping(item, "Prism")
    assert card["capabilityId"] == CAPABILITY and card["version"] == VERSION
    assert card.get("revision") == expected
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
                "capabilityId": CAPABILITY,
                "capabilityVersion": VERSION,
                "state": state,
                "expectedActivationRevision": expected,
                "expectedReleaseSha256": require_nonempty_string_field(
                    card, "releaseSha256"
                ),
            }
        },
    )
    receipt = require_graphql_object_field(
        require_graphql_object_field(response, "administration"),
        "setExecutableCapabilityActivation",
    )
    assert receipt["state"] == state
    return (
        require_nonempty_string_field(receipt, "activationRevision"),
        require_nonempty_string_field(card, "releaseSha256"),
    )


def _client(
    transport: httpx.AsyncClient,
    token: str,
    installation: str,
    workspace: str,
) -> GatewayInstances:
    async def credential() -> str:
        return token

    return GatewayInstances(
        InstanceSettings(
            gateway_url=GATEWAY_URL,
            tenant_id=TENANT_ID,
            actor_id=UPLOADER_ID,
            capability_id=CAPABILITY,
            version=VERSION,
            installation_id=installation,
            workspace_id=workspace,
            context=business_context(),
            timeout_seconds=60.0,
        ),
        transport,
        credential,
    )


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
        identity = json.dumps(
            [
                UPLOADER_ID,
                self.installation,
                self.workspace,
                command.instance_id,
            ],
            separators=(",", ":"),
        ).encode()
        pin = command.definition
        resource = "-".join(
            part.encode().hex()
            for part in (
                TENANT_ID,
                pin.ontology_id,
                pin.symbol,
                "instance:" + hashlib.sha256(identity).hexdigest(),
            )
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
) -> None:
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
    await authority.scenario.spicedb.delete(second_owner)
    await authority.denied(first.instance_id)
    await authority.denied(relation.instance_id, operation="get")
    assert await store.get(first.instance_id)
    await authority.scenario.spicedb.touch(second_owner)
    return first.instance_id


async def test_plugin_instance_lifecycle() -> None:
    """Use one compiled generation across writes, then invalidate the installation."""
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
        installation, release = await _activate(scenario, "ACTIVE")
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
        store = _client(http, owner, installation, workspace)
        source = await upload_fixture_text(
            scenario, b"Two color observations", "observations.txt"
        )
        authority = FixtureAuthority(scenario, installation, workspace, source)
        root = await _objects(
            store, document, publication.generation, authority, release
        )
        await _vault(http, owner, installation, workspace, root, store)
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
        revoked, _ = await _activate(scenario, "REVOKED", installation)
        await authority.denied(root)
        replacement, _ = await _activate(scenario, "ACTIVE", revoked)
        assert replacement != installation
        fresh = _client(http, owner, replacement, workspace)
        assert await fresh.search(InstanceSearch(symbol="Sample")) == ()


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
