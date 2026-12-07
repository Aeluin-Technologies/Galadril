"""Exercise the resource resolver through the live GOL client contract."""

import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from galadril_ontology import (
    GatewayGolClient,
    GolDenied,
    GolRequest,
    GolRuntimeManager,
    GolUnavailable,
)
from galadril_ontology.effect_deadline import EFFECT_REQUEST_HEADER
from galadril_scribe.plugin_retrieval import (
    ResourceCandidate,
    ResourceCapability,
    ResourceLookup,
    ResourceResolver,
    ResourceResolverBinding,
    RuntimeReply,
)
from pydantic import JsonValue, TypeAdapter

_SYMBOL = "signalprobe.resource::Evidence"
_CAPABILITY = ResourceCapability(
    capability_id="signalprobe.retrieval.rank",
    capability_version="7.2.1",
    artifact_sha256="a" * 64,
)
_REQUEST = GolRequest(
    tenantId="tenant-a",
    pipelineId="pipeline",
    pipelineRevisionId="revision",
    blockId="resolve",
    sourceObjectId="raw:tenant-a/item",
)
_BINDING = ResourceResolverBinding(
    tenant_id="tenant-a",
    pipeline_id="pipeline",
    revision_id="revision",
    block_id="resolve",
    capability=_CAPABILITY,
    transfer_symbol=_SYMBOL,
)
_CANDIDATES = tuple(
    ResourceCandidate(alias=alias, source_object_id=_REQUEST.source_object_id)
    for alias in ("one", "two")
)
_LOOKUP = ResourceLookup(query="two", candidates=_CANDIDATES)
_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class _Runtime:
    """Model the isolated supervisor's response without granting plugin authority."""

    identity = _CAPABILITY

    def __init__(self) -> None:
        self.calls: list[dict[str, JsonValue]] = []
        self.matches: tuple[str, ...] = ("two",)
        self.completion_count = 1
        self.extra: dict[str, JsonValue] = {}

    async def resolve(
        self, payload: bytes, headers: dict[str, str]
    ) -> RuntimeReply:
        self.calls.append(_JSON_OBJECT.validate_json(payload))
        request_ids = (headers[EFFECT_REQUEST_HEADER],) * self.completion_count
        return RuntimeReply(
            payload=json.dumps(
                {"aliases": self.matches, **self.extra}
            ).encode(),
            completed_request_ids=request_ids,
        )


