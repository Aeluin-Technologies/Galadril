"""Resolve a single logical operation before releasing its bounded input."""

import asyncio
import os
import re
from pathlib import Path
from typing import Literal, Self

import galadril_ontology
import httpx
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    RemoteEffect,
)
from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    ModelExecution,
    ModelPlan,
)
from pydantic import BaseModel, ConfigDict, JsonValue, SecretStr


class ModelFailure(ValueError):
    """Safe error at a workload boundary. Never relay HTTP or validation details."""


class ModelResponse(BaseModel):
    """Bind the Gateway result to the original admission."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    execution: ModelExecution
    output: dict[str, JsonValue]


def _workload(path: Path) -> SecretStr:
    with path.open("rb") as source:
        value = source.read(33)
    if len(value) != 32:
        raise ModelFailure("Model workload identity unavailable")
    return SecretStr(value.hex())


_GATEWAYS = (
    "http://127.0.0.1:8081",
    "http://gateway:8081",
    "http://gateway.galadril.svc.cluster.local:8081",
    "https://gateway:8081",
    "https://gateway.galadril.svc.cluster.local:8081",
)


def _gateway(endpoint: str) -> str:
    """Select a compiled private service origin before attaching any identity."""
    candidate = endpoint.removesuffix("/")
    if candidate == "http://gateway":
        return "http://gateway:8081"
    for origin in _GATEWAYS:
        if candidate == origin:
            return origin
    raise ModelFailure("Model Gateway unavailable")


class ModelClient:
    """The endpoint and workload identity are installed by the operator."""

    def __init__(
        self,
        endpoint: str,
        key_file: Path,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._endpoint = _gateway(endpoint)
        self._key_file = key_file
        self._transport = transport

    @classmethod
    def configured(cls) -> Self:
        """Resolve operator settings, allowing mesh TLS termination."""
        endpoint = os.getenv("GALADRIL_MODEL_GATEWAY_URL")
        key = os.getenv("GALADRIL_MODEL_WORKLOAD_KEY_FILE")
        if not endpoint or not key:
            raise ModelFailure("Model Gateway unavailable")
        return cls(endpoint, Path(key))

    async def resolve(
        self, tenant: str, capability: str, slot: str
    ) -> ModelPlan:
        """Resolve before disclosure, then verify the exact requested scope."""
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", tenant):
            raise ModelFailure("Model tenant unavailable")
        scope: dict[str, object] = {
            "tenant": tenant,
            "capability": capability,
            "slot": slot,
        }
        try:
            async with asyncio.timeout(10), self._client() as client:
                plan = ModelPlan.model_validate_json(
                    await self._post(client, "resolve", scope)
                )
                execution = plan.execution
                if (
                    execution.tenant != tenant
                    or execution.capability != capability
                    or execution.slot != slot
                ):
                    raise ModelFailure("Model resolution unavailable")
                return plan
        except (httpx.HTTPError, TimeoutError, OSError, ValueError):
            raise ModelFailure("Model resolution unavailable") from None

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=self._transport,
            timeout=httpx.Timeout(160, connect=5),
            follow_redirects=False,
            trust_env=False,
        )

    async def execute(
        self, tenant: str, capability: str, slot: str, request: BaseModel
    ) -> ModelResponse:
        """Resolve and execute once, without retry or implicit model substitution."""
        plan = await self.resolve(tenant, capability, slot)
        return await self.invoke(plan, request)

    async def invoke(
        self,
        plan: ModelPlan,
        request: BaseModel,
        effect: tuple[RemoteEffect, float] | None = None,
    ) -> ModelResponse:
        """Dispatch the single-use admission and bind the result to that exact plan."""
        execution = plan.execution
        expected = execution
        if isinstance(request, EmbeddingInput):
            profile = plan.embedding_profile
            if profile is None:
                raise ModelFailure("Missing embedding profile")
            if request.query:
                if (
                    plan.query is None
                    or plan.query.execution.execution_id
                    != execution.execution_id
                ):
                    raise ModelFailure("Query admission unavailable")
                expected = plan.query.execution
            encoder = profile.query if request.query else profile.index
            if request.execution_id not in {None, encoder.execution_id}:
                raise ModelFailure("Embedding execution unavailable")
        try:
            async with asyncio.timeout(165), self._client() as client:
                body = await self._post(
                    client,
                    "execute",
                    {
                        "tenant": execution.tenant,
                        "slot": execution.slot,
                        "capability": execution.capability,
                        "execution": execution.model_dump(mode="json"),
                        "input": request.model_dump(mode="json"),
                    },
                    effect,
                )
                response = ModelResponse.model_validate_json(body)
                if response.execution != expected:
                    raise ModelFailure("Model execution unavailable")
                return response
        except (httpx.HTTPError, TimeoutError, OSError, ValueError):
            raise ModelFailure("Model execution unavailable") from None

    async def _post(
        self,
        client: httpx.AsyncClient,
        operation: Literal["resolve", "execute"],
        payload: dict[str, object],
        effect: tuple[RemoteEffect, float] | None = None,
    ) -> bytes:
        lease = galadril_ontology.active_gol_lease()
        if lease is not None and lease.tenant_id != payload.get("tenant"):
            raise ModelFailure("Model tenant unavailable")
        path = (
            "/internal/models/resolve"
            if operation == "resolve"
            else "/internal/models/execute"
        )
        key = await asyncio.to_thread(_workload, self._key_file)
        async with client.stream(
            "POST",
            self._endpoint + path,
            headers={
                "authorization": "Bearer " + key.get_secret_value(),
                "accept-encoding": "identity",
                **(effect[0].request_headers(effect[1]) if effect else {}),
            },
            json=payload,
        ) as response:
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity")
                != "identity"
            ):
                raise ModelFailure("Model operation unavailable")
            result = bytearray()
            async for chunk in response.aiter_bytes():
                if len(result) + len(chunk) > 4 * 1024 * 1024:
                    raise ModelFailure("Model result unavailable")
                result.extend(chunk)
            if effect:
                effect[0].confirm(
                    response.headers.get_list(EFFECT_COMPLETE_HEADER)
                )
            return bytes(result)
