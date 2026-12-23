"""Isolated Gateway sessions for real-service E2E scenarios."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from assertions import (
    eventually,
    require_mapping,
    require_sequence,
)
from authentication import initialize_authentication, login_user
from clients import (
    ONTOLOGY_ID,
    OUTSIDER_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    GatewayClient,
    RelationshipSpec,
    SpiceDBProbe,
    gateway_tls_context,
    seed_users,
)
from environment import (
    ComposeEnvironment,
    ScientificSeed,
    pipeline_environment,
    runfile,
)
from gol_authoring import publish_gol_source


def require_graphql_object_field(
    data: Mapping[str, object], name: str
) -> dict[str, object]:
    """Returns one required GraphQL object field."""
    return require_mapping(data.get(name), f"GraphQL {name}")


def require_nonempty_string_field(data: Mapping[str, object], name: str) -> str:
    """Returns one required string field with a precise failure."""
    value = data.get(name)
    if not isinstance(value, str) or not value:
        raise AssertionError(f"{name} must be a non-empty string")
    return value


async def _authorize_fixture_principals(spicedb: SpiceDBProbe) -> None:
    """Seeds only the identities and ownership absent from public APIs."""
    await spicedb.touch(
        RelationshipSpec("tenant", TENANT_ID, "member", "user", UPLOADER_ID),
        RelationshipSpec(
            "tenant", TENANT_ID, "administrator", "user", UPLOADER_ID
        ),
        RelationshipSpec("tenant", TENANT_ID, "member", "user", OUTSIDER_ID),
        RelationshipSpec(
            "ontology",
            f"{TENANT_ID}/{ONTOLOGY_ID}",
            "parent",
            "tenant",
            TENANT_ID,
        ),
        RelationshipSpec(
            "ontology",
            f"{TENANT_ID}/{ONTOLOGY_ID}",
            "owner",
            "user",
            UPLOADER_ID,
        ),
    )


async def provision_document_contract(
    gateway: GatewayClient,
    spicedb: SpiceDBProbe,
    token: str,
    tenant: str = TENANT_ID,
) -> None:
    """Publish the approved bundle and explicitly grant each logical destination."""
    ontology = "galadril.ingestion"
    await eventually(
        lambda: gateway.gol_authoring_ready(token),
        timeout_seconds=90.0,
        description="document contract authoring",
    )
    publication = await publish_gol_source(
        gateway,
        token,
        ontology,
        (
            (
                "ingestion.gol",
                runfile("infrastructure/gol/ingestion.gol").read_text(
                    encoding="utf-8"
                ),
            ),
        ),
    )
    listing = await gateway.execute(
        token,
        "query { golOntologies(limit:100){ontologyId status activeGeneration} }",
    )
    records = [
        require_mapping(entry, "published GOL record")
        for entry in require_sequence(
            listing.get("golOntologies"), "GOL catalog"
        )
    ]
    record = next(
        entry for entry in records if entry.get("ontologyId") == ontology
    )
    assert record.get("status") == "published"
    assert record.get("activeGeneration") == publication.generation
    ontology_id = f"{tenant}/{ontology}"
    grants = [
        RelationshipSpec("ontology", ontology_id, "editor", "user", UPLOADER_ID)
    ]
    for scope, symbol in (
        ("library", "LibraryDocument"),
        ("project", "ProjectDocument"),
        ("temporary", "TemporaryDocument"),
    ):
        source = f"{tenant}/ingestion/{scope}"
        grants.append(
            RelationshipSpec("raw", source, "parent", "tenant", tenant)
        )
        for instance in ("__schema", f"ingestion:{scope}"):
            key = "-".join(
                part.encode().hex()
                for part in (tenant, ontology, symbol, instance)
            )
            grants.extend(
                (
                    RelationshipSpec(
                        "gol_resource", key, "scope", "tenant", tenant
                    ),
                    RelationshipSpec(
                        "gol_resource", key, "ontology", "ontology", ontology_id
                    ),
                )
            )
            if instance != "__schema":
                grants.append(
                    RelationshipSpec(
                        "gol_resource", key, "source", "raw", source
                    )
                )
                grants.append(
                    RelationshipSpec(
                        "gol_resource", key, "writers", "user", UPLOADER_ID
                    )
                )
            for actor in (
                (UPLOADER_ID, OUTSIDER_ID)
                if scope == "project" and tenant == TENANT_ID
                else (UPLOADER_ID,)
            ):
                if instance == "__schema":
                    grants.append(
                        RelationshipSpec(
                            "gol_resource",
                            key,
                            "metadata_readers",
                            "user",
                            actor,
                        )
                    )
                else:
                    grants.append(
                        RelationshipSpec("raw", source, "reader", "user", actor)
                    )
                    grants.append(
                        RelationshipSpec(
                            "gol_resource", key, "readers", "user", actor
                        )
                    )
        if scope == "project" and tenant == TENANT_ID:
            grants.append(
                RelationshipSpec(
                    "ontology", ontology_id, "reader", "user", OUTSIDER_ID
                )
            )
    await spicedb.touch(*grants)
    for instance, permission in (
        ("__schema", "describe"),
        ("ingestion:library", "write"),
    ):
        assert await spicedb.allowed(
            resource_type="gol_resource",
            resource_id="-".join(
                part.encode().hex()
                for part in (tenant, ontology, "LibraryDocument", instance)
            ),
            permission=permission,
            user_id=UPLOADER_ID,
        ), permission
    catalog = await gateway.execute(
        token, "query { uploadDestinations { scope } }"
    )
    assert any(
        require_mapping(item, "destination").get("scope") == "library"
        for item in require_sequence(
            catalog.get("uploadDestinations"), "destinations"
        )
    ), "published Library destination missing from Gateway"


@dataclass(frozen=True, slots=True)
class GatewayScenario:
    """Holds the clients and principals backed by one Compose project."""

    environment: ComposeEnvironment
    gateway: GatewayClient
    spicedb: SpiceDBProbe
    uploader_token: str
    outsider_token: str
    tenant_id: str = TENANT_ID


@asynccontextmanager
async def gateway_scenario(
    *,
    scientific_seed: ScientificSeed | None = None,
    tenant_aliases: tuple[str, ...] = (),
    models: bool = False,
    scribe_plugins: tuple[str, ...] = (),
    approved_catalog: bytes | None = None,
    qualification_key: Path | Literal["lexical"] | None = None,
    synthetic_legal: bool = False,
) -> AsyncGenerator[GatewayScenario, None]:
    """Issues real identity tokens and installs only the fixture bootstrap grants."""
    async with pipeline_environment(
        scientific_seed=scientific_seed,
        scribe_plugins=scribe_plugins,
        approved_catalog=approved_catalog,
        qualification_key=qualification_key,
        synthetic_legal=synthetic_legal,
    ) as environment:
        gateway = GatewayClient()
        spicedb = SpiceDBProbe()
        try:
            await eventually(
                environment.authentication_ready,
                timeout_seconds=90.0,
                description="identity migrations and public Studio readiness",
            )
            await seed_users()
            initialize_authentication(
                environment.identity_request,
                "https://127.0.0.1:18080",
                POSTGRES_DSN,
                gateway_tls_context(),
            )
            uploader_token = await login_user(UPLOADER_ID)
            outsider_token = await login_user(OUTSIDER_ID)
            for tenant in tenant_aliases:
                await login_user(UPLOADER_ID, tenant)
            await eventually(
                lambda: (
                    gateway.ready(uploader_token)
                    if models
                    else gateway.execute(uploader_token, "query { __typename }")
                ),
                timeout_seconds=90.0,
                description="authenticated Gateway readiness",
            )
            await _authorize_fixture_principals(spicedb)
            if models or approved_catalog is not None:
                await provision_document_contract(
                    gateway, spicedb, uploader_token
                )
            yield GatewayScenario(
                environment, gateway, spicedb, uploader_token, outsider_token
            )
        finally:
            await gateway.close()


async def provision_fixture_administrator(
    scenario: GatewayScenario, user_id: str
) -> None:
    """Creates an administrator without running the unrelated retail ingestion."""
    result = await scenario.gateway.execute(
        scenario.uploader_token,
        """

        mutation CreateFixtureAdministrator($userId: String!) { administration {
          createUser(userId: $userId, isActive: true)
        }}
        """,
        {"userId": user_id},
    )
    assert (
        require_graphql_object_field(result, "administration").get("createUser")
        is True
    )
    await scenario.spicedb.touch(
        RelationshipSpec("tenant", TENANT_ID, "administrator", "user", user_id)
    )
    await login_user(user_id)


async def revoke_fixture_admin(scenario: GatewayScenario) -> None:
    """Drops the uploader's bootstrap role while retaining their ordinary membership."""
    await scenario.spicedb.delete(
        RelationshipSpec(
            "tenant", TENANT_ID, "administrator", "user", UPLOADER_ID
        )
    )
