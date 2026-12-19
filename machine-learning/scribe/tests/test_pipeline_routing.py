"""Native routing shares Scribe models and bounds failures without tool access."""

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Never

import httpx
import pytest
from galadril_pipeline.branching import RoutingDecision
from galadril_scribe.contracts import ModelConfig, Settings
from galadril_scribe.runtime import create_app
from pydantic import SecretStr
from pydantic_ai.exceptions import ModelAPIError, ModelHTTPError
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from scribe_fixture_runtime import FixtureRuntime as Runtime

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
async def service() -> AsyncIterator[Runtime]:
    settings = Settings(
        gateway_tools_url="http://gateway/internal/chat/tools",
        models={
            "local": ModelConfig(model="local", base_url="http://local/v1"),
            "api": ModelConfig(
                provider="openai",
                model="remote",
                api_key=SecretStr("test-only"),
            ),
        },
        default_model="local",
    )

    def reject_gateway_request(_request: httpx.Request) -> Never:
        pytest.fail("Native routing must not call Gateway tools")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(reject_gateway_request)
    ) as client:
        runtime = Runtime(
            settings,
            client,
            model=TestModel(custom_output_args={"branch": "legal"}),
        )
        try:
            yield runtime
        finally:
            await runtime.documents.close()


def payload(**updates: object) -> dict[str, object]:
    return {
        "text": "Document to classify",
        "labels": ["legal", "general"],
        "instructions": "Choose a branch",
        "model_alias": "local",
        **updates,
    }


async def request(
    service: Runtime,
    body: dict[str, object],
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(service)),
        base_url="http://scribe",
    ) as api:
        return await api.post("/pipeline/route", json=body, headers=headers)


