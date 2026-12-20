"""Model admission with three authenticated tenants, Registry and the real Vault."""

import json
import secrets
from collections.abc import Awaitable, Callable

import httpx
import pytest
from clients import (
    GATEWAY_URL,
    UPLOADER_ID,
    GatewayClient,
    GraphQLOperationError,
    RelationshipSpec,
    authenticated_token,
    gateway_tls_context,
)
from gateway_scenario import (
    GatewayScenario,
    require_nonempty_string_field,
)
from pydantic import JsonValue, TypeAdapter

_JSON = TypeAdapter(dict[str, JsonValue])
CLOUD_TENANT = "isolated_e2e_tenant"
PRIVATE_TENANT = "other_tenant"
READ_PROFILE = "query($p:Boolean!){modelProfile(platform:$p)}"
_SAVE = """mutation($p:Boolean!,$profile:String!,$head:String){
saveModelProfile(platform:$p,profile:$profile,expected:$head)}"""


async def activate_tenant(scenario: GatewayScenario, tenant: str) -> str:
    """Create the tenant through the API after binding its bootstrap administrator."""
    await scenario.spicedb.touch(
        RelationshipSpec("tenant", tenant, "member", "user", UPLOADER_ID),
        RelationshipSpec(
            "tenant", tenant, "administrator", "user", UPLOADER_ID
        ),
    )
    token = authenticated_token(UPLOADER_ID, tenant_id=tenant)
    await scenario.gateway.execute(
        token,
        """mutation($files:[GolSourceFileInput!]!){
        saveGolOntology(ontologyId:"e2e.models",displayName:"Models",files:$files){
          summary { sourceRevision }
        }}""",
        {
            "files": [
                {
                    "path": "main.gol",
                    "text": 'ontology e2e.models version "1.0.0" {}',
                }
            ]
        },
    )
    return token


async def model_field(
    scenario: GatewayScenario,
    token: str,
    query: str,
    field: str,
    **variables: object,
) -> dict[str, JsonValue]:
    """Decode a model operation whose top-level GraphQL field is a JSON string."""
    data = await scenario.gateway.execute(token, query, variables)
    return _JSON.validate_json(require_nonempty_string_field(data, field))


async def save_profile(
    scenario: GatewayScenario,
    token: str,
    profile: dict[str, object],
    *,
    platform: bool = False,
) -> None:
    """Save once using the live head, then require a stale writer to fail."""
    view = await model_field(
        scenario, token, READ_PROFILE, "modelProfile", p=platform
    )
    variables = {
        "p": platform,
        "profile": json.dumps(profile),
        "head": view["revision"],
    }
    writer = GatewayClient(read_timeout=905.0)
    try:
        data = await writer.execute(token, _SAVE, variables)
        saved = _JSON.validate_json(
            require_nonempty_string_field(data, "saveModelProfile")
        )
        assert saved["revision"] and saved["profile"]
        with pytest.raises(GraphQLOperationError):
            await writer.execute(token, _SAVE, variables)
    finally:
        await writer.close()
    assert saved == await model_field(
        scenario, token, READ_PROFILE, "modelProfile", p=platform
    )


async def check_credentials(
    scenario: GatewayScenario,
    token: str,
    other: str,
    connection: dict[str, str],
    *,
    authorized: Callable[[], Awaitable[None]] | None = None,
    after_rotation: Callable[[], Awaitable[None]] | None = None,
    capability: str = "embedding",
) -> None:
    """Check independent ownership, rotation, stale writes and immediate revocation."""
    marker = (
        secrets.token_urlsafe(32)
        if authorized is None
        else scenario.environment.model_marker(capability)
    )
    async with httpx.AsyncClient(
        verify=gateway_tls_context(), trust_env=False
    ) as client:

        async def submit(session: str, **fields: object) -> httpx.Response:
            return await client.post(
                GATEWAY_URL.removesuffix("/graphql") + "/model-credentials/v1",
                headers={"Authorization": "Bearer " + session},
                json={"platform": False, "connection": connection, **fields},
            )

        receipt = await submit(token, secret=marker)
        receipt.raise_for_status()
        assert _JSON.validate_json(receipt.content) == {
            "reference": connection["credential"],
            "revision": 1,
        }
        assert (await submit(other)).status_code == 403
        if authorized is not None:
            await authorized()
        replacement = (
            scenario.environment.model_marker("rotated-" + capability)
            if after_rotation is not None
            else secrets.token_urlsafe(32)
        )
        rotated = await submit(token, secret=replacement, expected_revision=1)
        assert _JSON.validate_json(rotated.content)["revision"] == 2
        assert (await submit(token, expected_revision=1)).status_code == 403
        if after_rotation is not None:
            await after_rotation()
        (await submit(token, expected_revision=2)).raise_for_status()
        assert (await submit(token)).status_code == 403
        await scenario.environment.check_model_redaction(marker)
        if after_rotation is not None:
            await scenario.environment.check_model_redaction(replacement)
