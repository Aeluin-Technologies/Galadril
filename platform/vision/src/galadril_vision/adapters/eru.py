"""One tenant-bound Eru extraction through Scribe under a live GOL transfer."""

import asyncio

import httpx
from eru.common.managed import extraction_request, extraction_response
from galadril_ontology import protected_gol_effect
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_WINDOW_SECONDS,
    RemoteEffect,
)
from galadril_pipeline.model_contracts import ModelExecution
from pydantic import JsonValue, TypeAdapter

from galadril_vision.application.errors import CommandProcessingError

_ORIGINS = frozenset(
    {
        "http://127.0.0.1:8092",
        "http://scribe:8091",
        "http://scribe.galadril.svc.cluster.local:8091",
    }
)
_OBJECT = TypeAdapter(dict[str, JsonValue])


def _execution(headers: httpx.Headers, tenant: str) -> ModelExecution:
    values = headers.get_list("x-galadril-model-execution")
    if len(values) != 1 or len(values[0]) > 2048 or not values[0].isascii():
        raise CommandProcessingError("Invalid Eru execution")
    execution = ModelExecution.model_validate_json(values[0])
    if (
        execution.tenant != tenant
        or execution.slot != "scribe.generation"
        or execution.capability != "generation"
    ):
        raise CommandProcessingError("Unbound Eru execution")
    return execution


async def extract_eru(
    endpoint: str,
    tenant: str,
    target: object,
    text: object,
) -> dict[str, JsonValue]:
    """Release one validated graph only after terminal evidence from Scribe."""
    if (
        endpoint not in _ORIGINS
        or not isinstance(text, str)
        or not isinstance(target, str)
    ):
        raise CommandProcessingError("Invalid Eru transfer")
    payload = extraction_request(text)
    remote = RemoteEffect()
    deadline = asyncio.get_running_loop().time() + EFFECT_WINDOW_SECONDS
    async with (
        asyncio.timeout_at(deadline),
        protected_gol_effect(
            operation="transfer",
            target=target,
            tenant_id=tenant,
            destination="llm",
            purpose="extraction",
            remote_effect=remote,
        ),
        httpx.AsyncClient(follow_redirects=False, trust_env=False) as client,
        client.stream(
            "POST",
            endpoint + "/pipeline/generate",
            json=payload,
            headers={
                "x-galadril-model-tenant": tenant,
                "accept-encoding": "identity",
                **remote.request_headers(deadline),
            },
            timeout=EFFECT_WINDOW_SECONDS,
        ) as response,
    ):
        if (
            response.status_code != 200
            or response.headers.get("content-encoding", "identity")
            != "identity"
        ):
            raise CommandProcessingError("Eru transfer unavailable")
        body = bytearray()
        async for part in response.aiter_bytes():
            if len(body) + len(part) > 1048576:
                raise CommandProcessingError("Eru response too large")
            body.extend(part)
        remote.confirm(response.headers.get_list(EFFECT_COMPLETE_HEADER))
        execution = _execution(response.headers, tenant)
        graph = extraction_response(text, bytes(body))

    return {
        "prediction": graph,
        "confidence": 1.0,
        "raw_modality": "text",
        "model_name": execution.model,
        "model_version": execution.revision,
        "model_execution": _OBJECT.validate_json(execution.model_dump_json()),
        "error": None,
    }
