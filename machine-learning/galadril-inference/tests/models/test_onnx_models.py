"""Focused unit tests for allocation-light ONNX model helpers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest
from galadril_inference.common.exceptions import ModelLoadError
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.embedding.siglip import SigLIPModel
from galadril_inference.models.image.grounded_sam import GroundedSamModel
from galadril_inference.models.image.owl import OwlV2Model
from numpy.typing import NDArray


@dataclass(frozen=True)
class _ImageTensor:
    name: str
    shape: Sequence[int | str | None] | None = None


@dataclass
class _ImageSession:
    pixels: NDArray[np.float32]
    outputs: Mapping[str, NDArray[np.generic]] = field(
        default_factory=lambda: {
            "logits": np.asarray([[[100.0]]], dtype=np.float32),
            "pred_boxes": np.asarray(
                [[[0.5, 0.5, 0.5, 0.5]]], dtype=np.float32
            ),
        }
    )

    def get_inputs(self) -> tuple[_ImageTensor, ...]:
        return (_ImageTensor("pixel_values"),)

    def get_outputs(self) -> tuple[_ImageTensor, ...]:
        return tuple(_ImageTensor(name) for name in self.outputs)

    def get_providers(self) -> tuple[str, ...]:
        return ("CPUExecutionProvider",)

    def run(
        self,
        output_names: Sequence[str] | None,
        input_feed: Mapping[str, NDArray[np.generic]],
        /,
    ) -> Sequence[object]:
        assert output_names is None
        assert tuple(input_feed) == ("pixel_values",)
        assert input_feed["pixel_values"] is self.pixels
        return tuple(self.outputs.values())


@dataclass
class _ImageProcessor:
    pixels: object
    token_ids: tuple[int, ...] = (1,)
    tokens_by_label: dict[str, list[int]] = field(default_factory=dict)

    def __call__(
        self,
        *,
        images: object = None,
        text: object = None,
        padding: object = None,
        return_tensors: str,
    ) -> Mapping[str, object]:
        assert return_tensors == "np"
        return {
            "pixel_values": self.pixels,
            "input_ids": np.asarray([self.token_ids], dtype=np.int64),
            "unused": "metadata",
        }

    def tokenizer(
        self, text: str, *, add_special_tokens: bool
    ) -> dict[str, list[int]]:
        assert not add_special_tokens
        return {"input_ids": self.tokens_by_label.get(text, [1])}


_GROUNDED_SAM_ARTIFACTS = (
    "grounding-dino/onnx/model_int8.onnx",
    "sam-vit-base/onnx/vision_encoder_int8.onnx",
    "sam-vit-base/onnx/prompt_encoder_mask_decoder_int8.onnx",
)


def _stage_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    target: str,
    artifacts: tuple[str, ...],
    session: _ImageSession,
    processor: _ImageProcessor,
    processor_factory: str = "AutoProcessor",
) -> str:
    """Stage dummy artifact names and assert the fake CPU session receives its buffer."""
    for name in artifacts:
        path = tmp_path / name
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
        f"transformers.{processor_factory}.from_pretrained", load_processor
    )
    monkeypatch.setattr(f"{target}.create_session", create_session)
    return str(tmp_path)


def test_owl_scales_and_clamps_center_boxes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Observe pixel-space clipping through the public OWL prediction entry point."""
    pixels = np.ones((1, 3, 2, 2), dtype=np.float32)
    session = _ImageSession(
        pixels,
        {
            "logits": np.asarray([[[100.0], [100.0]]], dtype=np.float32),
            "pred_boxes": np.asarray(
                [[[0.5, 0.5, 0.5, 0.5], [0.0, 0.0, 0.5, 0.5]]],
                dtype=np.float32,
            ),
        },
    )
    model = OwlV2Model()
    model.load(
        _stage_runtime(
            tmp_path,
            monkeypatch,
            target="galadril_inference.models.image.owl",
            artifacts=("onnx/model_int8.onnx",),
            session=session,
            processor=_ImageProcessor(pixels),
            processor_factory="Owlv2Processor",
        ),
        device="cpu",
    )
    result = model.predict(
        PredictionRequest(
            "owlv2",
            {"image": np.zeros((100, 200, 3), dtype=np.uint8), "text": "tree"},
        )
    )
    assert result.prediction == {
        "total_objects": 2,
        "concepts": {
            "tree": {
                "count": 2,
                "instances": [
                    {
                        "score": 1.0,
                        "box": [50.0, 25.0, 150.0, 75.0],
                        "mask": None,
                    },
                    {"score": 1.0, "box": [0.0, 0.0, 50.0, 25.0], "mask": None},
                ],
            }
        },
    }