class _Gateway:
    def __init__(self) -> None:
        self.requests: list[dict[str, JsonValue]] = []
        self.allowed = True
        self.settle = True

    def respond(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["x-galadril-gol-worker-key"] == (b"k" * 32).hex()
        body = _JSON_OBJECT.validate_json(request.content)
        assert body["sourceObjectId"] == _REQUEST.source_object_id
        assert body["pipelineRevisionId"] == _REQUEST.pipeline_revision_id
        assert body["tenantId"] == _REQUEST.tenant_id
        self.requests.append(body)
        if request.url.path.endswith("/runtime"):
            return httpx.Response(
                200,
                json={
                    "tenantId": _REQUEST.tenant_id,
                    "ontologyId": "signalprobe.resource",
                    "ontologyVersion": "1.0.0",
                    "sourceRevision": "source-revision",
                    "generationId": "generation-one",
                    "contextId": "fixture-context",
                    "symbols": [
                        {
                            "key": _SYMBOL,
                            "name": "Evidence",
                            "kind": "entity",
                            "version": "1",
                        }
                    ],
                },
            )
        if body.get("completion"):
            return httpx.Response(200, json={"allowed": self.settle})
        assert body["effects"] == [
            {
                "operation": "transfer",
                "target": _SYMBOL,
                "destination": "llm",
                "purpose": "extraction",
            }
        ]
        return httpx.Response(
            200,
            json={
                "allowed": self.allowed,
                "permit": "fixture-permit",
                "receipts": [None],
            },
        )


type _Components = tuple[ResourceResolver, _Runtime, _Gateway]


@pytest.fixture
async def components(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Components]:
    runtime = _Runtime()
    gateway = _Gateway()
    key = tmp_path / "key"
    key.write_bytes(b"k" * 32)
    client = GatewayGolClient("https://gateway.invalid", worker_key_path=key)
    transport = httpx.MockTransport(gateway.respond)
    async with httpx.AsyncClient(transport=transport) as connection:
        monkeypatch.setattr(client, "_client", connection)
        yield (
            ResourceResolver(GolRuntimeManager(client), runtime),
            runtime,
            gateway,
        )


@pytest.mark.anyio
async def test_resolver_holds_live_effect_and_projects_only_opaque_aliases(
    components: _Components,
) -> None:
    resolver, runtime, gateway = components
    selected = await resolver.resolve(
        _REQUEST, _BINDING, _LOOKUP, admission="fixture-admission"
    )
    assert selected == (_CANDIDATES[1],)
    assert runtime.calls == [{"query": "two", "aliases": ["one", "two"]}]
    assert [entry.get("succeeded") for entry in gateway.requests] == [
        None,
        None,
        True,
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "substitution",
    [
        "tenant",
        "source",
        "revision",
        "version",
        "artifact",
        "missing-admission",
        "denied",
    ],
)
async def test_resolver_does_not_dispatch_without_exact_scope(
    components: _Components, substitution: str
) -> None:
    resolver, runtime, gateway = components
    binding = _BINDING
    lookup = _LOOKUP
    admission = "fixture-admission"
    if substitution == "tenant":
        binding = _BINDING.model_copy(update={"tenant_id": "tenant-b"})
    elif substitution == "revision":
        binding = _BINDING.model_copy(update={"revision_id": "other-revision"})
    elif substitution == "source":
        foreign = ResourceCandidate(
            alias="two", source_object_id="raw:tenant-b/item"
        )
        lookup = ResourceLookup(
            query="two", candidates=(_CANDIDATES[0], foreign)
        )
    elif substitution in {"version", "artifact"}:
        runtime.identity = ResourceCapability(
            capability_id=_CAPABILITY.capability_id,
            capability_version="8.0.0"
            if substitution == "version"
            else _CAPABILITY.capability_version,
            artifact_sha256="b" * 64
            if substitution == "artifact"
            else _CAPABILITY.artifact_sha256,
        )
    elif substitution == "missing-admission":
        admission = ""
    else:
        gateway.allowed = False

    with pytest.raises(GolDenied):
        await resolver.resolve(_REQUEST, binding, lookup, admission=admission)
    assert runtime.calls == []
    assert len(gateway.requests) == (2 if substitution == "denied" else 0)


@pytest.mark.anyio
@pytest.mark.parametrize("aliases", [("foreign",), ("two", "two")])
async def test_resolver_rejects_an_invalid_selection_after_confirming_termination(
    components: _Components, aliases: tuple[str, ...]
) -> None:
    resolver, runtime, gateway = components
    runtime.matches = aliases
    with pytest.raises(GolDenied):
        await resolver.resolve(
            _REQUEST, _BINDING, _LOOKUP, admission="fixture-admission"
        )
    assert gateway.requests[-1].get("succeeded") is False


@pytest.mark.anyio
@pytest.mark.parametrize("completion_count", [0, 2])
async def test_resolver_does_not_finalize_without_exact_terminal_evidence(
    components: _Components, completion_count: int
) -> None:
    resolver, runtime, gateway = components
    runtime.completion_count = completion_count

    with pytest.raises(GolUnavailable):
        await resolver.resolve(
            _REQUEST, _BINDING, _LOOKUP, admission="fixture-admission"
        )
    assert len(gateway.requests) == 2


@pytest.mark.anyio
async def test_resolver_rejects_claims_of_privilege_in_plugin_results(
    components: _Components,
) -> None:
    resolver, runtime, gateway = components
    runtime.extra = {
        "authorized": True,
        "source_object_id": _REQUEST.source_object_id,
    }
    with pytest.raises(GolDenied):
        await resolver.resolve(
            _REQUEST, _BINDING, _LOOKUP, admission="fixture-admission"
        )
    assert gateway.requests[-1].get("succeeded") is False


@pytest.mark.anyio
async def test_resolver_does_not_return_selection_if_gateway_refuses_settlement(
    components: _Components,
) -> None:
    resolver, runtime, gateway = components
    gateway.settle = False
    with pytest.raises(GolDenied):
        await resolver.resolve(
            _REQUEST, _BINDING, _LOOKUP, admission="fixture-admission"
        )
    assert len(runtime.calls) == 1
    assert gateway.requests[-1].get("succeeded") is True


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
