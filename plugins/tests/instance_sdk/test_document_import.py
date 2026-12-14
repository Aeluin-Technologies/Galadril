"""An import binds one declared source revision to a new document qualification."""

import asyncio
from collections.abc import Awaitable, Callable

import httpx
import pytest
from galadril_plugin_runtime.instances import (
    GatewayInstances,
    InstanceRejected,
    InstanceSettings,
)
from galadril_plugin_sdk.frontend import BusinessContext, DocumentImportRule
from galadril_plugin_sdk.instances import (
    DocumentImport,
    Instance,
    InstanceCommit,
)
from pydantic import ValidationError


def test_import_must_be_declared_and_target_an_entity(
    settings: InstanceSettings,
    sample: Instance,
    approved: InstanceCommit,
    credential: Callable[[], Awaitable[str]],
) -> None:
    rule = DocumentImportRule(
        capability_id="external.input.collect",
        version="1",
        symbol="Item",
        target="Sample",
    )
    pinned = DocumentImportRule.model_validate(
        {**rule.model_dump(), "source_digest_field": "sha256"}
    )
    assert pinned.source_digest_field == "sha256"
    for field in ("", "nested.field", "x" * 129):
        with pytest.raises(ValidationError):
            DocumentImportRule.model_validate(
                {**rule.model_dump(), "source_digest_field": field}
            )
    context = settings.context.model_copy(update={"document_imports": (rule,)})
    for invalid in (
        {"documents": False},
        {"roots": ("Other",)},
        {"document_imports": (rule, rule)},
        {"document_imports": (rule, pinned)},
    ):
        with pytest.raises(ValidationError):
            BusinessContext.model_validate({**context.model_dump(), **invalid})
    source = DocumentImport(
        capability_id=rule.capability_id,
        version=rule.version,
        revision=approved.request_id,
        instance_id=approved.request_id,
        expected_revision=2,
        definition=sample.definition.model_copy(update={"symbol": "Item"}),
    )
    command = approved.model_copy(update={"document_import": source})
    with pytest.raises(ValidationError):
        InstanceCommit.model_validate(
            {**command.model_dump(), "expected_revision": 1}
        )
    calls: list[bytes] = []

    async def transport(request: httpx.Request) -> httpx.Response:
        calls.append(request.content)
        return httpx.Response(
            200,
            json={"data": {"commitPluginInstance": sample.model_dump_json()}},
        )

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as http:
            with pytest.raises(InstanceRejected):
                await GatewayInstances(settings, http, credential).commit(
                    command
                )
            assert not calls
            client = GatewayInstances(
                settings.model_copy(update={"context": context}),
                http,
                credential,
            )
            assert await client.commit(command) == sample
            assert len(calls) == 1 and b"document_import" in calls[0]

    asyncio.run(run())
