"""Opaque vault references and host-authorized service use."""

import asyncio
from collections.abc import Awaitable, Callable

import httpx
import pytest
from galadril_plugin_runtime.instances import (
    GatewayInstances,
    InstanceRejected,
    InstanceSettings,
)
from galadril_plugin_sdk.frontend import VaultRequirement
from galadril_plugin_sdk.instances import Instance, VaultIntent, VaultReference
from pydantic import JsonValue, TypeAdapter, ValidationError

_JSON = TypeAdapter(dict[str, JsonValue])


def test_vault_accepts_only_opaque_references_and_distinct_intents(
    sample: Instance,
) -> None:
    secret = VaultReference(reference=sample.instance_id, revision=2)
    intent = VaultIntent(
        resource_id=sample.instance_id,
        slot="token",
        secret=secret,
        purpose="service_use",
    )
    assert sample.instance_id not in repr(intent)
    for invalid in ("read", "human_read", "create", "rotate", "delete"):
        with pytest.raises(ValidationError):
            VaultIntent.model_validate(
                {**intent.model_dump(), "purpose": invalid}
            )
    with pytest.raises(ValidationError) as error:
        VaultReference.model_validate(
            {
                "reference": sample.instance_id,
                "revision": 0,
                "value": "sensitive",
            }
        )
    assert "sensitive" not in str(error.value)


def test_pseudonymization_requires_an_exact_service_use_slot(
    sample: Instance,
    settings: InstanceSettings,
    alternate_id: str,
    credential: Callable[[], Awaitable[str]],
) -> None:
    calls: list[str] = []
    secret = VaultReference(reference=sample.instance_id, revision=1)
    intent = VaultIntent(
        resource_id=alternate_id,
        slot="token",
        secret=secret,
        purpose="service_use",
    )
    context = settings.context.model_copy(
        update={
            "vault": (
                VaultRequirement(
                    slot="token", kind="secret", purposes=("service_use",)
                ),
            )
        }
    )
    configured = settings.model_copy(update={"context": context})

    async def transport(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://gateway/plugin-vault/v1"
        assert request.headers["authorization"] == "Bearer scoped-credential"
        payload = _JSON.validate_json(request.content)
        assert payload["installation_id"] == settings.installation_id
        assert payload["workspace_id"] == settings.workspace_id
        assert payload["command"] == {
            "operation": "pseudonymize",
            "identifier": "sensitive",
            "reference": sample.instance_id,
            "revision": 1,
        }
        calls.append("vault")
        return httpx.Response(
            200,
            json={
                "reference": sample.instance_id,
                "revision": len(calls),
                "pseudonym": "A" * 43,
            },
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            with pytest.raises(InstanceRejected):
                await GatewayInstances(settings, http, credential).pseudonymize(
                    intent, "sensitive"
                )
            client = GatewayInstances(configured, http, credential)
            with pytest.raises(InstanceRejected):
                await client.pseudonymize(
                    intent.model_copy(update={"purpose": "model"}), "sensitive"
                )
            with pytest.raises(InstanceRejected):
                await client.pseudonymize(intent, "é" * 513)
            assert calls == []
            result = await client.pseudonymize(intent, "sensitive")
            assert result.pseudonym == "A" * 43 and "A" * 43 not in repr(result)
            with pytest.raises(InstanceRejected):
                await client.pseudonymize(intent, "sensitive")

    asyncio.run(run())
    assert calls == ["vault", "vault"]


def test_credential_enrollment_and_recovery_never_read_an_existing_value(
    settings: InstanceSettings,
    alternate_id: str,
    credential: Callable[[], Awaitable[str]],
) -> None:
    from pydantic import SecretStr

    context = settings.context.model_copy(
        update={
            "vault": (
                VaultRequirement(
                    slot="access",
                    kind="credential",
                    purposes=("create", "service_use"),
                ),
            )
        }
    )
    configured = settings.model_copy(update={"context": context})
    calls: list[JsonValue] = []

    async def transport(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://gateway/plugin-vault/v1"
        payload = _JSON.validate_json(request.content)
        assert payload["resource_id"] == alternate_id
        assert payload["slot"] == "access"
        calls.append(payload["command"])
        return httpx.Response(
            200, json={"reference": alternate_id, "revision": 1}
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            client = GatewayInstances(configured, http, credential)
            with pytest.raises(InstanceRejected):
                await client.enroll_credential(
                    alternate_id, "other", SecretStr("invalid")
                )
            result = await client.enroll_credential(
                alternate_id, "access", SecretStr("fixture")
            )
            assert result == await client.recover_credential(
                alternate_id, "access"
            )
            assert result == VaultReference(reference=alternate_id, revision=1)

    asyncio.run(run())
    assert calls == [
        {"operation": "create", "value": "fixture"},
        {"operation": "recover"},
    ]
