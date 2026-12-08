"""Load and predict once with the hash-pinned Kafka fixture model on CPU."""

from __future__ import annotations

import math
from importlib import import_module
from pathlib import Path

import pytest
from galadril_inference.common.types import PredictionRequest
from galadril_inference.core.registry import ModelRegistry
from pydantic import FiniteFloat, TypeAdapter
from vision_kafka_artifacts import pinned_model_files
from vision_kafka_input import MODEL_DIMENSIONS, MODEL_NAME, MODEL_VERSION

_RETAIL_TEXT = (
    "Invoice 537026 includes 12 units of SET OF 20 KIDS COOKIE CUTTERS "
    "(84375) at 2.10 each. Date: 2010-12-03T16:35:00. Country: Belgium."
)
_VECTOR = TypeAdapter(list[FiniteFloat])


def test_pinned_siglip2_alias_predicts_retail_text_on_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GALADRIL_E2E_VISION_SIGLIP", "1")
    monkeypatch.setenv("GALADRIL_ONNX_INTRA_OP_THREADS", "1")
    monkeypatch.setenv("GALADRIL_ONNX_INTER_OP_THREADS", "1")
    import_module("vision_sitecustomize")

    for relative, staged in pinned_model_files().items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(staged.resolve(strict=True))

    registry = ModelRegistry()
    registry.discover()
    model = registry.get(MODEL_NAME)
    try:
        # Keep the loader's diagnostic cause visible outside the worker boundary.
        model.load(str(tmp_path))
        overlength = _RETAIL_TEXT.replace(
            "SET OF 20 KIDS COOKIE CUTTERS", " ".join(["A"] * 100)
        )
        vectors: list[list[float]] = []
        for text in (_RETAIL_TEXT, overlength):
            result = model.predict(
                PredictionRequest(
                    model_name=MODEL_NAME,
                    features={
                        "action": "embed_text",
                        "data": text,
                        "modality": "text",
                        "mime_type": "text/plain",
                        "storage_path": "s3://lake/fixture/raw/default/record.txt",
                        "metadata": {},
                        "raw_payload": {},
                        "text": text,
                    },
                )
            )
            assert result.model_name == MODEL_NAME
            assert result.model_version == MODEL_VERSION
            assert result.prediction["scientific_model"] == "siglip2"
            assert result.prediction["type"] == "text"
            assert result.prediction["embedding_dim"] == MODEL_DIMENSIONS
            vector = _VECTOR.validate_python(
                result.prediction["embedding"], strict=True
            )
            assert len(vector) == MODEL_DIMENSIONS
            assert math.hypot(*vector) == pytest.approx(1.0, abs=1e-5)
            assert result.prediction["gol_value"] == {
                "display_name": "retail-stock-84375"
            }
            assert result.prediction["gol_event_value"] == {
                "kind": "Observation"
            }
            vectors.append(vector)
        assert vectors[0] != vectors[1]
    finally:
        model.cleanup()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
