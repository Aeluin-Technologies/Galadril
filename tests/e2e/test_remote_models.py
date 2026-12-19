"""Remote-only control plane without a Ray worker, a model cache or local weights."""

import json

import pytest
from galadril_pipeline.model_contracts import EmbeddingOutput, RerankingOutput
from gateway_scenario import gateway_scenario
from model_admission import (
    CLOUD_TENANT,
    PRIVATE_TENANT,
    activate_tenant,
    check_credentials,
    save_profile,
)
from profiles import add_remote_reranker, remote_profile

pytestmark = pytest.mark.anyio
_ENDPOINT = "https://embeddings.example.test:8443/v1"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_remote_only_rebinding_and_rotation() -> None:
    """A ranker change leaves the encoder intact. An absent binding never calls a peer."""
    async with gateway_scenario(
        tenant_aliases=(CLOUD_TENANT, PRIVATE_TENANT)
    ) as scenario:
        token = await activate_tenant(scenario, CLOUD_TENANT)
        outsider = await activate_tenant(scenario, PRIVATE_TENANT)
        connection, profile = remote_profile(embedding_endpoint=_ENDPOINT)
        await save_profile(scenario, token, profile)
        proofs: list[EmbeddingOutput] = []

        async def call(
            capability: str,
            inputs: dict[str, object],
            tenant: str = CLOUD_TENANT,
        ) -> dict[str, object]:
            return await scenario.environment.call_model(
                "scribe",
                {
                    "scope": {
                        "tenant": tenant,
                        "capability": capability,
                        "slot": "document." + capability,
                    },
                    "input": inputs,
                },
            )

        async def encode(text: str) -> None:
            response = await call("embedding", {"texts": [text]})
            assert "output" in response, response.get("error")
            proof = EmbeddingOutput.model_validate_json(
                json.dumps(response["output"])
            )
            assert proof.encoder is not None
            assert (
                proof.encoder.remote_identity_sha256
                and not proof.encoder.artifact_sha256
            )
            assert len(proof.vectors[0]) == 1024
            proofs.append(proof)

        rank_input: dict[str, object] = {
            "query": "French capital",
            "documents": ["Paris", "Banana"],
        }

        async def rank() -> None:
            result = await call("reranking", rank_input)
            assert "output" in result, result.get("error")
            proof = RerankingOutput.model_validate_json(
                json.dumps(result["output"])
            )
            assert proof.scores == (0.9, 0.1)

        async def change() -> None:
            await encode("Paris")
            assert "error" in await call(
                "embedding", {"texts": ["Paris"]}, PRIVATE_TENANT
            )
            assert "error" in await call("reranking", rank_input)
            assert "error" in await call(
                "generation",
                {"messages": [{"role": "user", "content": "Paris"}]},
            )
            ranker = add_remote_reranker(profile, _ENDPOINT, model="rank-test")
            await save_profile(scenario, token, profile)
            await check_credentials(
                scenario,
                token,
                outsider,
                ranker,
                authorized=rank,
                capability="reranking",
            )
            assert "error" in await call("reranking", rank_input)
            await encode("Paris")

        async def rotate() -> None:
            await encode("rotated")

        await check_credentials(
            scenario,
            token,
            outsider,
            connection,
            authorized=change,
            after_rotation=rotate,
        )
        assert len(proofs) == 3 and proofs[0] == proofs[1] == proofs[2]
        assert "error" in await call("embedding", {"texts": ["rotated"]})


if __name__ == "__main__":
    raise SystemExit(
        pytest.main([__file__, "--import-mode=importlib", "--capture=no"])
    )