def test_grounded_sam_nms_suppresses_overlapping_lower_score(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Observe class-wise suppression and preserved boxes through prediction."""
    pixels = np.ones((1, 3, 2, 2), dtype=np.float32)
    session = _ImageSession(
        pixels,
        {
            "logits": np.asarray([[[4.0], [1.0], [2.0]]], dtype=np.float32),
            "pred_boxes": np.asarray(
                [
                    [
                        [0.125, 0.125, 0.25, 0.25],
                        [0.125, 0.125, 0.2, 0.2],
                        [0.625, 0.625, 0.25, 0.25],
                    ]
                ],
                dtype=np.float32,
            ),
        },
    )
    model = GroundedSamModel()
    model.load(
        _stage_runtime(
            tmp_path,
            monkeypatch,
            target="galadril_inference.models.image.grounded_sam",
            artifacts=_GROUNDED_SAM_ARTIFACTS,
            session=session,
            processor=_ImageProcessor(pixels),
        ),
        device="cpu",
    )
    result = model.predict(
        PredictionRequest(
            "grounded_sam",
            {"image": np.zeros((40, 40, 3), dtype=np.uint8), "text": "tree"},
        )
    )
    assert result.prediction == {
        "total_objects": 2,
        "concepts": {
            "tree": {
                "count": 2,
                "instances": [
                    {
                        "score": pytest.approx(0.9820138),
                        "box": [0.0, 0.0, 10.0, 10.0],
                        "mask": None,
                    },
                    {
                        "score": pytest.approx(0.8807971),
                        "box": [20.0, 20.0, 30.0, 30.0],
                        "mask": None,
                    },
                ],
            }
        },
    }


def test_grounded_sam_finds_prompt_token_subsequence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repeated token pattern must continue after the previous concept's span."""
    pixels = np.ones((1, 3, 2, 2), dtype=np.float32)
    processor = _ImageProcessor(
        pixels,
        token_ids=(101, 12, 13, 14, 12, 13, 102),
        tokens_by_label={"alpha": [12, 13], "beta": [12, 13]},
    )
    session = _ImageSession(
        pixels,
        {
            "logits": np.asarray(
                [
                    [
                        [0, 100, 100, 0, -10, -10, 0],
                        [0, -10, -10, 0, 100, 100, 0],
                    ]
                ],
                dtype=np.float32,
            ),
            "pred_boxes": np.asarray(
                [[[0.5, 0.5, 0.5, 0.5]] * 2], dtype=np.float32
            ),
        },
    )
    model = GroundedSamModel()
    model.load(
        _stage_runtime(
            tmp_path,
            monkeypatch,
            target="galadril_inference.models.image.grounded_sam",
            artifacts=_GROUNDED_SAM_ARTIFACTS,
            session=session,
            processor=processor,
        ),
        device="cpu",
    )
    request = PredictionRequest(
        "grounded_sam",
        {"image": np.zeros((2, 2, 3), dtype=np.uint8), "text": "alpha. beta"},
    )
    detection = {
        "count": 1,
        "instances": [
            {"score": 1.0, "box": [0.5, 0.5, 1.5, 1.5], "mask": None}
        ],
    }
    assert model.predict(request).prediction == {
        "total_objects": 2,
        "concepts": {"alpha": detection, "beta": detection},
    }

    processor.tokens_by_label["beta"] = [99]
    with pytest.raises(RuntimeError, match="align detector tokens"):
        model.predict(request)


def test_grounded_sam_requires_tensor_graph_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep accepted feeds zero-copy and reject malformed fields before ONNX."""
    pixels = np.ones((1, 3, 2, 2), dtype=np.float32)
    processor = _ImageProcessor(pixels)
    model = GroundedSamModel()
    model.load(
        _stage_runtime(
            tmp_path,
            monkeypatch,
            target="galadril_inference.models.image.grounded_sam",
            artifacts=_GROUNDED_SAM_ARTIFACTS,
            session=_ImageSession(pixels),
            processor=processor,
        ),
        device="cpu",
    )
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
                    {"score": 1.0, "box": [0.5, 0.5, 1.5, 1.5], "mask": None},
                ],
            }
        },
    }

    processor.pixels = "invalid"
    with pytest.raises(RuntimeError, match="pixel_values.*must be a tensor"):
        model.predict(request)


def test_siglip_normalizes_embedding_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check that the public encoder result normalized the native buffer in place."""
    embedding = np.asarray([[3.0, 4.0]], dtype=np.float32)
    pixels = np.ones((1, 3, 2, 2), dtype=np.float32)
    session = _ImageSession(pixels, {"image_embeds": embedding})
    model = SigLIPModel()
    model.load(
        _stage_runtime(
            tmp_path,
            monkeypatch,
            target="galadril_inference.models.embedding.siglip",
            artifacts=(
                "onnx/vision_model_int8.onnx",
                "onnx/text_model_int8.onnx",
            ),
            session=session,
            processor=_ImageProcessor(pixels),
        ),
        device="cpu",
    )
    result = model.predict(
        PredictionRequest(
            "siglip2",
            {
                "action": "embed_image",
                "image": np.zeros((2, 2, 3), dtype=np.uint8),
            },
        )
    )

    assert result.prediction["embedding"] == pytest.approx([0.6, 0.8])
    np.testing.assert_allclose(embedding, [[0.6, 0.8]])


@pytest.mark.parametrize("model", [SigLIPModel, OwlV2Model, GroundedSamModel])
def test_onnx_models_reject_unknown_quantization(
    model: type[SigLIPModel] | type[OwlV2Model] | type[GroundedSamModel],
    tmp_path: Path,
) -> None:
    """Unknown precision must fail through the public loader before opening artifacts."""
    with pytest.raises(ModelLoadError, match="Unsupported"):
        model().load(str(tmp_path), compute_type="bad", device="cpu")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
