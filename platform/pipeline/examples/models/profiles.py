"""Portable profiles for the Registry API. No provider credential is read here."""

import hashlib
import json
from pathlib import Path
from typing import Literal
from uuid import uuid4

from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from galadril_pipeline.model_contracts import (
    ModelArtifact,
    ModelDefinition,
    RayTarget,
)
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


def digest(payload: bytes) -> str:
    """Return a lowercase SHA-256 digest."""
    return hashlib.sha256(payload).hexdigest()


def canonical(fields: dict[str, str]) -> bytes:
    """Canonical representation for flat ASCII names and digest strings."""
    return json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()


class Snapshot(BaseModel):
    """Pinned upstream files and the corresponding approved runtime."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    capability: Literal["generation", "embedding", "reranking"]
    runtime: Literal["llama-gguf", "qwen3", "bge", "qwen-reranker"]
    repo: str
    revision: str = Field(pattern=r"^[a-f0-9]{40}$")
    files: dict[str, str]

    def destination(self, source: str) -> str:
        """Map the upstream GGUF name to the operator's canonical filename."""
        return "model.gguf" if self.runtime == "llama-gguf" else source

    @property
    def manifest(self) -> bytes:
        """The manifest is uploaded last, after all verified weights."""
        return canonical(
            {self.destination(name): sha for name, sha in self.files.items()}
        )

    def target(self) -> RayTarget:
        """Pin the runtime, tokenizer and exact set of object bytes."""
        return RayTarget(
            kind="ray",
            runtime=self.runtime,
            cpus=1,
            gpus=0,
            artifact=ModelArtifact(
                version="v1",
                license="Apache-2.0",
                weights=digest(self.manifest),
                tokenizer=self.files["tokenizer.json"]
                if self.runtime == "bge"
                else next(iter(self.files.values())),
                preprocessing=digest(self.runtime.encode()),
            ),
        )


def snapshots(*, tenant: bool = False) -> list[Snapshot]:
    """Read the operator or tenant lockfile, independently of the working directory."""
    file = "tenant-snapshots.json" if tenant else "snapshots.json"
    return TypeAdapter(list[Snapshot]).validate_json(
        Path(__file__).with_name(file).read_bytes()
    )


def _definition(
    name: str,
    model: str,
    capability: Literal["embedding", "generation", "reranking"],
) -> dict[str, object]:
    return ModelDefinition(
        id=name,
        model=model,
        capabilities=(capability,),
        modalities=("text",),
        input_schema="text",
        output_schema=capability,
        max_batch=1 if capability == "generation" else 32,
        context=8192,
        streaming=False,
        partition="none",
        composition="single",
    ).model_dump(mode="json")


def _pair(encoder: Encoder) -> dict[str, object]:
    return EmbeddingProfile.create(
        query=encoder, index=encoder, dimension=1024, metric="cosine"
    ).model_dump(mode="json")


def local_profile(pins: list[Snapshot]) -> dict[str, object]:
    """Make defaults for trusted weights already staged under the correct scope."""
    definitions: list[dict[str, object]] = []
    deployments: list[dict[str, object]] = []
    bindings: list[dict[str, object]] = []
    for pin in pins:
        name = pin.runtime
        definitions.append(_definition(name, pin.repo, pin.capability))
        target = pin.target()
        deployments.append(
            {
                "id": name,
                "definition": name,
                "revision": pin.revision,
                "available": True,
                "target": target.model_dump(mode="json"),
            }
        )
        binding: dict[str, object] = {
            "capability": pin.capability,
            "deployment": name,
        }
        if pin.capability == "embedding":
            encoder = Encoder.observe(
                model=pin.repo,
                revision=pin.revision,
                artifact_sha256=target.artifact.weights,
                modalities=("text",),
                preprocessing="query-instruct-v1",
                tokenizer="gguf",
                pooling="last",
                normalization="l2",
                parameters={
                    "precision": "q8_0",
                    "dimensions": "1024",
                    "max_length": "8192",
                },
                instruction="",
            )
            binding.update(
                query_deployment=name, embedding_profile=_pair(encoder)
            )
        bindings.append(binding)
    return {
        "version": 1,
        "definitions": definitions,
        "deployments": deployments,
        "connections": [],
        "bindings": bindings,
    }


def remote_profile(
    *,
    private_endpoint: str | None = None,
    embedding_endpoint: str = "https://api.openai.com/v1",
    include_local_ranker: bool = True,
) -> tuple[dict[str, str], dict[str, object]]:
    """Override embedding or add private generation alongside a tenant reranker."""
    private = private_endpoint is not None
    provider = "mistral" if private else "openai"
    protocol = "mistral_chat" if private else "openai_embeddings"
    capability: Literal["generation", "embedding"] = (
        "generation" if private else "embedding"
    )
    name = "private-chat" if private else "remote-index"
    endpoint = (
        private_endpoint if private_endpoint is not None else embedding_endpoint
    )
    connection = {
        "id": name,
        "provider": provider,
        "protocol": protocol,
        "endpoint": endpoint,
        "auth": "bearer",
        "credential": str(uuid4()),
    }
    model = "mistral-small-latest" if private else "text-embedding-3-small"
    revision = "declared-v1"
    binding: dict[str, object] = {"capability": capability, "deployment": name}
    if not private:
        identity = digest(
            canonical(
                {
                    "provider": provider,
                    "protocol": protocol,
                    "endpoint": endpoint,
                    "model": model,
                    "revision": revision,
                }
            )
        )
        encoder = Encoder.declare_remote(
            model=model,
            revision=revision,
            remote_identity_sha256=identity,
            modalities=("text",),
            preprocessing="plain-v1",
            tokenizer="provider",
            pooling="provider",
            normalization="l2",
            parameters={"dimensions": "1024"},
            instruction="",
        )
        binding.update(query_deployment=name, embedding_profile=_pair(encoder))
    else:
        binding["slot"] = "scribe.generation"
    base = local_profile(
        snapshots(tenant=True) if private and include_local_ranker else []
    )
    for field, item in (
        ("definitions", _definition(name, model, capability)),
        (
            "deployments",
            {
                "id": name,
                "definition": name,
                "available": True,
                "revision": revision,
                "target": {"kind": "remote", "connection": name},
            },
        ),
        ("bindings", binding),
    ):
        entries = TypeAdapter(list[dict[str, object]]).validate_python(
            base[field]
        )
        base[field] = [*entries, item]
    base["connections"] = [connection]
    return connection, base


def add_remote_reranker(
    profile: dict[str, object], endpoint: str, *, model: str
) -> dict[str, str]:
    """Attach an independent vLLM-compatible ranker without reissuing encoder proofs."""
    name = "remote-rank"
    connection = {
        "id": name,
        "provider": "vllm",
        "protocol": "vllm_rerank",
        "endpoint": endpoint,
        "auth": "bearer",
        "credential": str(uuid4()),
    }
    for field, item in (
        ("connections", connection),
        ("definitions", _definition(name, model, "reranking")),
        (
            "deployments",
            {
                "id": name,
                "definition": name,
                "revision": "declared-v1",
                "available": True,
                "target": {"kind": "remote", "connection": name},
            },
        ),
        ("bindings", {"capability": "reranking", "deployment": name}),
    ):
        entries = TypeAdapter(list[dict[str, object]]).validate_python(
            profile[field]
        )
        profile[field] = [*entries, item]
    return connection
