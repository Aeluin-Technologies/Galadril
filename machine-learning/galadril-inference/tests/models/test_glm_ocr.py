"""Exercise the GLM OCR boundary without downloading model weights."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

import numpy as np
import pytest
import torch
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.text.glm_ocr import GlmOcrModel
from PIL.Image import Image
from transformers import AutoModelForImageTextToText, AutoProcessor
from transformers.feature_extraction_utils import BatchFeature


@dataclass
class _Config:
    use_cache: bool = False
    eos_token_id: int = 2
    pad_token_id: int = 0


class _Model:
    config = _Config()
    generation_config = _Config()

    @staticmethod
    def to(_device: str) -> None:
        pass

    @staticmethod
    def eval() -> None:
        pass

    @staticmethod
    def requires_grad_(_required: bool) -> None:
        pass

    @staticmethod
    def parameters() -> Iterator[torch.Tensor]:
        yield torch.zeros(1)

    @staticmethod
    def generate(**options: object) -> torch.Tensor:
        assert "token_type_ids" not in options
        assert options["do_sample"] is False
        assert options["eos_token_id"] == 2
        input_ids = options.get("input_ids")
        assert isinstance(input_ids, torch.Tensor)
        completion = torch.arange(31, 31 + input_ids.shape[0]).unsqueeze(1)
        return torch.cat((input_ids, completion), dim=1)


@dataclass
class _Processor:
    texts: list[str]
    images: list[Image] = field(default_factory=list)
    conversation: list[dict[str, object]] = field(default_factory=list)

    def apply_chat_template(
        self,
        conversation: list[dict[str, object]],
        *,
        tokenize: bool,
        add_generation_prompt: bool,
    ) -> str:
        assert not tokenize and add_generation_prompt
        self.conversation = conversation
        return "OCR prompt"

    def __call__(
        self,
        *,
        text: list[str],
        images: list[Image],
        padding: bool,
        return_tensors: str,
    ) -> BatchFeature:
        assert text == ["OCR prompt"] * len(images)
        assert padding and return_tensors == "pt"
        self.images.extend(images)
        rows = len(images)
        return BatchFeature(
            data={
                "input_ids": torch.arange(11, 11 + 2 * rows).reshape(rows, 2),
                "token_type_ids": torch.zeros((rows, 2), dtype=torch.long),
            }
        )

    def batch_decode(
        self,
        tokens: torch.Tensor,
        *,
        skip_special_tokens: bool,
        clean_up_tokenization_spaces: bool,
    ) -> list[str]:
        assert skip_special_tokens and not clean_up_tokenization_spaces
        continuation = torch.arange(31, 31 + len(self.images)).unsqueeze(1)
        assert torch.equal(tokens, continuation)
        return self.texts


def _request() -> PredictionRequest:
    image = np.zeros((3, 5), dtype=np.uint8)
    return PredictionRequest("glm_ocr", {"images": [image, image]})


def _loaded_model(
    monkeypatch: pytest.MonkeyPatch, processor: _Processor
) -> GlmOcrModel:
    def load_processor(_artifact: str, **_options: object) -> _Processor:
        return processor

    def load_model(
        pretrained_model_name_or_path: str, **_options: object
    ) -> _Model:
        assert pretrained_model_name_or_path
        return _Model()

    monkeypatch.setattr(AutoProcessor, "from_pretrained", load_processor)
    monkeypatch.setattr(
        AutoModelForImageTextToText, "from_pretrained", load_model
    )
    model = GlmOcrModel(device="cpu")
    model.load()
    return model


def test_preserves_page_order_and_decodes_only_new_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = _loaded_model(monkeypatch, _Processor([" first ", "second\n"]))

    assert model.predict(_request()).prediction == {
        "texts": ["first", "second"],
        "task": "text",
    }


def test_rejects_missing_page_instead_of_shifting_ocr_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processor = _Processor(["a single page"])
    model = _loaded_model(monkeypatch, processor)

    with pytest.raises(RuntimeError, match="one text per image"):
        model.predict(_request())

    assert len(processor.images) == 2
    for image in processor.images:
        with pytest.raises(ValueError, match="closed image"):
            image.getpixel((0, 0))


def test_load_pins_one_revision_and_disables_executable_artifacts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    options_seen: dict[str, Mapping[str, object]] = {}

    def load_processor(_artifact: str, **options: object) -> _Processor:
        options_seen["processor"] = options
        return _Processor([])

    def load_model(
        pretrained_model_name_or_path: str, **options: object
    ) -> _Model:
        assert pretrained_model_name_or_path
        options_seen["model"] = options
        return _Model()

    monkeypatch.setattr(AutoProcessor, "from_pretrained", load_processor)
    monkeypatch.setattr(
        AutoModelForImageTextToText, "from_pretrained", load_model
    )
    artifact_revision = "1" * 40
    model = GlmOcrModel(device="cpu", revision=artifact_revision)

    model.load()

    assert options_seen["processor"]["revision"] == artifact_revision
    assert options_seen["model"]["revision"] == artifact_revision
    assert options_seen["processor"].get("trust_remote_code") is False
    assert options_seen["model"].get("trust_remote_code") is False
    assert options_seen["model"].get("use_safetensors") is True
    assert options_seen["model"].get("dtype") is torch.float32


def test_failed_processor_load_leaves_no_prediction_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def load_processor(_artifact: str, **_options: object) -> object:
        return object()

    def model_load_must_not_start(
        pretrained_model_name_or_path: str, **_options: object
    ) -> _Model:
        raise AssertionError(
            f"Model load started after invalid processor: {pretrained_model_name_or_path}"
        )

    monkeypatch.setattr(AutoProcessor, "from_pretrained", load_processor)
    monkeypatch.setattr(
        AutoModelForImageTextToText,
        "from_pretrained",
        model_load_must_not_start,
    )
    model = GlmOcrModel(device="cpu")

    with pytest.raises(ModelLoadError, match="incompatible OCR processor"):
        model.load()

    with pytest.raises(ModelLoadError, match="not loaded"):
        model.predict(_request())


@pytest.mark.parametrize(
    "box",
    [None, [True, 1, 4, 3], [0, "1", 4, 3], [2, 1, 2, 3], [2, 1, 6, 3]],
)
def test_invalid_regions_never_reach_the_processor(
    monkeypatch: pytest.MonkeyPatch, box: object
) -> None:
    processor = _Processor([])
    model = _loaded_model(monkeypatch, processor)
    image = np.zeros((3, 5), dtype=np.uint8)

    with pytest.raises(SchemaValidationError, match="'box'"):
        model.predict(
            PredictionRequest("glm_ocr", {"image": image, "box": box})
        )

    assert processor.images == []


def test_region_uses_exclusive_end_coordinates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    processor = _Processor([" region "])
    model = _loaded_model(monkeypatch, processor)
    image = np.zeros((3, 5), dtype=np.uint8)
    request = PredictionRequest(
        "glm_ocr", {"image": image, "box": (1, 1, 4, 3), "task": "table"}
    )

    assert model.predict(request).prediction == {
        "text": "region",
        "task": "table",
        "box": [1, 1, 4, 3],
    }
    assert [region.size for region in processor.images] == [(3, 2)]


@pytest.mark.parametrize(
    ("features", "expected_prompt"),
    [
        ({"prompt": "  Find invoice numbers  "}, "Find invoice numbers"),
        (
            {"json_schema": {"type": "object"}},
            "Extract the information from the image and return only valid JSON "
            'matching exactly this schema:\n{"type":"object"}',
        ),
    ],
)
def test_extraction_builds_the_requested_prompt(
    monkeypatch: pytest.MonkeyPatch,
    features: dict[str, object],
    expected_prompt: str,
) -> None:
    processor = _Processor(["{}"])
    model = _loaded_model(monkeypatch, processor)
    image = np.zeros((3, 5), dtype=np.uint8)
    request = PredictionRequest(
        "glm_ocr",
        {"image": image, "task": "information_extraction", **features},
    )

    assert model.predict(request).prediction["text"] == "{}"
    assert processor.conversation == [
        {
            "role": "user",
            "content": [
                {"type": "image"},
                {"type": "text", "text": expected_prompt},
            ],
        }
    ]


@pytest.mark.parametrize(
    ("features", "error"),
    [
        ({}, "'prompt' or a non-empty 'json_schema'"),
        ({"prompt": " "}, "'prompt' must be a non-empty string"),
        (
            {"json_schema": {"default": object()}},
            "'json_schema' must contain valid JSON",
        ),
        (
            {"json_schema": {"default": float("nan")}},
            "'json_schema' must contain valid JSON",
        ),
    ],
)
def test_invalid_extraction_never_reaches_the_processor(
    monkeypatch: pytest.MonkeyPatch, features: dict[str, object], error: str
) -> None:
    processor = _Processor(["{}"])
    model = _loaded_model(monkeypatch, processor)
    image = np.zeros((3, 5), dtype=np.uint8)
    request = PredictionRequest(
        "glm_ocr",
        {"image": image, "task": "information_extraction", **features},
    )

    with pytest.raises(SchemaValidationError, match=error):
        model.predict(request)

    assert processor.images == []


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
