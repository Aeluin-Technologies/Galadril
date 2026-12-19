"""Measure and execute pinned, public Qwen3 and BGE snapshots on a real Ray cluster."""

import asyncio
import hashlib
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time_ns
from typing import Protocol, runtime_checkable
from uuid import uuid4

import httpx
from galadril_pipeline.embedding_profiles import EmbeddingProfile, Encoder
from galadril_pipeline.model_contracts import (
    EmbeddingOutput,
    GenerationOutput,
    ModelDefinition,
    ModelExecution,
    ModelPlan,
    ModelRoute,
    RerankingOutput,
)
from huggingface_hub import hf_hub_download
from profiles import Snapshot, snapshots
from pydantic import JsonValue, TypeAdapter

_JSON = TypeAdapter(dict[str, JsonValue])


@runtime_checkable
class _Ray(Protocol):
    def init(
        self,
        *,
        address: str,
        include_dashboard: bool,
        num_cpus: int,
        log_to_driver: bool,
    ) -> object: ...
    def shutdown(self) -> None: ...


def _installed(
    root: Path, snapshot: Snapshot, *, tenant: bool = False
) -> ModelPlan:
    runtime, repo, revision = snapshot.runtime, snapshot.repo, snapshot.revision
    capability = snapshot.capability
    embedding = capability == "embedding"
    generating = capability == "generation"
    staging = root / runtime
    manifest: dict[str, str] = {}
    for filename, expected in snapshot.files.items():
        name = snapshot.destination(filename)
        source = hf_hub_download(
            repo_id=repo,
            revision=revision,
            filename=filename,
            token=False,
            cache_dir=str(root / "download"),
        )
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        with target.open("rb") as stream:
            manifest[name] = hashlib.file_digest(stream, "sha256").hexdigest()
        if manifest[name] != expected:
            raise ValueError("Unexpected public snapshot digest")
    digest = hashlib.sha256(
        json.dumps(manifest, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()
    scope = root / "tenants" / "tenant_a" if tenant else root / "platform"
    scope.mkdir(exist_ok=True, parents=True)
    staging.rename(scope / digest)
    route = ModelRoute(
        execution=ModelExecution(
            tenant="tenant_a",
            capability=capability,
            slot="scribe.generation"
            if generating
            else "document." + capability,
            origin="tenant_binding" if tenant else "platform",
            profile_revision="a" * 40,
            execution_id=str(uuid4()),
            deployment="native",
            model=repo,
            revision=revision,
            provider="ray",
            adapter=runtime,
            contract_sha256=digest,
            remote_weights_unverified=False,
        ),
        definition=ModelDefinition(
            id="retrieval",
            model=repo,
            capabilities=(capability,),
            modalities=("text",),
            input_schema="text",
            output_schema=capability,
            max_batch=1 if generating else 32,
            context=8192,
            streaming=False,
            partition="none",
            composition="single",
        ),
        target=snapshot.target(),
    )
    profile = None
    if embedding:
        encoder = Encoder.observe(
            model=repo,
            revision=revision,
            artifact_sha256=digest,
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
        profile = EmbeddingProfile.create(
            query=encoder, index=encoder, dimension=1024, metric="cosine"
        )
    return ModelPlan(
        execution=route.execution,
        definition=route.definition,
        target=route.target,
        embedding_profile=profile,
        query=route if embedding else None,
    )


async def _exercise(root: Path, plans: list[ModelPlan]) -> None:
    from galadril_scientific_worker.model_listener import ActorPool, model_app

    key = root / "identity"
    key.write_bytes(bytes.fromhex("b" * 64))
    pool = ActorPool(root, 2, 120)
    app = model_app(pool, key)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://vision"
        ) as client:
            rankers: set[str] = set()
            for plan in plans:
                texts = [
                    "Paris is the capital of France.",
                    "A banana is yellow.",
                ]
                embedding = plan.embedding_profile is not None
                operation = {
                    "tenant": "tenant_a",
                    "capability": plan.execution.capability,
                    "slot": plan.execution.slot,
                    "plan": plan.model_dump(mode="json"),
                    "input": {"texts": texts * 4 + texts[:1]}
                    if embedding
                    else {
                        "query": "What is the capital of France?",
                        "documents": texts,
                    },
                }
                if plan.execution.capability == "generation":
                    operation["input"] = {
                        "messages": [
                            {
                                "role": "user",
                                "content": "Reply with the single word Paris.",
                            }
                        ],
                        "temperature": 0.0,
                        "max_tokens": 20,
                    }
                url = "/internal/models/execute"
                if (await client.post(url, json=operation)).status_code != 403:
                    raise AssertionError("Anonymous model access")
                authorized = {
                    "Authorization": "Bearer " + "b" * 64,
                    "x-galadril-model-deadline": str(
                        time_ns() // 1_000_000 + 120_000
                    ),
                }
                crossed = await client.post(
                    url,
                    json={**operation, "tenant": "tenant_b"},
                    headers=authorized,
                )
                assert not crossed.is_success and not crossed.content
                initial_starts = pool.actor_starts
                for attempt in range(2):
                    if attempt:
                        assert pool.resident_count > 0
                        key.write_bytes(bytes.fromhex("a" * 64))
                        revoked = await client.post(
                            url, json=operation, headers=authorized
                        )
                        assert revoked.status_code == 403
                        authorized["Authorization"] = "Bearer " + "a" * 64
                    authorized["x-galadril-model-deadline"] = str(
                        time_ns() // 1_000_000 + 120_000
                    )
                    response = await client.post(
                        url,
                        json=operation,
                        headers=authorized,
                    )
                    response.raise_for_status()
                    assert pool.actor_starts == initial_starts + 1
                    payload = _JSON.validate_json(response.content)
                    output = json.dumps(payload["output"])
                    if embedding:
                        result = EmbeddingOutput.model_validate_json(output)
                        assert len(result.vectors) == 9
                        assert len(result.vectors[0]) == 1024
                        assert result.vectors[0] != result.vectors[1]
                        # Duplicate across Arrow batches keeps its original position.
                        assert (
                            sum(
                                x * y
                                for x, y in zip(
                                    result.vectors[0],
                                    result.vectors[8],
                                    strict=True,
                                )
                            )
                            > 0.99
                        )
                        usage = payload["usage"]
                        assert isinstance(usage, dict) and isinstance(
                            usage.get("total_tokens"), int
                        )
                    elif plan.execution.capability == "generation":
                        answer = GenerationOutput.model_validate_json(output)
                        assert "paris" in answer.text.lower()
                        usage = payload["usage"]
                        assert isinstance(usage, dict)
                        assert isinstance(usage.get("total_tokens"), int)
                    else:
                        ranking = RerankingOutput.model_validate_json(output)
                        assert len(ranking.scores) == 2
                        assert ranking.scores[0] > ranking.scores[1]
                        rankers.add(ranking.profile_id)
                key.write_bytes(bytes.fromhex("b" * 64))
            assert len(rankers) == 2
            assert pool.resident_count == 2
    finally:
        pool.close()


class RayTest(unittest.TestCase):
    def test_native_batch_and_residency(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            plans = [_installed(root, snapshot) for snapshot in snapshots()]
            self.assertEqual(
                {plan.execution.capability for plan in plans},
                {"generation", "embedding", "reranking"},
            )
            (tenant_ranker,) = snapshots(tenant=True)
            plans.append(_installed(root, tenant_ranker, tenant=True))
            os.environ.update(
                PYTHONPATH=os.pathsep.join(sys.path),
                RAY_AUTH_MODE="token",
                RAY_AUTH_TOKEN=str(uuid4()),
                RAY_USAGE_STATS_ENABLED="0",
                RAY_ENABLE_UV_RUN_RUNTIME_ENV="0",
            )
            # Ray reads authentication mode once when importing the driver.
            import ray

            sdk: object = ray
            if not isinstance(sdk, _Ray):
                raise TypeError("Ray cluster API unavailable")
            sdk.init(
                address="local",
                include_dashboard=False,
                num_cpus=2,
                log_to_driver=False,
            )
            try:
                asyncio.run(_exercise(root, plans))
            finally:
                sdk.shutdown()


if __name__ == "__main__":
    unittest.main()
