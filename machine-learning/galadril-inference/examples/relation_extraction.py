"""Inference script for the Eru extraction model."""

import asyncio
import logging
import sys
from collections.abc import Mapping
from pathlib import Path

import structlog
from galadril_inference.common.types import PredictionRequest
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.loading.loader import ArtifactLoader
from pydantic import AliasChoices, BaseModel, Field

TEXT = (
    "On March 12, the airstrike destroyed the main bridge in Kyiv, "
    "causing the enemy army's logistics to collapse by 40%."
)


class EruLoader(ArtifactLoader):
    """Resolve local aliases to the artifacts used by the example."""

    def __init__(self, artifacts_dir: Path) -> None:
        self._artifacts_dir = artifacts_dir

    async def resolve(self, model_name: str, version: str) -> str:
        if model_name != "eru":
            return ""

        return await asyncio.to_thread(self._resolve_artifacts)

    def _resolve_artifacts(self) -> str:
        base_dir = self._artifacts_dir
        llm_dir = base_dir / "llm"
        gliner_dir = base_dir / "gliner2"

        llm_dir.mkdir(parents=True, exist_ok=True)
        gliner_dir.mkdir(parents=True, exist_ok=True)

        from huggingface_hub import hf_hub_download, snapshot_download

        hf_gguf_path = hf_hub_download(
            repo_id="bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF",
            filename="Qwen_Qwen3-4B-Instruct-2507-Q4_K_M.gguf",
        )
        hf_gliner_path = snapshot_download(
            repo_id="knowledgator/gliner-bi-base-v2.0"
        )

        target_gguf = llm_dir / Path(hf_gguf_path).name
        if not target_gguf.exists() and not target_gguf.is_symlink():
            target_gguf.symlink_to(hf_gguf_path)

        if not gliner_dir.exists() and not gliner_dir.is_symlink():
            gliner_dir.symlink_to(hf_gliner_path, target_is_directory=True)

        return str(base_dir)

    async def exists(self, model_name: str, version: str) -> bool:
        return model_name == "eru"

    async def upload(
        self, model_name: str, version: str, local_path: str
    ) -> None:
        pass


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
    """Load the extraction model and render its sample graph."""
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.dev.ConsoleRenderer(colors=True),
        ],
    )
    machine_learning = Path(__file__).resolve().parents[2]
    loader = EruLoader(machine_learning / "models" / "eru_artifacts")
    engine = InferenceEngine(loader=loader)
    model_id = "eru"

    try:
        await engine.load_model(model_id)

        features = {"text": TEXT}
        req = PredictionRequest(model_name=model_id, features=features)

        result = engine.predict(req)
        print_results(model_id, result.prediction, result.latency_ms)

    except Exception as e:
        print(f"Error with {model_id}: {e}", file=sys.stderr)

    finally:
        try:
            engine.unload_model(model_id)
        except Exception:
            pass


if __name__ == "__main__":
    asyncio.run(main())
