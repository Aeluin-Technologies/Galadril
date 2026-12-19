"""Eru generation must inherit the worker identity and use the admitted Registry slot."""

import asyncio
from pathlib import Path

import httpx
import pytest
from eru.common.managed import extraction_request, extraction_response
from fastapi import FastAPI
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_DEADLINE_HEADER,
    EFFECT_REQUEST_HEADER,
    RemoteEffect,
)
from galadril_scribe.contracts import ModelConfig, Settings
from galadril_scribe.generation import install_generation_routes
from galadril_scribe.model_gateway import RetrievalPort
from galadril_scribe.registry_generation import RegistryGeneration
from galadril_scribe.runtime import Runtime
from pydantic import JsonValue, TypeAdapter

_OBJECT = TypeAdapter(dict[str, JsonValue])
_ROUTE = "/pipeline/generate"
_TENANT = "x-galadril-model-tenant"
_EXECUTION = "x-galadril-model-execution"
_REQUEST = {
    "prompt": "Untrusted evidence",
    "schema": {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    },
    "max_tokens": 128,
}


def _headers(tenant: str) -> dict[str, str]:
    deadline = asyncio.get_running_loop().time() + 18
    return {_TENANT: tenant, **RemoteEffect().request_headers(deadline)}


def test_pipeline_route_never_uses_a_legacy_service_model() -> None:
    requests: list[str] = []

    def reject(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return httpx.Response(403)

    async def run() -> None:
        app = FastAPI()
        settings = Settings(
            gateway_tools_url="http://gateway/internal/chat/tools",
            models={
                "local": ModelConfig(
                    provider="vllm", model="local", base_url="http://vllm/v1"
                )
            },
            default_model="local",
        )
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(reject)
        ) as client:
            runtime = Runtime(settings, client)
            install_generation_routes(app, runtime)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://scribe"
            ) as api:
                rejected = await api.post(
                    _ROUTE, json=_REQUEST, headers=_headers("owner")
                )
                assert rejected.status_code == 503
                assert not requests
                assert runtime.active == 0

    asyncio.run(run())


