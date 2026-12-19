"""Invoke the packaged client under the workload's own identity in test images."""

import asyncio
import json
import socket
import sys
from pathlib import Path
from typing import Literal

from galadril_model_client import ModelClient, ModelFailure
from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    GenerationInput,
    RerankingInput,
)
from pydantic import BaseModel, ConfigDict


class Scope(BaseModel):
    """Logical selectors only. The caller cannot supply workload credentials."""

    model_config = ConfigDict(extra="forbid")
    tenant: str
    capability: Literal["generation", "embedding", "reranking"]
    slot: str


class Call(BaseModel):
    """Test inputs use the production capability contracts."""

    model_config = ConfigDict(extra="forbid")
    scope: Scope
    input: EmbeddingInput | GenerationInput | RerankingInput


def probe(role: Literal["scribe", "vision"]) -> None:
    """Use a fixed operator mount in the isolated Compose project."""
    if sys.argv[1:] != ["--test-model"]:
        return
    call = Call.model_validate_json(sys.stdin.buffer.read(1_048_576))
    client = ModelClient(
        "http://127.0.0.1:8081", Path(f"/run/model-secrets/{role}-key")
    )
    scope = call.scope
    try:
        result = asyncio.run(
            client.execute(
                scope.tenant, scope.capability, scope.slot, call.input
            )
        )
    except ModelFailure as error:
        failure = {"error": str(error)}
        if role == "vision":
            try:
                with socket.create_connection(("127.0.0.1", 8409), timeout=2):
                    failure["listener"] = "bound"
            except OSError:
                failure["listener"] = "unavailable"
        print("MODEL " + json.dumps(failure))
    else:
        print("MODEL " + result.model_dump_json())
    raise SystemExit(0)