async def test_expired_transfer_never_admits_a_routing_model(
    service: Runtime,
) -> None:
    primary = service.models["local"]
    fallback = service.models["api"]
    assert isinstance(primary, TestModel)
    assert isinstance(fallback, TestModel)

    expired = str(time.time_ns() // 1_000_000 - 1)
    result = await request(
        service, payload(), headers={"x-galadril-effect-deadline": expired}
    )

    assert result.status_code == 408
    assert service.active == 0
    assert primary.last_model_request_parameters is None
    assert fallback.last_model_request_parameters is None


@pytest.mark.parametrize("alias", ["local", "api"])
async def test_pipeline_routing_uses_the_same_models_as_scribe(
    alias: str, service: Runtime
) -> None:
    result = await request(service, payload(model_alias=alias))
    assert result.status_code == 200
    assert RoutingDecision.model_validate_json(
        result.content
    ) == RoutingDecision(branch="legal", model_alias=alias, fallback=False)
    assert service.active == 0


async def test_removed_model_cannot_select_a_remaining_scribe_model(
    service: Runtime,
) -> None:
    service.models.pop("local")
    service.settings.models.pop("local")
    result = await request(service, payload())
    assert result.status_code == 503
    assert isinstance(service.models["api"], TestModel)
    assert service.models["api"].last_model_request_parameters is None
    assert service.active == 0


@pytest.mark.parametrize("status", [404, 410, 429, 503])
async def test_provider_unavailability_never_uses_a_legacy_fallback(
    status: int, service: Runtime
) -> None:
    calls: list[str] = []

    def unavailable(_messages: list[ModelMessage], _info: AgentInfo) -> Never:
        calls.append("local")
        raise ModelHTTPError(
            status, "removed-model", body={"error": "private-provider-detail"}
        )

    service.models["local"] = FunctionModel(unavailable)
    result = await request(service, payload(fallback_models=["api"]))
    assert result.status_code == 503
    assert isinstance(service.models["api"], TestModel)
    assert service.models["api"].last_model_request_parameters is None
    assert calls == ["local"]
    assert "private-provider-detail" not in result.text


async def test_no_remaining_model_fails_closed_without_leaking_provider_errors(
    service: Runtime,
) -> None:
    service.models.clear()
    result = await request(service, payload())
    assert result.status_code == 503
    assert service.active == 0


async def test_invalid_branch_does_not_route_or_try_another_model(
    service: Runtime,
) -> None:
    service.models["local"] = TestModel(
        custom_output_args={"branch": "invented"}
    )
    result = await request(service, payload())
    assert result.status_code == 502
    assert "invented" not in result.text
    assert service.active == 0
    assert isinstance(service.models["api"], TestModel)
    assert service.models["api"].last_model_request_parameters is None


async def test_fallback_removed_during_a_request_does_not_crash_or_leave_capacity_reserved(
    service: Runtime,
) -> None:
    def unavailable(_messages: list[ModelMessage], _info: AgentInfo) -> Never:
        service.models.pop("api")
        raise ModelHTTPError(404, "removed-model")

    service.models["local"] = FunctionModel(unavailable)
    result = await request(service, payload(fallback_models=["api"]))
    assert result.status_code == 503
    assert service.active == 0


async def test_model_timeout_cancels_without_calling_the_paid_alias(
    service: Runtime,
) -> None:
    cancelled = asyncio.Event()

    async def slow(_messages: list[ModelMessage], _info: AgentInfo) -> Never:
        try:
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        pytest.fail("The model call must be cancelled before completion")

    service.models["local"] = FunctionModel(slow)
    result = await request(
        service, payload(fallback_models=["api"], timeout_seconds=0.1)
    )
    assert result.status_code == 503
    assert isinstance(service.models["api"], TestModel)
    assert service.models["api"].last_model_request_parameters is None
    assert cancelled.is_set()
    assert service.active == 0


async def test_explicit_fallback_policy_does_not_try_unlisted_models(
    service: Runtime,
) -> None:
    service.models.pop("local")
    result = await request(service, payload(fallback_models=["not-installed"]))
    assert result.status_code == 503
    assert service.active == 0


async def test_empty_fallback_list_disables_automatic_model_substitution(
    service: Runtime,
) -> None:
    service.models.pop("local")
    result = await request(service, payload(fallback_models=[]))
    assert result.status_code == 503


async def test_unavailable_model_adapter_refuses_without_leaking_its_error(
    service: Runtime,
) -> None:
    def unavailable(_messages: list[ModelMessage], _info: AgentInfo) -> Never:
        raise ModelAPIError("local", "private-config-details")

    service.models["local"] = FunctionModel(unavailable)
    result = await request(service, payload())
    assert result.status_code == 503
    assert isinstance(service.models["api"], TestModel)
    assert service.models["api"].last_model_request_parameters is None
    assert "private-config-details" not in result.text


async def test_one_attempt_even_with_a_larger_catalog(
    service: Runtime,
) -> None:
    calls: list[str] = []

    def unavailable(_messages: list[ModelMessage], _info: AgentInfo) -> Never:
        calls.append("attempt")
        raise ModelHTTPError(404, "removed")

    for alias in ("local", "api", "another", "last"):
        service.settings.models[alias] = service.settings.models[
            "local"
        ].model_copy()
        service.models[alias] = FunctionModel(unavailable)
    result = await request(service, payload())
    assert result.status_code == 503
    assert len(calls) == 1
    assert service.active == 0


async def test_routing_uses_the_shared_scribe_concurrency_budget(
    service: Runtime,
) -> None:
    service.active = service.settings.max_concurrent_runs
    result = await request(service, payload())
    assert result.status_code == 429
    assert service.active == service.settings.max_concurrent_runs


@pytest.mark.parametrize("status", [401, 403])
async def test_provider_authorization_failure_is_terminal(
    status: int, service: Runtime
) -> None:
    fallback = service.models["api"]
    assert isinstance(fallback, TestModel)

    def denied(_messages: list[ModelMessage], _info: AgentInfo) -> Never:
        raise ModelHTTPError(status, "local", body="secret")

    service.models["local"] = FunctionModel(denied)
    result = await request(service, payload(fallback_models=["api"]))
    assert result.status_code == 503
    assert "secret" not in result.text
    assert fallback.last_model_request_parameters is None
    assert service.active == 0


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))


async def test_protected_routing_never_confirms_or_falls_back_after_unknown_provider_outcome(
    service: Runtime,
) -> None:
    import time

    from fastapi import FastAPI
    from galadril_scribe.routing import install_pipeline_routes

    fallback = service.models["api"]
    assert isinstance(fallback, TestModel)
    called: list[str] = []

    async def unavailable(
        _messages: list[ModelMessage], _info: AgentInfo
    ) -> Never:
        called.append("local")
        raise TimeoutError("provider outcome unknown")

    service.models["local"] = FunctionModel(unavailable)
    app = FastAPI()
    install_pipeline_routes(app, service)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://scribe"
    ) as client:
        response = await client.post(
            "/pipeline/route",
            json=payload(fallback_models=["api"]),
            headers={
                "x-galadril-effect-request-id": "d" * 32,
                "x-galadril-effect-deadline": str(
                    time.time_ns() // 1_000_000 + 3000
                ),
            },
        )
    assert response.status_code == 503
    assert "x-galadril-effect-complete-id" not in response.headers
    assert called == ["local"]
    assert fallback.last_model_request_parameters is None
