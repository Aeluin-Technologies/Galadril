"""Adapts reviewed model factories and validation to native Scribe contracts."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import cast

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from galadril_plugin_runtime import PluginRegistry
from opentelemetry import trace
from opentelemetry.trace import StatusCode
from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError
from pydantic_ai.models import Model

from galadril_scribe.contracts import ModelConfig


def _validate_model_contract(model: object, config: object) -> None:
    if not isinstance(model, Model) or not isinstance(config, ModelConfig):
        raise ValueError("Plugin model must use native Scribe contracts")


@dataclass(frozen=True, slots=True)
class RegisteredModel:
    """Keeps provider settings in deployment code rather than run parameters."""

    model: Model
    config: ModelConfig

    def __post_init__(self) -> None:
        _validate_model_contract(self.model, self.config)


def registered_models(
    registry: PluginRegistry, client: httpx.AsyncClient
) -> dict[str, RegisteredModel]:
    result: dict[str, RegisteredModel] = {}
    for capability, factory in registry.models():
        plugin = cast(str, capability.plugin_id)
        if plugin in registry.unavailable:
            continue
        try:
            binding = factory(client)
            if not isinstance(binding, RegisteredModel):
                raise ValueError(
                    "Plugin model must use native Scribe contracts"
                )
        except Exception as error:
            registry.mark_unavailable(
                plugin,
                stage="model-initialization",
                error_type=type(error).__name__,
            )
        else:
            result[capability.id] = binding
    available = {item.id for item in registry.catalog.capabilities}
    return {
        identifier: binding
        for identifier, binding in result.items()
        if identifier in available
    }


class _ValidationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    definition: dict[str, JsonValue]


def install_validation(app: FastAPI, registry: PluginRegistry) -> None:
    """Validates through the same inventory as execution without importing handlers."""

    @app.post("/pipeline/validate")
    async def validate(request: Request) -> JSONResponse:
        body = bytearray()
        with trace.get_tracer("galadril.scribe").start_as_current_span(
            "pipeline.plugins.validate",
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                async with asyncio.timeout(10):
                    async for chunk in request.stream():
                        if len(body) + len(chunk) > 262144:
                            span.set_status(StatusCode.ERROR)
                            return JSONResponse(
                                {"error": "Pipeline definition exceeds limit"},
                                status_code=413,
                            )
                        body.extend(chunk)
                    parsed = _ValidationRequest.model_validate_json(body)
                    registry.validate_pipeline(
                        cast(dict[str, object], parsed.definition)
                    )
            except (ValueError, ValidationError, TimeoutError, RecursionError):
                span.set_status(StatusCode.ERROR)
                return JSONResponse(
                    {
                        "error": "Pipeline capabilities are unavailable or incompatible"
                    },
                    status_code=422,
                )
            return JSONResponse({"valid": True})
