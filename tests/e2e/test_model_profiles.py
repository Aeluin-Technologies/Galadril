"""Model admission with three authenticated tenants, Registry and the real Vault."""

from uuid import uuid4

import pytest
from clients import TENANT_ID, GraphQLOperationError
from gateway_scenario import gateway_scenario
from model_admission import (
    CLOUD_TENANT,
    PRIVATE_TENANT,
    READ_PROFILE,
    activate_tenant,
    check_credentials,
    model_field,
    save_profile,
)

_RESOLVE = (
    """query{resolveModel(capability:"generation",slot:"scribe.generation")}"""
)
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _provider(provider: str) -> dict[str, str]:
    return {
        "id": "chat",
        "provider": provider,
        "auth": "bearer",
        "protocol": provider + "_chat",
        "endpoint": "https://models.example.org/v1",
        "credential": str(uuid4()),
    }


def _remote(
    connection: dict[str, str], *, slot: str | None = None
) -> dict[str, object]:
    return {
        "version": 1,
        "connections": [connection],
        "definitions": [
            {
                "id": "language",
                "model": "small",
                "capabilities": ["generation"],
                "modalities": ["text"],
                "input_schema": "messages.v1",
                "output_schema": "completion.v1",
                "max_batch": 1,
                "context": 8192,
                "streaming": False,
                "partition": "none",
                "composition": "single",
            }
        ],
        "deployments": [
            {
                "id": "chat",
                "definition": "language",
                "revision": "release-1",
                "available": True,
                "target": {"kind": "remote", "connection": "chat"},
            }
        ],
        "bindings": [
            {"capability": "generation", "slot": slot, "deployment": "chat"}
        ],
    }


async def test_profile_isolation() -> None:
    """No provider call is authorized by this administrative scenario."""
    async with gateway_scenario(
        tenant_aliases=(CLOUD_TENANT, PRIVATE_TENANT)
    ) as scenario:
        owner = await activate_tenant(scenario, TENANT_ID)
        api = await activate_tenant(scenario, CLOUD_TENANT)
        private = await activate_tenant(scenario, PRIVATE_TENANT)
        with pytest.raises(GraphQLOperationError):
            await scenario.gateway.execute(private, READ_PROFILE, {"p": True})
        await save_profile(
            scenario, owner, _remote(_provider("openai")), platform=True
        )
        for token in (owner, api, private):
            resolved = await model_field(
                scenario, token, _RESOLVE, "resolveModel"
            )
            assert resolved["origin"] == "platform"
        connection = _provider("openai")
        await save_profile(scenario, api, _remote(connection))
        await save_profile(
            scenario,
            private,
            _remote(_provider("mistral"), slot="scribe.generation"),
        )
        for token, origin in (
            (owner, "platform"),
            (api, "tenant_default"),
            (private, "tenant_binding"),
        ):
            plan = await model_field(scenario, token, _RESOLVE, "resolveModel")
            assert plan["origin"] == origin
            assert plan["remote_weights_unverified"] is True
            assert "credential" not in plan and "endpoint" not in plan
        await check_credentials(scenario, api, private, connection)
        with pytest.raises(GraphQLOperationError):
            await scenario.gateway.execute(
                api, 'query{resolveModel(capability:"ocr",slot:"unconfigured")}'
            )


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
