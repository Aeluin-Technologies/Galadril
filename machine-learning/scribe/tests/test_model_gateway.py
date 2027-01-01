"""Authenticated model port. Identical concurrent slots must retain tenant identity."""

import asyncio
import hashlib
import json
from pathlib import Path

import httpx
import pytest
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from galadril_scribe.contracts import ModelConfig, RunRequest, Settings
from galadril_scribe.model_gateway import RetrievalPort, model_tenant
from galadril_scribe.registry_generation import RegistryGeneration
from galadril_scribe.retrieval_contracts import (
    EmbedTexts,
)
from galadril_scribe.runtime import Runtime
from pydantic import JsonValue, SecretStr, TypeAdapter
from pydantic_ai import Agent

_BODY = TypeAdapter(dict[str, JsonValue])


@pytest.mark.parametrize(
    "receipt", ("query", "index", "foreign", "changed_plan")
)
def test_query_receipt_uses_the_effective_encoder_and_original_admission(
    tmp_path: Path, receipt: str
) -> None:
    key = tmp_path / "key"
    key.write_bytes(b"b" * 32)
    ticket = "bd4c7996-71be-4b13-bb54-72960ba7f99a"
    foreign = "bd4c7996-71be-4b13-bb54-72960ba7f99b"

    def encoder(name: str, identity: str) -> Encoder:
        return Encoder.declare_remote(
            model=name,
            revision="v1",
            remote_identity_sha256=identity,
            modalities=("text",),
            preprocessing="plain",
            tokenizer="provider",
            pooling="provider",
            normalization="l2",
            parameters={"dimensions": "2"},
            instruction="",
        )

    profile = EmbeddingProfile.create(
        query=encoder("query", "a" * 64),
        index=encoder("index", "b" * 64),
        dimension=2,
        metric="cosine",
    )

    def execution(role: str, identifier: str) -> dict[str, object]:
        return {
            "tenant": "tenant_a",
            "slot": "document.embedding",
            "capability": "embedding",
            "model": role,
            "adapter": "openai_embeddings",
            "deployment": role,
            "revision": "v1",
            "profile_revision": "a" * 32,
            "provider": "openai",
            "remote_weights_unverified": True,
            "execution_id": identifier,
            "origin": "tenant_default",
            "contract_sha256": "a" * 64,
        }

    def route(role: str, identifier: str) -> dict[str, object]:
        return {
            "execution": execution(role, identifier),
            "target": {"kind": "remote"},
            "definition": {
                "id": role,
                "model": role,
                "capabilities": ["embedding"],
                "modalities": ["text"],
                "input_schema": "text",
                "output_schema": "embedding",
                "max_batch": 1,
                "context": 4096,
                "streaming": False,
                "partition": "none",
                "composition": "single",
            },
        }

    async def transport(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/resolve"):
            return httpx.Response(
                200,
                json={
                    **route("index", ticket),
                    "embedding_profile": profile.model_dump(mode="json"),
                    "query": route(
                        "query",
                        foreign if receipt == "changed_plan" else ticket,
                    ),
                },
            )
        assert receipt != "changed_plan"
        body = _BODY.validate_json(request.content)
        assert body["execution"] == execution("index", ticket)
        return httpx.Response(
            200,
            json={
                "execution": execution(
                    "index" if receipt == "index" else "query",
                    foreign if receipt == "foreign" else ticket,
                ),
                "output": {
                    "profile_id": profile.query.execution_id,
                    "encoder": profile.query.model_dump(mode="json"),
                    "vectors": [[1.0, 0.0]],
                },
            },
        )

    port = RetrievalPort("http://gateway", key, httpx.MockTransport(transport))
    body = EmbedTexts(
        texts=("hello",), query=True, execution_id=profile.query.execution_id
    )
    with model_tenant("tenant_a"):
        if receipt == "query":
            assert asyncio.run(port.embed(body)).encoder == profile.query
        else:
            with pytest.raises(ValueError, match="unavailable"):
                asyncio.run(port.embed(body))


@pytest.mark.parametrize(
    "endpoint",
    (
        "https://external.example",
        "http://gateway:8000",
        "http://gateway:8081/path",
    ),
)
def test_workload_rejects_untrusted_broker_origins(
    tmp_path: Path, endpoint: str
) -> None:
    with pytest.raises(ValueError, match="unavailable"):
        RetrievalPort(endpoint, tmp_path / "key")


@pytest.mark.parametrize("size", (0, 31, 33, 64))
def test_invalid_workload_identity_never_leaves_the_process(
    tmp_path: Path, size: int
) -> None:
    key = tmp_path / "key"
    key.write_bytes(b"a" * size)

    async def transport(request: httpx.Request) -> httpx.Response:
        raise AssertionError("Invalid workload attempted model resolution")

    port = RetrievalPort(
        "http://gateway:8081", key, httpx.MockTransport(transport)
    )
    with (
        model_tenant("tenant_a"),
        pytest.raises(ValueError, match="unavailable"),
    ):
        asyncio.run(port.scores("query", ("document",)))


def test_workload_resolution_cannot_cross_tenants(tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_bytes(bytes.fromhex("b" * 64))
    calls: list[str] = []

    async def transport(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer " + "b" * 64
        assert request.url.path == "/internal/models/resolve"
        assert b"private" not in request.content
        body = _BODY.validate_json(request.content)
        tenant = body["tenant"]
        assert isinstance(tenant, str)
        calls.append(tenant)
        await asyncio.sleep(0)
        return httpx.Response(403, content=b"private diagnostics")

    port = RetrievalPort(
        "http://gateway:8081", key, httpx.MockTransport(transport)
    )

    async def exercise(tenant: str) -> None:
        with (
            model_tenant(tenant),
            pytest.raises(ValueError, match="unavailable"),
        ):
            await port.embed(EmbedTexts(texts=("private",)))
        with pytest.raises(ValueError, match="tenant"):
            await port.embed(EmbedTexts(texts=("private",)))

    async def run() -> None:
        await asyncio.gather(exercise("tenant_a"), exercise("tenant_b"))

    asyncio.run(run())
    assert sorted(calls) == ["tenant_a", "tenant_b"]


def test_service_without_workload_identity_never_contacts_an_ambient_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GALADRIL_MODEL_GATEWAY_URL", raising=False)
    monkeypatch.delenv("GALADRIL_MODEL_WORKLOAD_KEY_FILE", raising=False)
    monkeypatch.setenv("SCRIBE_OPENAI_API_KEY", "synthetic-legacy-key")
    monkeypatch.setenv(
        "SCRIBE_MODELS", '{"legacy":{"provider":"openai","model":"old"}}'
    )
    monkeypatch.setenv("SCRIBE_DEFAULT_MODEL", "legacy")
    monkeypatch.setenv(
        "SCRIBE_GATEWAY_TOOLS_URL", "http://gateway/internal/chat/tools"
    )

    async def run() -> None:
        async with httpx.AsyncClient() as client:
            runtime = Runtime(
                Settings(
                    gateway_tools_url="http://gateway/internal/chat/tools"
                ),
                client,
            )
            assert not runtime.models
            assert not runtime.settings.openai_api_key
            assert not runtime.documents.recognition_model
            with pytest.raises(ValueError):
                runtime.select_model_options(None)

    asyncio.run(run())


def test_broker_never_infers_openai_for_structured_extraction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = tmp_path / "key"
    key.write_bytes(b"b" * 32)
    monkeypatch.setenv("GALADRIL_MODEL_GATEWAY_URL", "http://gateway")
    monkeypatch.setenv("GALADRIL_MODEL_WORKLOAD_KEY_FILE", str(key))
    settings = Settings(
        gateway_tools_url="http://gateway/internal/chat/tools",
        models={
            "registry": ModelConfig(
                provider="registry", model="scribe.generation"
            )
        },
        default_model="registry",
        openai_api_key=SecretStr("synthetic-legacy-key"),
        document_remote_relations=True,
    )

    async def transport(request: httpx.Request) -> httpx.Response:
        pytest.fail("No unconfigured document model may receive a request")

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(transport)
        ) as client:
            runtime = Runtime(settings, client)
            assert isinstance(
                runtime.documents.recognition_model, RegistryGeneration
            )
            assert (
                runtime.documents.recognition_model.model_name
                == "document.extraction"
            )
            assert runtime.settings.openai_api_key is None
            assert runtime.documents.knowledge is None
            for remote in (True, False):
                secured = Runtime(
                    settings.model_copy(
                        update={
                            "document_model_cache": str(tmp_path),
                            "models": {
                                "legacy": ModelConfig(
                                    provider="openai", model="old"
                                )
                            },
                            "default_model": "legacy",
                            "document_extraction_model": "legacy",
                            "document_remote_relations": remote,
                        }
                    ),
                    client,
                )
                assert set(secured.models) == {"registry"}
                assert secured.documents.knowledge is None
                assert isinstance(
                    secured.documents.recognition_model, RegistryGeneration
                )
                with pytest.raises(ValueError):
                    secured.select_model_options("legacy", None)

    asyncio.run(run())


def test_generation_uses_the_admitted_slot_and_keeps_instructions(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError):
        ModelConfig(
            provider="registry",
            model="scribe.generation",
            base_url="https://invalid",
        )
    with pytest.raises(ValueError):
        ModelConfig(
            provider="registry",
            model="scribe.generation",
            api_key=SecretStr("invalid"),
        )
    key = tmp_path / "key"
    key.write_bytes(bytes.fromhex("a" * 64))
    calls: list[str] = []
    execution = {
        "tenant": "tenant_a",
        "slot": "scribe.generation",
        "capability": "generation",
        "model": "gen",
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

    async def transport(request: httpx.Request) -> httpx.Response:
        body = _BODY.validate_json(request.content)
        assert body["tenant"] == "tenant_a"
        assert body["slot"] == "scribe.generation"
        calls.append(request.url.path)
        if request.url.path.endswith("/resolve"):
            assert "input" not in body
            return httpx.Response(
                200,
                json={
                    "execution": execution,
                    "target": {"kind": "remote"},
                    "definition": {
                        "id": "gen",
                        "model": "gen",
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
        assert b"secret-workload" not in request.content
        if len(calls) == 4:
            assert b"hello" in request.content
            return httpx.Response(
                200, json={"execution": execution, "output": {"text": "reply"}}
            )
        assert body["input"] == {
            "messages": [
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": "hello"},
            ],
            "max_tokens": 60,
            "temperature": 0.0,
        }
        return httpx.Response(
            200, json={"execution": execution, "output": {"text": "answer"}}
        )

    async def run() -> None:
        model = RegistryGeneration(
            RetrievalPort("http://gateway", key, httpx.MockTransport(transport))
        )
        with model_tenant("tenant_a"):
            result = await Agent(model, instructions="be brief").run(
                "hello", model_settings={"max_tokens": 60}
            )
            assert result.output == "answer"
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
                request = RunRequest(
                    prompt="hello",
                    capability=SecretStr("secret-workload".ljust(64, "a")),
                )
                with pytest.raises(ValueError):
                    runtime.select_model(
                        request.model_copy(update={"web_search": True})
                    )
                chunks = [chunk async for chunk in runtime.stream(request)]
                assert chunks[-1].kind == "completed"
                assert (
                    "".join(
                        item.content
                        for item in chunks
                        if item.kind == "content"
                    )
                    == "reply"
                )

    asyncio.run(run())
    assert calls == ["/internal/models/resolve", "/internal/models/execute"] * 2


@pytest.mark.parametrize(
    "failure",
    (
        "none",
        "foreign",
        "remote",
        "tampered",
        "revoked",
        "short",
        "linked",
        "linked_parent",
        "unapproved_mount",
        "parallel",
    ),
)
def test_private_projection_requires_verified_binding_and_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    from galadril_scribe.model_gateway import model_identity
    from galadril_scribe.private_context import PrivateContextProcessor
    from galadril_scribe.redaction import RedactionFailure, RedactionRuntime

    def digest(value: bytes) -> str:
        return hashlib.sha256(value).hexdigest()

    names = (
        "gliner_config.json",
        "model.safetensors",
        "config.json",
        "tokenizer_config.json",
        "spm.model",
    )
    assets = {name: digest(name.encode()) for name in names}
    weights = digest(
        json.dumps(assets, sort_keys=True, separators=(",", ":")).encode()
    )
    root = tmp_path / "platform" / weights
    root.mkdir(parents=True)
    for name in names:
        (root / name).write_bytes(name.encode())
    if failure == "tampered":
        (root / "model.safetensors").write_bytes(b"invalid")
    if failure in ("linked", "linked_parent"):
        redirected = root if failure == "linked" else root.parent
        location = redirected.rename(tmp_path / "outside")
        redirected.symlink_to(location, target_is_directory=True)
    key = tmp_path / "key"
    key.write_bytes(b"a" * 32)
    if failure != "unapproved_mount":
        monkeypatch.setattr(
            "galadril_scribe.private_context._SNAPSHOT_ROOT", str(tmp_path)
        )
    monkeypatch.setenv("GALADRIL_MODEL_ARTIFACT_ROOT", str(tmp_path))
    execution = {
        "tenant": "tenant_a" if failure != "foreign" else "tenant_b",
        "slot": "document.privacy",
        "capability": "scientific",
        "model": "detector",
        "adapter": "gliner",
        "deployment": "detector",
        "revision": "v1",
        "profile_revision": "a" * 32,
        "provider": "private",
        "remote_weights_unverified": failure == "remote",
        "execution_id": "bd4c7996-71be-4b13-bb54-72960ba7f99a",
        "origin": "platform",
        "contract_sha256": "a" * 64,
    }
    calls: list[str] = []

    async def transport(request: httpx.Request) -> httpx.Response:
        assert b"classified" not in request.content
        current = execution
        if failure == "parallel":
            tenant = model_identity()
            current = dict(
                execution,
                tenant=tenant,
                execution_id="bd4c7996-71be-4b13-bb54-72960ba7f99" + tenant[-1],
            )
            body = _BODY.validate_json(request.content)
            if request.url.path.endswith("/resolve"):
                assert body["tenant"] == tenant
            else:
                assert isinstance(body["execution"], dict)
                assert body["execution"]["tenant"] == tenant
                assert (
                    body["execution"]["execution_id"] == current["execution_id"]
                )
        calls.append(request.url.path.rsplit("/", 1)[-1])
        if request.url.path.endswith("/resolve"):
            return httpx.Response(
                200,
                json={
                    "execution": current,
                    "target": {"kind": "remote"}
                    if failure == "remote"
                    else {
                        "kind": "private",
                        "runtime": "gliner",
                        "artifact": {
                            "weights": weights,
                            "tokenizer": assets["spm.model"],
                            "preprocessing": digest(b"gliner"),
                            "version": "v1",
                            "license": "approved",
                        },
                    },
                    "definition": {
                        "id": "detector",
                        "model": "detector",
                        "capabilities": ["scientific"],
                        "modalities": ["text"],
                        "input_schema": "private-sources",
                        "output_schema": "pseudonymized-text",
                        "max_batch": 1,
                        "context": 65536,
                        "streaming": False,
                        "partition": "none",
                        "composition": "single",
                    },
                },
            )
        assert _BODY.validate_json(request.content)["input"] == {
            "verified": True
        }
        return httpx.Response(
            403
            if failure == "revoked"
            or (failure == "parallel" and current["tenant"] == "tenant_b")
            else 200,
            json={"execution": current, "output": {"confirmed": True}},
        )

    async def project(
        self: RedactionRuntime, batch: tuple[tuple[str, str], ...], model: str
    ) -> tuple[str, ...]:
        if failure == "parallel":
            assert model == str(root)
            assert batch == (("text", "classified-" + model_identity()),)
            entered.put_nowait(model_identity())
            await release.wait()
            return ("projected-" + model_identity(),)
        assert model == str(root) and batch == (("text", "classified"),)
        calls.append("isolated")
        return () if failure == "short" else ("projected",)

    monkeypatch.setattr(RedactionRuntime, "run_private", project)
    port = RetrievalPort("http://gateway", key, httpx.MockTransport(transport))
    if failure == "parallel":
        entered: asyncio.Queue[str] = asyncio.Queue()
        release = asyncio.Event()
        concurrent = PrivateContextProcessor("", broker=port, workers=2)

        async def submit(tenant: str) -> tuple[str, ...]:
            with model_tenant(tenant):
                return await concurrent.project_sources(
                    (("text", "classified-" + tenant),)
                )

        async def overlap() -> None:
            async with asyncio.timeout(4):
                first = asyncio.create_task(submit("tenant_a"))
                second = asyncio.create_task(submit("tenant_b"))
                try:
                    assert {await entered.get(), await entered.get()} == {
                        "tenant_a",
                        "tenant_b",
                    }
                    with pytest.raises(RedactionFailure):
                        await submit("tenant_c")
                finally:
                    release.set()
                    await asyncio.gather(first, second, return_exceptions=True)
                assert first.result() == ("projected-tenant_a",)
                with pytest.raises(ValueError):
                    second.result()

        asyncio.run(overlap())
        assert calls == ["resolve", "resolve", "execute", "execute"]
        return
    processor = PrivateContextProcessor("", broker=port)
    with model_tenant("tenant_a"):
        request = processor.project_sources((("text", "classified"),))
        if failure == "none":
            assert asyncio.run(request) == ("projected",)
        else:
            with pytest.raises(ValueError):
                asyncio.run(request)
    assert calls == (
        ["resolve", "isolated", "execute"]
        if failure in ("none", "revoked")
        else ["resolve", "isolated"]
        if failure == "short"
        else ["resolve"]
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
