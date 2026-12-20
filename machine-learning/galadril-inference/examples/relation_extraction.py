"""Execute from an admitted Vision calculation with an active GOL lease.

The workload supplies GALADRIL_GOL_TRANSFER_SYMBOL for its published ontology.
Neither tenant nor endpoint is selected by the sample text. No local weights
or third-party provider keys are required.
"""

import asyncio
import os
from collections.abc import Mapping

import httpx
from eru.common.managed import extraction_request, extraction_response
from galadril_ontology import active_gol_lease, protected_gol_effect
from galadril_ontology.effect_deadline import (
    EFFECT_COMPLETE_HEADER,
    EFFECT_WINDOW_SECONDS,
    RemoteEffect,
)
from galadril_pipeline.model_contracts import ModelExecution
from pydantic import AliasChoices, BaseModel, Field

TEXT = (
    "On March 12, the airstrike destroyed the main bridge in Kyiv, "
    "causing the enemy army's logistics to collapse by 40%."
)


class _Entity(BaseModel):
    type: str | None = None
    text: str | None = Field(
        default="Unknown", validation_alias=AliasChoices("text", "name")
    )


class _Relation(BaseModel):
    source: str | int | None = Field(
        default=None, validation_alias=AliasChoices("source_id", "source")
    )
    target: str | int | None = Field(
        default=None, validation_alias=AliasChoices("target_id", "target")
    )
    relation_type: str | None = None


class _Extraction(BaseModel):
    entities: dict[str, list[str]] | list[_Entity] = Field(default_factory=list)
    relations: list[_Relation] = Field(default_factory=list)


def print_results(
    model_name: str, prediction: Mapping[str, object], latency: float
) -> None:
    """Render current and historical extraction result formats.

    Raises:
        ValueError: If the result has an invalid entity or relation payload.
    """
    extraction = _Extraction.model_validate(prediction, strict=True)
    print(f"\n{'=' * 20} RESULTS: {model_name.upper()} {'=' * 20}")
    print(f"Latency: {latency:.2f} ms")

    print("\n[ENTITIES]")
    if isinstance(extraction.entities, dict):
        for entity_type, values in extraction.entities.items():
            print(
                f"  - {entity_type}: {', '.join(values) if values else 'None'}"
            )
    else:
        for entity in extraction.entities:
            print(f"  - {entity.type}: {entity.text}")

    print("\n[RELATIONS]")
    if not extraction.relations:
        print("  No relations detected.")
    for relation in extraction.relations:
        print(
            f"  ({relation.source}) --[{relation.relation_type}]--> ({relation.target})"
        )


async def main() -> None:
    """Extract a graph under the caller's existing tenant and GOL authorization."""
    lease = active_gol_lease()
    symbol = os.environ.get("GALADRIL_GOL_TRANSFER_SYMBOL")
    if lease is None or not symbol:
        raise RuntimeError(
            "Run within a Vision calculation with a transfer symbol"
        )
    start = asyncio.get_running_loop().time()
    deadline = start + EFFECT_WINDOW_SECONDS
    remote = RemoteEffect()
    async with (
        asyncio.timeout_at(deadline),
        protected_gol_effect(
            operation="transfer",
            target=symbol,
            tenant_id=lease.tenant_id,
            destination="llm",
            purpose="extraction",
            remote_effect=remote,
        ),
        httpx.AsyncClient(follow_redirects=False, trust_env=False) as client,
        client.stream(
            "POST",
            "http://127.0.0.1:8092/pipeline/generate",
            json=extraction_request(TEXT),
            headers={
                "x-galadril-model-tenant": lease.tenant_id,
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
            raise RuntimeError("Eru generation unavailable")
        body = bytearray()
        async for part in response.aiter_bytes():
            if len(body) + len(part) > 1_048_576:
                raise ValueError("Eru result too large")
            body.extend(part)
        remote.confirm(response.headers.get_list(EFFECT_COMPLETE_HEADER))
        receipts = response.headers.get_list("x-galadril-model-execution")
        if len(receipts) != 1 or len(receipts[0]) > 2048:
            raise ValueError("Missing Eru execution")
        execution = ModelExecution.model_validate_json(receipts[0])
        if (
            execution.tenant != lease.tenant_id
            or execution.slot != "scribe.generation"
            or execution.capability != "generation"
        ):
            raise ValueError("Unexpected Eru execution")
        graph = extraction_response(TEXT, bytes(body))
    elapsed = (asyncio.get_running_loop().time() - start) * 1000
    print_results(execution.model, graph, elapsed)


if __name__ == "__main__":
    asyncio.run(main())
