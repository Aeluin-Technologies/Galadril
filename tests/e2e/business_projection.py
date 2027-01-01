"""Verify the exact field receipt and transfer revocation through the Scribe fixture."""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from time import perf_counter
from uuid import uuid4

import pytest
from assertions import eventually, require_json_object, require_mapping
from business_library import require_rejection
from clients import GatewayClient, GraphQLOperationError
from galadril_plugin_sdk.instances import Instance
from gateway_scenario import require_nonempty_string_field as string
from official_applications import ApplicationSession
from pengolo import GenerationFailure, completed_pengolo_generation
from pengolo_library import execute_pengolo_object_mutation


async def verify_field_projection(
    app: ApplicationSession,
    root: Instance,
    fields: tuple[str, ...],
    *,
    refresh: Callable[[], Awaitable[None]] | None = None,
    revoke_source: Callable[[bool], None] | None = None,
) -> None:
    """Exercise Gateway field consent and revocation without a live provider."""
    session = app.scenario
    view = await app.store.context(root.instance_id)
    grants = tuple(app.grant(row, "readers") for row in view.instances)
    consent = {
        "selectedFields": list(fields),
        "expectedRevision": root.revision,
        "expectedDigest": root.definition.sha256,
        "consent": True,
    }
    binding = {
        "capabilityId": app.app.capability,
        "version": app.app.version,
        "revision": app.installation,
        "workspaceId": app.selector,
        "instanceId": root.instance_id,
        "facts": consent,
    }

    async def send() -> dict[str, object]:
        # Sending reauthorizes the entire graph and persists a temporary turn.
        # Match the project API read budget without retrying this mutation.
        if refresh:
            await refresh()
        gateway = GatewayClient(read_timeout=60.0)
        try:
            return await execute_pengolo_object_mutation(
                gateway,
                "sendPengolo",
                {
                    "prompt": json.dumps(
                        dict(
                            entity_id="unused",
                            causal_entity_id="unused",
                            question="Relire le champ autorisé",
                            fact_receipt=True,
                        )
                    ),
                    "modelAlias": "fixture",
                    "temporary": True,
                    "pluginContext": binding,
                    "idempotencyKey": str(uuid4()),
                },
            )
        finally:
            await gateway.close()

    await session.spicedb.touch(*grants)
    try:
        started = perf_counter()
        await app.store.model_context(root.instance_id)
        print(
            f"E2E stage: authorized model projection nodes={len(view.instances)} ms={round((perf_counter() - started) * 1000)}",
            flush=True,
        )
        sent = await send()
        identifier = string(
            require_mapping(sent.get("generation"), "generation"), "id"
        )

        # Every temporary read rebuilds the authorized neighborhood. Avoid
        # competing with Scribe for the same checks during field delivery.
        delay = 2

        async def response() -> dict[str, object]:
            nonlocal delay
            if refresh:
                await refresh()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 12)
            if refresh:
                await refresh()
            result = await completed_pengolo_generation(
                session.gateway, identifier, temporary=True
            )
            if refresh:
                await refresh()
            return result

        page = await eventually(
            response,
            timeout_seconds=210,
            description="Temporary field projection",
            abort_on=(GenerationFailure, GraphQLOperationError),
        )
        message = require_mapping(page.get("message"), "assistant")
        payload = string(message, "text")
        expected = json.dumps(
            {
                "revision": root.revision,
                "sha256": root.definition.sha256,
                "fields": {
                    name: root.body.fields[name] for name in sorted(fields)
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        assert require_json_object(payload, "field receipt") == {
            "facts": hashlib.sha256(expected.encode()).hexdigest()
        }
        print(
            f"E2E stage: selected field delivered ms={round((perf_counter() - started) * 1000)}",
            flush=True,
        )
        if revoke_source:
            assert refresh
            revoke_source(True)
            try:
                with pytest.raises(PermissionError):
                    await send()
                with pytest.raises(PermissionError):
                    await response()
            finally:
                revoke_source(False)
            await refresh()
            print(
                "E2E stage: revoked batch source denied before repeat send and cached result",
                flush=True,
            )
    finally:
        for grant in grants:
            await session.spicedb.delete(grant)
    with pytest.raises(GraphQLOperationError) as revoked:
        await send()
    require_rejection(revoked.value, "sendPengolo")
    with pytest.raises(GraphQLOperationError) as stale:
        await completed_pengolo_generation(
            session.gateway, identifier, temporary=True
        )
    require_rejection(stale.value, "pengoloEvents")
    print(
        "E2E stage: cached Scribe replay denied after transfer revocation",
        flush=True,
    )
    assert await app.store.get(root.instance_id) == root
    print("E2E stage: model transfer revoked", flush=True)