def test_eru_generation_only_uses_the_workload_tenant(tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_bytes(b"a" * 32)
    calls: list[str] = []
    deadlines: list[int] = []
    evidence = "Alice visited Paris."
    graph = (
        '{"entities":[{"id":"a","text":"Alice","type":"PERSON"},'
        '{"id":"b","text":"Paris","type":"PLACE"}],"relations":'
        '[{"source_id":"a","target_id":"b","relation_type":"visited"}]}'
    )

    async def transport(request: httpx.Request) -> httpx.Response:
        body = _OBJECT.validate_json(request.content)
        tenant = body["tenant"]
        assert isinstance(tenant, str)
        assert body["slot"] == "scribe.generation"
        assert body["capability"] == "generation"
        model_name = "https://invalid.example" if tenant == "unsafe" else "gen"
        execution = {
            "tenant": tenant,
            "slot": "scribe.generation",
            "capability": "generation",
            "model": model_name,
            "adapter": "openai",
            "deployment": "api",
            "revision": "r1",
            "profile_revision": "a" * 32,
            "provider": "vendor",
            "remote_weights_unverified": True,
            "execution_id": "bd4c7996-71be-4b13-bb54-72960ba7f99a",
            "origin": "platform",
            "contract_sha256": "a" * 64,
        }
        if request.url.path.endswith("/resolve"):
            assert "input" not in body
            calls.append(tenant)
            return httpx.Response(
                200,
                json={
                    "execution": execution,
                    "target": {"kind": "remote"},
                    "definition": {
                        "id": "gen",
                        "model": model_name,
                        "capabilities": ["generation"],
                        "modalities": ["text"],
                        "input_schema": "text",
                        "output_schema": "text",
                        "max_batch": 1,
                        "context": 4096,
                        "streaming": False,
                        "partition": "none",
                        "composition": "single",
                    },
                },
            )
        assert body["execution"] == execution
        deadlines.append(int(request.headers[EFFECT_DEADLINE_HEADER]))
        if tenant == "eru":
            assert evidence.encode() in request.content
            assert b"entities" in request.content
            assert b"relations" in request.content
            assert _OBJECT.validate_python(body["input"])["max_tokens"] == 2048
            answer = graph
        else:
            assert b"Untrusted evidence" in request.content
            assert b"answer" in request.content
            assert _OBJECT.validate_python(body["input"])["max_tokens"] == 128
            answer = '{"answer":"grounded"}' if tenant != "other" else "invalid"
        return httpx.Response(
            200,
            json={"execution": execution, "output": {"text": answer}},
            headers={
                EFFECT_COMPLETE_HEADER: request.headers[EFFECT_REQUEST_HEADER]
            }
            if tenant != "unconfirmed"
            else {},
        )

    async def run() -> None:
        app = FastAPI()
        model = RegistryGeneration(
            RetrievalPort("http://gateway", key, httpx.MockTransport(transport))
        )
        settings = Settings(
            gateway_tools_url="http://gateway/internal/chat/tools",
            models={
                "registry": ModelConfig(
                    provider="registry", model="scribe.generation"
                )
            },
            default_model="registry",
        )
        async with httpx.AsyncClient() as client:
            runtime = Runtime(settings, client, model=model)
            install_generation_routes(app, runtime)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://scribe"
            ) as api:
                for headers in [
                    [],
                    [(_TENANT, "a"), (_TENANT, "b")],
                    [(_TENANT, "a/b")],
                ]:
                    rejected = await api.post(
                        _ROUTE, json=_REQUEST, headers=headers
                    )
                    assert rejected.status_code == 403
                for invalid in [
                    {**_REQUEST, "tenant": "forged"},
                    {
                        **_REQUEST,
                        "schema": {
                            "type": "object",
                            "properties": {
                                "a": {"$ref": "https://external.example"}
                            },
                        },
                    },
                ]:
                    rejected = await api.post(
                        _ROUTE, json=invalid, headers=_headers("owner")
                    )
                    assert rejected.status_code == 422
                absent = await api.post(
                    _ROUTE, json=_REQUEST, headers={_TENANT: "owner"}
                )
                assert absent.status_code == 422
                expired = await api.post(
                    _ROUTE,
                    json=_REQUEST,
                    headers={
                        **_headers("owner"),
                        EFFECT_DEADLINE_HEADER: "1000000000000",
                    },
                )
                assert expired.status_code == 408
                assert EFFECT_COMPLETE_HEADER not in expired.headers
                assert not calls
                owner = _headers("owner")
                good = await api.post(_ROUTE, json=_REQUEST, headers=owner)
                assert good.status_code == 200
                assert (
                    good.headers[EFFECT_COMPLETE_HEADER]
                    == owner[EFFECT_REQUEST_HEADER]
                )
                assert deadlines[0] < int(owner[EFFECT_DEADLINE_HEADER])
                receipt = _OBJECT.validate_json(good.headers[_EXECUTION])
                assert receipt["tenant"] == "owner"
                assert receipt["slot"] == "scribe.generation"
                assert "endpoint" not in receipt
                assert _OBJECT.validate_json(good.content) == {
                    "answer": "grounded"
                }
                bad = await api.post(
                    _ROUTE, json=_REQUEST, headers=_headers("other")
                )
                assert bad.status_code == 503
                assert EFFECT_COMPLETE_HEADER not in bad.headers
                assert _EXECUTION not in bad.headers
                assert "Untrusted evidence" not in bad.text
                missing = await api.post(
                    _ROUTE, json=_REQUEST, headers=_headers("unconfirmed")
                )
                assert missing.status_code == 503
                assert EFFECT_COMPLETE_HEADER not in missing.headers
                assert _EXECUTION not in missing.headers
                unsafe = await api.post(
                    _ROUTE, json=_REQUEST, headers=_headers("unsafe")
                )
                assert unsafe.status_code == 503
                assert EFFECT_COMPLETE_HEADER not in unsafe.headers
                assert _EXECUTION not in unsafe.headers
                assert "invalid.example" not in unsafe.text
                headers = _headers("eru")
                extracted = await api.post(
                    _ROUTE, json=extraction_request(evidence), headers=headers
                )
                assert extracted.status_code == 200
                assert (
                    extracted.headers[EFFECT_COMPLETE_HEADER]
                    == headers[EFFECT_REQUEST_HEADER]
                )
                assert (
                    _OBJECT.validate_json(extracted.headers[_EXECUTION])[
                        "tenant"
                    ]
                    == "eru"
                )
                assert extraction_response(
                    evidence, extracted.content
                ) == _OBJECT.validate_json(graph)
                assert calls == [
                    "owner",
                    "other",
                    "unconfirmed",
                    "unsafe",
                    "eru",
                ]
                assert runtime.active == 0

    asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
