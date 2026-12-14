"""Exact review and admission of isolated worker output."""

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
    Assertion,
    Instance,
    InstanceBody,
    InstanceCommit,
    InstanceProposal,
)
from pydantic import JsonValue, TypeAdapter, ValidationError

_JSON = TypeAdapter(dict[str, JsonValue])


def test_proposals_cannot_choose_scope_or_expose_data_in_validation_failures(
    sample: Instance, approved: InstanceCommit
) -> None:
    assert "sensitive" not in repr(approved)
    for extra in (
        "tenant_id",
        "actor_id",
        "definition",
        "workspace_id",
        "expected_revision",
        "request_id",
    ):
        with pytest.raises(ValidationError) as error:
            InstanceProposal.model_validate(
                {"symbol": "Sample", "body": sample.body, extra: "sensitive"}
            )
        assert "sensitive" not in str(error.value)
    for document in ("z" * 32, sample.instance_id, "a" * 31):
        with pytest.raises(ValidationError):
            InstanceBody(documents=(document,))
    with pytest.raises(ValidationError):
        InstanceBody(roles={"linked": (sample.instance_id.upper(),)})
    with pytest.raises(ValidationError):
        InstanceBody(roles={"linked": (sample.instance_id, sample.instance_id)})
    duplicate = Assertion(field="value", document="a" * 32)
    with pytest.raises(ValidationError):
        InstanceBody(
            fields={"value": "x"},
            documents=(duplicate.document,),
            assertions=(duplicate, duplicate),
        )
    with pytest.raises(ValidationError):
        InstanceBody(fields={"name": "a" * 65536})


def test_worker_output_requires_exact_review_before_gateway_commit(
    sample: Instance,
    approved: InstanceCommit,
    settings: InstanceSettings,
    alternate_id: str,
    credential: Callable[[], Awaitable[str]],
) -> None:
    calls: list[dict[str, JsonValue]] = []

    async def transport(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer scoped-credential"
        assert "cookie" not in request.headers
        data = _JSON.validate_json(request.content)
        assert "commitPluginInstance" in str(data["query"])
        variables = data["variables"]
        assert isinstance(variables, dict)
        calls.append(variables)
        return httpx.Response(
            200,
            json={"data": {"commitPluginInstance": sample.model_dump_json()}},
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport), headers={"cookie": "bad"}
        ) as http:
            client = GatewayInstances(settings, http, credential)
            candidate: dict[str, JsonValue] = {
                "symbol": "Sample",
                "body": _JSON.validate_json(sample.body.model_dump_json()),
            }
            for invalid in (
                {**candidate, "symbol": "Other"},
                {**candidate, "body": {}},
                {**candidate, "request_id": alternate_id},
            ):
                with pytest.raises(InstanceRejected):
                    await client.commit_proposal(
                        {"algorithm_results": {"key": invalid}},
                        output_key="key",
                        approved=approved,
                    )
            assert not calls
            result = await client.commit_proposal(
                {"algorithm_results": {"key": candidate}},
                output_key="key",
                approved=approved,
            )
            assert result == sample

    asyncio.run(run())
    assert len(calls) == 1
    assert calls[0]["revision"] == settings.installation_id
    assert calls[0]["workspaceId"] == settings.workspace_id
    command = calls[0]["request"]
    assert isinstance(command, str)
    assert InstanceCommit.model_validate_json(command) == approved


def test_timeout_and_cancellation_during_credential_refresh_never_dispatch(
    sample: Instance, approved: InstanceCommit, settings: InstanceSettings
) -> None:
    async def transport(request: httpx.Request) -> httpx.Response:
        pytest.fail("No network call without a current credential")

    async def wait() -> str:
        await asyncio.Event().wait()
        return "late"

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            limited = settings.model_copy(update={"timeout_seconds": 0.005})
            client = GatewayInstances(limited, http, wait)
            with pytest.raises(InstanceRejected):
                await client.get(sample.instance_id)
            pending = asyncio.create_task(client.commit(approved))
            await asyncio.sleep(0)
            pending.cancel()
            with pytest.raises(asyncio.CancelledError):
                await pending

    asyncio.run(run())


def test_project_projection_rejects_personal_and_cross_tenant_records(
    sample: Instance,
    settings: InstanceSettings,
    credential: Callable[[], Awaitable[str]],
) -> None:
    project = InstanceSettings.model_validate(
        {**settings.model_dump(), "workspace_kind": "project"}
    )
    selector = f"project:{settings.workspace_id}"
    shared = sample.model_copy(update={"actor_id": selector})
    responses = iter(
        [
            shared,
            sample,
            shared.model_copy(update={"tenant_id": "unrelated"}),
            shared.model_copy(update={"workspace_id": sample.instance_id}),
        ]
    )

    async def transport(request: httpx.Request) -> httpx.Response:
        data = _JSON.validate_json(request.content)
        assert "pluginContext" in str(data["query"])
        variables = data["variables"]
        assert isinstance(variables, dict)
        assert variables["workspaceId"] == selector
        assert variables["revision"] == settings.current_revision
        return httpx.Response(
            200,
            json={"data": {"pluginContext": next(responses).model_dump_json()}},
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            client = GatewayInstances(project, http, credential)
            assert await client.get(sample.instance_id) == shared
            for _ in range(3):
                with pytest.raises(InstanceRejected):
                    await client.get(sample.instance_id)

    asyncio.run(run())
