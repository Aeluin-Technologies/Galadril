"""Reviewed linked migrations must return the exact complete replacement set."""

import asyncio
from collections.abc import Awaitable, Callable

import httpx
import pytest
from galadril_plugin_runtime.instances import (
    GatewayInstances,
    InstanceRejected,
    InstanceSettings,
)
from galadril_plugin_sdk.instances import (
    Instance,
    InstanceCommit,
    InstanceMigration,
)
from pydantic import JsonValue, TypeAdapter, ValidationError

_JSON = TypeAdapter(dict[str, JsonValue])


def test_atomic_upgrade_requires_distinct_identities_and_bound_responses(
    sample: Instance,
    approved: InstanceCommit,
    settings: InstanceSettings,
    credential: Callable[[], Awaitable[str]],
) -> None:
    pin = sample.definition.model_copy(
        update={
            "module_version": "2.0.0",
            "source_revision": "rev2",
            "generation": "d" * 32,
            "sha256": "e" * 64,
        }
    )
    first = approved.model_copy(
        update={
            "definition": pin,
            "migrate_from": sample.definition,
            "expected_revision": 1,
        }
    )
    second = first.model_copy(
        update={
            "instance_id": "bee44112-2646-4bc8-ac87-ebd615cdf544",
            "request_id": "bee44112-2646-4bc8-ac87-ebd615cdf545",
        }
    )
    for invalid in (
        approved,
        first.model_copy(update={"request_id": second.request_id}),
        second.model_copy(update={"request_id": first.request_id}),
        second.model_copy(update={"migrate_from": pin}),
        second.model_copy(update={"state": "retired"}),
    ):
        with pytest.raises(ValidationError):
            InstanceMigration(replacements=(first, invalid))
    plan = InstanceMigration(replacements=(first, second))
    left = sample.model_copy(update={"definition": pin, "revision": 2})
    right = left.model_copy(update={"instance_id": second.instance_id})
    responses = iter(((left,), (right, left), (left, right)))

    async def transport(request: httpx.Request) -> httpx.Response:
        data = _JSON.validate_json(request.content)
        assert "migratePluginInstances" in str(data["query"])
        variables = data["variables"]
        assert isinstance(variables, dict)
        command = variables["request"]
        assert isinstance(command, str)
        assert InstanceMigration.model_validate_json(command) == plan
        payload = ",".join(row.model_dump_json() for row in next(responses))
        return httpx.Response(
            200, json={"data": {"migratePluginInstances": f"[{payload}]"}}
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            client = GatewayInstances(settings, http, credential)
            for _ in range(2):
                with pytest.raises(InstanceRejected):
                    await client.migrate(plan)
            assert await client.migrate(plan) == (left, right)

    asyncio.run(run())
