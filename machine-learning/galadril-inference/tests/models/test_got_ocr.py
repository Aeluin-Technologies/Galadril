"""Verify GOT-OCR request ownership without downloading model weights."""

from dataclasses import dataclass, field

import numpy as np
import pytest
import torch
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.text.got_ocr import GotOcrModel
from PIL.Image import Image
from transformers import AutoModelForImageTextToText, AutoProcessor
from transformers.feature_extraction_utils import BatchFeature


@dataclass
class _Processor:
    tokenizer: object = field(default_factory=object)
    images: list[Image] = field(default_factory=list)
    options_seen: dict[str, object] = field(default_factory=dict)
    fails: bool = False

    def __call__(
        self, images: Image | list[Image], **options: object
    ) -> BatchFeature:
        self.images.extend(images if isinstance(images, list) else [images])
        self.options_seen = options.copy()
        if self.fails:
            raise RuntimeError("processor unavailable")
        box = options.get("box")
        if isinstance(box, list):
            box.clear()
        return BatchFeature(data={"input_ids": torch.tensor([[1, 2]])})

    @staticmethod
    def decode(tokens: torch.Tensor, *, skip_special_tokens: bool) -> str:
        assert skip_special_tokens
        assert torch.equal(tokens, torch.tensor([3, 4]))
        return "recognized"


class _Model:
    def eval(self) -> "_Model":
        return self

    @staticmethod
    def generate(**options: object) -> torch.Tensor:
        assert options["do_sample"] is False
        assert options["max_new_tokens"] == 4096
        return torch.tensor([[1, 2, 3, 4]])


@pytest.fixture
def ready_ocr(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[GotOcrModel, _Processor]:
    processor = _Processor()

    def load_processor(_artifact: str, **_options: object) -> _Processor:
        return processor

    def load_model(_artifact: str, **_options: object) -> _Model:
        return _Model()

    monkeypatch.setattr(AutoProcessor, "from_pretrained", load_processor)
    monkeypatch.setattr(
        AutoModelForImageTextToText, "from_pretrained", load_model
    )
    model = GotOcrModel()
    model.load()
    return model, processor


def test_region_processing_preserves_request_coordinates(
    ready_ocr: tuple[GotOcrModel, _Processor],
) -> None:
    model, _ = ready_ocr
    image = np.zeros((4, 6), dtype=np.uint8)
    box = [0, 0, 6, 4]
    request = PredictionRequest("got_ocr", {"image": image, "box": box})

    assert model.predict(request).prediction == {"text": "recognized"}
    assert box == [0, 0, 6, 4]


def test_mult_page_ocr_owns_images_until_processor_fails(
    ready_ocr: tuple[GotOcrModel, _Processor],
) -> None:
    model, processor = ready_ocr
    processor.fails = True
    image = np.zeros((4, 6), dtype=np.uint8)
    request = PredictionRequest("got_ocr", {"images": [image, image]})

    with pytest.raises(RuntimeError, match="processor unavailable"):
        model.predict(request)

    assert len(processor.images) == 2
    for prepared in processor.images:
        with pytest.raises(ValueError, match="closed image"):
            prepared.getpixel((0, 0))


def test_invalid_format_is_rejected_before_native_preprocessing(
    ready_ocr: tuple[GotOcrModel, _Processor],
) -> None:
    model, processor = ready_ocr
    image = np.zeros((4, 6), dtype=np.uint8)

    with pytest.raises(SchemaValidationError, match="format"):
        model.predict(
            PredictionRequest("got_ocr", {"image": image, "format": "yes"})
        )

    assert processor.images == []


@pytest.mark.parametrize(
    "region",
    [
        {},
        {"color": 7},
        {"color": "  "},
        {"box": [1, 2]},
        {"box": [False, 0, 6, 4]},
        {"box": [0, 0, 7, 4]},
        {"box": [1, 0, 1, 4]},
    ],
)
def test_invalid_regions_never_reach_the_processor(
    ready_ocr: tuple[GotOcrModel, _Processor], region: dict[str, object]
) -> None:
    model, processor = ready_ocr
    image = np.zeros((4, 6), dtype=np.uint8)
    request = PredictionRequest(
        "got_ocr", {"image": image, "action": "region", **region}
    )

    with pytest.raises(SchemaValidationError):
        model.predict(request)

    assert processor.images == []


def test_color_region_does_not_require_a_box(
    ready_ocr: tuple[GotOcrModel, _Processor],
) -> None:
    model, processor = ready_ocr
    image = np.zeros((4, 6), dtype=np.uint8)

    result = model.predict(
        PredictionRequest("got_ocr", {"image": image, "color": "red"})
    )

    assert result.prediction == {"text": "recognized"}
    assert processor.options_seen == {"return_tensors": "pt", "color": "red"}


def test_cleanup_releases_the_runtime_idempotently(
    ready_ocr: tuple[GotOcrModel, _Processor],
) -> None:
    model, _ = ready_ocr
    model.cleanup()
    model.cleanup()

    with pytest.raises(ModelLoadError, match="not loaded"):
        model.predict(PredictionRequest("got_ocr", {}))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
