"""Verify the OwlV2 request and ONNX contracts without downloading weights."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pytest
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.image import owl
from numpy.typing import NDArray
from PIL.Image import Image
from transformers import Owlv2Processor


@dataclass(frozen=True)
class _Metadata:
    name: str
    shape: Sequence[int | str | None] | None = None


@dataclass
class _Session:
    logits: NDArray[np.float32] = field(
        default_factory=lambda: np.array(
            [[[3.0, -0.5], [0.0, -1.0], [-4.0, 3.0]]], dtype=np.float32
        )
    )
    boxes: NDArray[np.float32] = field(
        default_factory=lambda: np.array(
            [
                [
                    [0.5, 0.5, 0.5, 0.5],
                    [0.0, 0.0, 0.5, 0.5],
                    [1.0, 1.0, 0.5, 0.5],
                ]
            ],
            dtype=np.float32,
        )
    )

    def get_inputs(self) -> Sequence[_Metadata]:
        return [_Metadata("input_ids")]

    def get_outputs(self) -> Sequence[_Metadata]:
        return [_Metadata("logits"), _Metadata("pred_boxes")]

    def get_providers(self) -> Sequence[str]:
        return ["CPUExecutionProvider"]

    def run(
        self,
        _output_names: Sequence[str] | None,
        feeds: Mapping[str, NDArray[np.generic]],
        /,
    ) -> Sequence[object]:
        assert list(feeds) == ["input_ids"]
        assert feeds["input_ids"].flags.c_contiguous
        return [self.logits, self.boxes]


@dataclass
class _Processor:
    labels: list[list[str]] = field(default_factory=list)
    images: list[Image] = field(default_factory=list)
    fails: bool = False

    def __call__(
        self,
        *,
        text: list[list[str]],
        images: Image,
        return_tensors: str,
    ) -> dict[str, NDArray[np.int64]]:
        assert return_tensors == "np"
        self.labels = text
        self.images.append(images)
        if self.fails:
            raise RuntimeError("processor unavailable")
        return {
            "input_ids": np.arange(4, dtype=np.int64)[::2],
            "extra_input": np.zeros(2, dtype=np.int64),
        }


@pytest.fixture
def ready_owl(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[owl.OwlV2Model, _Processor, _Session]:
    path = tmp_path / "onnx"
    path.mkdir()
    (path / "model_int8.onnx").touch()
    processor = _Processor()
    session = _Session()

    def restore_processor(
        pretrained_model_name_or_path: str, *, local_files_only: bool
    ) -> _Processor:
        assert pretrained_model_name_or_path == str(tmp_path)
        assert local_files_only
        return processor

    def create_session(model_path: Path, *, device: str) -> _Session:
        assert model_path == path / "model_int8.onnx"
        assert device == "cpu"
        return session

    monkeypatch.setattr(Owlv2Processor, "from_pretrained", restore_processor)
    monkeypatch.setattr(owl, "create_session", create_session)
    model = owl.OwlV2Model()
    model.load(str(tmp_path), device="cpu")
    return model, processor, session


def _request(**overrides: object) -> PredictionRequest:
    image = np.zeros((80, 120, 3), dtype=np.uint8)
    return PredictionRequest(
        "owlv2",
        {"image": image, "text": " cat. dog. ", "threshold": 0.9, **overrides},
    )


def test_preserves_label_order_threshold_and_pixel_boxes(
    ready_owl: tuple[owl.OwlV2Model, _Processor, _Session],
) -> None:
    model, processor, _session = ready_owl

    result = model.predict(_request())

    assert processor.labels == [["cat", "dog"]]
    score = pytest.approx(0.9525741)
    assert result.prediction == {
        "total_objects": 2,
        "concepts": {
            "cat": {
                "count": 1,
                "instances": [
                    {"score": score, "box": [30, 20, 90, 60], "mask": None}
                ],
            },
            "dog": {
                "count": 1,
                "instances": [
                    {"score": score, "box": [90, 60, 120, 80], "mask": None}
                ],
            },
        },
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"text": " . . "},
        {"text": 12},
        {"threshold": True},
        {"threshold": float("nan")},
        {"threshold": 1.01},
        {"image": np.zeros((0, 120), dtype=np.uint8)},
    ],
)
def test_invalid_requests_fail_before_preprocessing(
    ready_owl: tuple[owl.OwlV2Model, _Processor, _Session],
    overrides: Mapping[str, object],
) -> None:
    model, processor, _session = ready_owl

    with pytest.raises(SchemaValidationError):
        model.predict(_request(**overrides))

    assert processor.images == []


def test_closes_the_image_when_preprocessing_fails(
    ready_owl: tuple[owl.OwlV2Model, _Processor, _Session],
) -> None:
    model, processor, _session = ready_owl
    processor.fails = True

    with pytest.raises(RuntimeError, match="processor unavailable"):
        model.predict(_request(image=np.zeros((80, 120), dtype=np.uint8)))

    assert len(processor.images) == 1
    with pytest.raises(ValueError, match="closed image"):
        processor.images[0].getpixel((0, 0))


def test_rejects_runtime_boxes_that_do_not_match_detections(
    ready_owl: tuple[owl.OwlV2Model, _Processor, _Session],
) -> None:
    model, _processor, session = ready_owl
    session.boxes = session.boxes[:, :1]

    with pytest.raises(RuntimeError, match="matching logits and center boxes"):
        model.predict(_request())


def test_cleanup_releases_the_loaded_detector(
    ready_owl: tuple[owl.OwlV2Model, _Processor, _Session],
) -> None:
    model, _processor, _session = ready_owl
    model.cleanup()
    model.cleanup()

    with pytest.raises(ModelLoadError, match="not loaded"):
        model.predict(_request())


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
