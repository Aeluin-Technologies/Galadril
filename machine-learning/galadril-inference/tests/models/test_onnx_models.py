"""Focused unit tests for allocation-light ONNX model helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

import numpy as np
import pytest
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.embedding.siglip import SigLIPModel
from galadril_inference.models.image.grounded_sam import GroundedSamModel
from galadril_inference.models.image.owl import OwlV2Model
from numpy.typing import NDArray


class _ImageTensor:
    shape: Sequence[int | str | None] | None = None

    def __init__(self, name: str) -> None:
        self.name = name


class _ImageSession:
    def __init__(self, pixels: NDArray[np.float32]) -> None:
        self.pixels = pixels

    def get_inputs(self) -> tuple[_ImageTensor, ...]:
        return (_ImageTensor("pixel_values"),)

    def get_outputs(self) -> tuple[_ImageTensor, ...]:
        return (_ImageTensor("logits"), _ImageTensor("pred_boxes"))

    def get_providers(self) -> tuple[str, ...]:
        return ("CPUExecutionProvider",)

    def run(
        self,
        output_names: Sequence[str] | None,
        input_feed: Mapping[str, NDArray[np.generic]],
        /,
    ) -> Sequence[object]:
        assert tuple(input_feed) == ("pixel_values",)
        assert input_feed["pixel_values"] is self.pixels
        return (
            np.asarray([[[100.0]]], dtype=np.float32),
            np.asarray([[[0.5, 0.5, 0.5, 0.5]]], dtype=np.float32),
        )


class _ImageProcessor:
    def __init__(self, pixels: NDArray[np.float32]) -> None:
        self.pixels: object = pixels

    def __call__(
        self, *, images: object, text: str | None = None, return_tensors: str
    ) -> Mapping[str, object]:
        return {
            "pixel_values": self.pixels,
            "input_ids": np.asarray([[1]], dtype=np.int64),
            "unused": "metadata",
        }

    def tokenizer(
        self, text: str, *, add_special_tokens: bool
    ) -> dict[str, list[int]]:
        return {"input_ids": [1]}


def test_owl_scales_and_clamps_center_boxes() -> None:
    """Normalized detector boxes should become valid image-space corners."""
    boxes = np.asarray(
        [[0.5, 0.5, 0.5, 0.5], [0.0, 0.0, 0.5, 0.5]],
        dtype=np.float32,
    )

    scaled = OwlV2Model._scale_boxes(boxes, width=200, height=100)

    np.testing.assert_allclose(scaled[0], [50.0, 25.0, 150.0, 75.0])
    np.testing.assert_allclose(scaled[1], [0.0, 0.0, 50.0, 25.0])


def test_grounded_sam_nms_suppresses_overlapping_lower_score() -> None:
    """NMS should keep the strongest overlap while retaining separate boxes."""
    boxes = np.asarray(
        [
            [0.0, 0.0, 10.0, 10.0],
            [1.0, 1.0, 9.0, 9.0],
            [20.0, 20.0, 30.0, 30.0],
        ],
        dtype=np.float32,
    )
    scores = np.asarray([0.9, 0.5, 0.7], dtype=np.float32)

    assert GroundedSamModel._nms(boxes, scores, threshold=0.4) == [0, 2]


def test_grounded_sam_finds_prompt_token_subsequence() -> None:
    """Prompt alignment should continue from the previous concept span."""
    values = [101, 12, 13, 14, 12, 13, 102]

    assert GroundedSamModel._find_subsequence(values, [12, 13], 3) == (4, 6)
    assert GroundedSamModel._find_subsequence(values, [99], 0) is None


def test_grounded_sam_requires_tensor_graph_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep detector inputs zero-copy and reject malformed fields before ONNX."""
    pixels = np.ones((1, 3, 2, 2), dtype=np.float32)
    session = _ImageSession(pixels)
    processor = _ImageProcessor(pixels)
    for artifact in (
        "grounding-dino/onnx/model_int8.onnx",
        "sam-vit-base/onnx/vision_encoder_int8.onnx",
        "sam-vit-base/onnx/prompt_encoder_mask_decoder_int8.onnx",
    ):
        path = tmp_path / artifact
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    def load_processor(
        _path: str, *, local_files_only: bool
    ) -> _ImageProcessor:
        assert local_files_only
        return processor

    def create_session(_path: Path, *, device: str) -> _ImageSession:
        assert device == "cpu"
        return session

    monkeypatch.setattr(
        "transformers.AutoProcessor.from_pretrained", load_processor
    )
    monkeypatch.setattr(
        "galadril_inference.models.image.grounded_sam.create_session",
        create_session,
    )
    model = GroundedSamModel()
    model.load(str(tmp_path), device="cpu")
    request = PredictionRequest(
        "grounded_sam",
        {"image": np.zeros((2, 2, 3), dtype=np.uint8), "text": "tree"},
    )
    assert model.predict(request).prediction == {
        "total_objects": 1,
        "concepts": {
            "tree": {
                "count": 1,
                "instances": [
                    {"score": 1.0, "box": [0.5, 0.5, 1.5, 1.5], "mask": None}
                ],
            },
        },
    }

    processor.pixels = "invalid"
    with pytest.raises(RuntimeError, match="pixel_values.*must be a tensor"):
        model.predict(request)


def test_siglip_normalizes_embedding_in_place() -> None:
    """Embedding normalization should reuse the model output buffer."""
    embedding = np.asarray([3.0, 4.0], dtype=np.float32)

    normalized = SigLIPModel._normalize(embedding)

    assert normalized is embedding
    np.testing.assert_allclose(normalized, [0.6, 0.8])


@pytest.mark.parametrize(
    ("model", "compute_type"),
    [(SigLIPModel, "bad"), (OwlV2Model, "bad"), (GroundedSamModel, "bad")],
)
def test_onnx_models_reject_unknown_quantization(
    model: type[SigLIPModel] | type[OwlV2Model] | type[GroundedSamModel],
    compute_type: str,
) -> None:
    """Unknown artifact precision must fail before any network or file access."""
    with pytest.raises(ValueError, match="Unsupported"):
        model._compute_suffix(compute_type)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
