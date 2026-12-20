"""Provider-independent model boundaries, batch shape and provenance."""

import pytest
from galadril_pipeline.config import PipelineStep
from galadril_pipeline.model_contracts import (
    EmbeddingInput,
    EmbeddingOutput,
    ModelPlan,
    RerankingInput,
    RerankingOutput,
)
from pydantic import ValidationError


def test_logical_model_step_only_accepts_a_bound_slot() -> None:
    step: dict[str, object] = {
        "step": "search",
        "type": "inference",
        "ontology_required": True,
        "params": {"gol_transfer_symbol_key": "article"},
        "model_requirement": {
            "slot": "search.index",
            "capability": "embedding",
        },
    }
    parsed = PipelineStep.model_validate(step)
    assert parsed.model_requirement is not None
    assert parsed.model_requirement.slot == "search.index"
    for override in [
        {"model": "provider"},
        {"endpoint": "https://example.org"},
        {"provider": "private"},
        {"credential": "invalid"},
        {"api_key": "invalid"},
        {
            "params": {
                "gol_transfer_symbol_key": "article",
                "trigger": "cron",
                "cron": "0 0 * * *",
            }
        },
        {
            "params": {
                "gol_transfer_symbol_key": "article",
                "retry_policy": {"credential": "invalid"},
            }
        },
        {"artifact_path": "/model"},
        {"type": "resolve"},
        {"params": {"endpoint": "https://example.org"}},
        {"ontology_required": False},
        {"model_requirement": {"slot": "..", "capability": "embedding"}},
        {"model_requirement": {"slot": "search", "capability": "generic"}},
    ]:
        with pytest.raises(ValidationError):
            PipelineStep.model_validate(step | override)


def test_invalid_batch_shape_or_nonfinite_score_is_rejected() -> None:
    batch = EmbeddingInput(texts=("a", "b"))
    with pytest.raises(ValueError):
        EmbeddingOutput(profile_id="p", vectors=((1.0,),)).verify(batch)
    with pytest.raises(ValidationError):
        EmbeddingInput(texts=("a", "b"), images=("data",))
    with pytest.raises(ValidationError):
        RerankingOutput(profile_id="rank", scores=(float("nan"),))
    with pytest.raises(ValueError):
        RerankingOutput(profile_id="rank", scores=(0.5,)).verify(
            RerankingInput(query="q", documents=("a", "b"))
        )


def test_remote_plan_contains_no_endpoint_or_credential() -> None:
    raw = b"""{
        "execution":{"tenant":"a","slot":"summarize","capability":"generation",
        "origin":"tenant_default","profile_revision":"00000000000000000001",
        "execution_id":"8aca6f00-c053-49e1-9af0-7c5e08f15fc3",
        "deployment":"d","model":"m","revision":"r1","provider":"host",
        "adapter":"openai_chat","contract_sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "remote_weights_unverified":true},
        "definition":{"id":"m","model":"m","capabilities":["generation"],
        "modalities":["text"],"input_schema":"messages.v1","output_schema":"text.v1",
        "max_batch":8,"context":8192,"streaming":false,"partition":"none","composition":"single"},
        "target":{"kind":"remote"}
    }"""
    assert ModelPlan.model_validate_json(raw).execution.model == "m"
    for extra in [b"credential", b"endpoint"]:
        with pytest.raises(ValidationError):
            ModelPlan.model_validate_json(
                raw.replace(b'"kind":', b'"' + extra + b'":"forbidden","kind":')
            )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
