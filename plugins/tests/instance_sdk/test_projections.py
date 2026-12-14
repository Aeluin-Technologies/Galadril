"""Fresh, scoped contexts and exact or associative reads."""

import asyncio
import json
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
    InstanceGraphSearch,
    InstanceHit,
    InstanceSearch,
)
from pydantic import JsonValue, TypeAdapter, ValidationError

_JSON = TypeAdapter(dict[str, JsonValue])


def _projection(nodes: list[dict[str, JsonValue]]) -> bytes:
    context = json.dumps({"version": 1, "instances": nodes})
    return json.dumps({"data": {"pluginContext": context}}).encode()


@pytest.mark.parametrize(
    "failure",
    [
        "redirect",
        "foreign",
        "wrong_actor",
        "wrong_installation",
        "wrong_workspace",
        "oversized",
        "revoked",
        "malformed",
        "extra",
        "duplicate",
        "generation",
        "fingerprint",
    ],
)
def test_model_context_revalidates_all_nodes_on_every_read(
    failure: str,
    sample: Instance,
    settings: InstanceSettings,
    alternate_id: str,
    credential: Callable[[], Awaitable[str]],
) -> None:
    calls: list[str] = []

    async def transport(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "gateway"
        assert b"model_context" in request.content
        calls.append("read")
        record = _JSON.validate_json(sample.model_dump_json())
        nodes = [record]
        if len(calls) == 2:
            if failure == "redirect":
                return httpx.Response(
                    307, headers={"location": "https://other"}
                )
            if failure == "oversized":
                return httpx.Response(
                    200, content=b" " * (9 * 1024 * 1024) + _projection(nodes)
                )
            if failure == "revoked":
                return httpx.Response(
                    200, json={"data": {}, "errors": [{"message": "sensitive"}]}
                )
            if failure == "malformed":
                return httpx.Response(200, content=b"sensitive")
            if failure == "duplicate":
                nodes.append(record)
            elif failure in {"generation", "fingerprint"}:
                pin = _JSON.validate_json(sample.definition.model_dump_json())
                if failure == "generation":
                    pin["generation"] = "d" * 32
                else:
                    pin["sha256"] = "c" * 64
                nodes.append(
                    {**record, "instance_id": alternate_id, "definition": pin}
                )
            else:
                key = {
                    "foreign": "tenant_id",
                    "wrong_actor": "actor_id",
                    "wrong_installation": "installation_id",
                    "wrong_workspace": "workspace_id",
                    "extra": "unrequested",
                }[failure]
                nodes.append(
                    {
                        **record,
                        "instance_id": alternate_id,
                        key: sample.instance_id,
                    }
                )
        return httpx.Response(200, content=_projection(nodes))

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport), follow_redirects=True
        ) as http:
            client = GatewayInstances(settings, http, credential)
            assert (
                await client.model_context(sample.instance_id)
            ).instances == (sample,)
            with pytest.raises(InstanceRejected) as error:
                await client.model_context(sample.instance_id)
            assert "sensitive" not in str(error.value)

    asyncio.run(run())
    assert len(calls) == 2


def test_full_page_accounts_for_graphql_string_escaping(
    sample: Instance,
    settings: InstanceSettings,
    credential: Callable[[], Awaitable[str]],
) -> None:
    """A pair of JSON encodings can double the serialized GOL body size."""
    context = settings.context.model_copy(update={"max_nodes": 64})
    configured = settings.model_copy(update={"context": context})
    record = _JSON.validate_json(sample.model_dump_json())
    record["body"] = {"fields": {"name": "\\" * 32_000}}
    rows = [
        {**record, "instance_id": f"bee44112-2646-4bc8-ac87-{index:012x}"}
        for index in range(64)
    ]

    async def transport(request: httpx.Request) -> httpx.Response:
        response = httpx.Response(
            200, json={"data": {"pluginContext": json.dumps(rows)}}
        )
        assert 4 * 1024 * 1024 < len(response.content) < 9 * 1024 * 1024
        return response

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            client = GatewayInstances(configured, http, credential)
            page = await client.search(
                InstanceSearch(symbol="Sample", limit=64)
            )
            assert len(page) == 64
            assert all(row.body.fields["name"] == "\\" * 32_000 for row in page)

    asyncio.run(run())


def test_search_never_expands_a_declared_limit(
    settings: InstanceSettings, credential: Callable[[], Awaitable[str]]
) -> None:
    async def transport(request: httpx.Request) -> httpx.Response:
        pytest.fail("over-limit query must fail before dispatch")

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            with pytest.raises(InstanceRejected):
                await GatewayInstances(settings, http, credential).search(
                    InstanceSearch(symbol="Sample", limit=3)
                )

    asyncio.run(run())


def test_authorized_read_operations_keep_cursor_and_schema_pin(
    sample: Instance,
    settings: InstanceSettings,
    alternate_id: str,
    credential: Callable[[], Awaitable[str]],
) -> None:
    operations: list[JsonValue] = []

    async def transport(request: httpx.Request) -> httpx.Response:
        message = _JSON.validate_json(request.content)
        variables = message["variables"]
        assert isinstance(variables, dict)
        wire = variables["request"]
        assert isinstance(wire, str)
        query = _JSON.validate_json(wire)
        operation = query["operation"]
        operations.append(operation)
        row = _JSON.validate_json(sample.model_dump_json())
        data: JsonValue
        if operation == "describe":
            data = {
                "definition": row["definition"],
                "schema": {
                    "key": "neutral.inventory::Sample",
                    "name": "Sample",
                    "kind": "entity",
                    "properties": [
                        {"name": "name", "key": "name", "type_name": "String"}
                    ],
                    "roles": [],
                    "references": [],
                },
            }
        elif operation == "search":
            assert query["after"] == alternate_id
            data = [row]
        elif operation == "get":
            data = row
        else:
            data = {"version": 1, "instances": [row]}
        return httpx.Response(
            200, json={"data": {"pluginContext": json.dumps(data)}}
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            client = GatewayInstances(settings, http, credential)
            assert (
                await client.describe("Sample")
            ).definition == sample.definition
            assert await client.get(sample.instance_id) == sample
            assert await client.search(
                InstanceSearch(
                    symbol="Sample",
                    fields={"name": "sensitive"},
                    after=alternate_id,
                )
            ) == (sample,)
            assert (await client.context(sample.instance_id)).instances == (
                sample,
            )
            with pytest.raises(InstanceRejected):
                await client.search(
                    InstanceSearch(
                        symbol="Sample",
                        fields={"name": "different"},
                        after=alternate_id,
                    )
                )

    asyncio.run(run())
    assert operations == ["describe", "get", "search", "context", "search"]


def test_graph_search_rejects_scores_and_duplicate_hits(
    sample: Instance,
    settings: InstanceSettings,
    credential: Callable[[], Awaitable[str]],
) -> None:
    spaces = ("a" * 64, "b" * 64)
    graph = InstanceGraphSearch(
        instance_id=sample.instance_id,
        query="origin",
        space_ids=spaces,
        limit=2,
    )
    for selected in ((), spaces * 2, spaces[:1] * 2, ("x" * 64,)):
        with pytest.raises(ValidationError):
            InstanceGraphSearch(
                instance_id=sample.instance_id,
                query="origin",
                space_ids=selected,
            )
    hit = InstanceHit(instance_id=sample.instance_id, revision=2, rank=1)
    data = _JSON.validate_json(hit.model_dump_json())
    replies = iter(
        [[data], [{**data, "score": 0.9}], [data, {**data, "rank": 2}]]
    )

    async def transport(request: httpx.Request) -> httpx.Response:
        envelope = _JSON.validate_json(request.content)
        variables = envelope["variables"]
        assert isinstance(variables, dict)
        payload = variables["request"]
        assert isinstance(payload, str)
        assert _JSON.validate_json(payload) == {
            "operation": "graph_search",
            "query": "origin",
            "instance_id": sample.instance_id,
            "space_ids": list(spaces),
            "limit": 2,
        }
        return httpx.Response(
            200, json={"data": {"pluginContext": json.dumps(next(replies))}}
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            client = GatewayInstances(settings, http, credential)
            assert await client.graph_search(graph) == (hit,)
            for _ in range(2):
                with pytest.raises(InstanceRejected):
                    await client.graph_search(graph)

    asyncio.run(run())


def test_resumed_installation_uses_new_epoch_for_unchanged_data(
    sample: Instance,
    settings: InstanceSettings,
    alternate_id: str,
    credential: Callable[[], Awaitable[str]],
) -> None:
    """An activation is a live request precondition, never a data selector."""
    data = _JSON.validate_json(settings.model_dump_json())
    data["activation_revision"] = alternate_id
    resumed = InstanceSettings.model_validate_json(json.dumps(data))

    async def transport(request: httpx.Request) -> httpx.Response:
        variables = _JSON.validate_json(request.content)["variables"]
        assert isinstance(variables, dict)
        assert variables["revision"] == alternate_id
        return httpx.Response(
            200, json={"data": {"pluginContext": sample.model_dump_json()}}
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            client = GatewayInstances(resumed, http, credential)
            assert await client.get(sample.instance_id) == sample

    asyncio.run(run())


def test_exact_search_requires_the_selected_identity(
    settings: InstanceSettings,
    sample: Instance,
    alternate_id: str,
    credential: Callable[[], Awaitable[str]],
) -> None:
    async def transport(request: httpx.Request) -> httpx.Response:
        payload = _JSON.validate_json(request.content)
        variables = payload["variables"]
        assert isinstance(variables, dict)
        wire = variables["request"]
        assert isinstance(wire, str)
        assert _JSON.validate_json(wire)["instance_id"] == sample.instance_id
        wrong = sample.model_copy(update={"instance_id": alternate_id})
        return httpx.Response(
            200,
            json={
                "data": {"pluginContext": "[" + wrong.model_dump_json() + "]"}
            },
        )

    async def run() -> None:
        query = InstanceSearch(symbol="Sample", instance_id=sample.instance_id)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            with pytest.raises(InstanceRejected):
                await GatewayInstances(settings, http, credential).search(query)

    asyncio.run(run())
