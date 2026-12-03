"""Exercise the GLM OCR boundary without downloading model weights."""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field

import numpy as np
import pytest
import torch
from galadril_inference.common.exceptions import ModelLoadError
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
        return torch.tensor([[11, 12, 31], [13, 14, 32]])


@dataclass
class _Processor:
    texts: list[str]
    images: list[Image] = field(default_factory=list)

    @staticmethod
    def apply_chat_template(
        _conversation: object, *, tokenize: bool, add_generation_prompt: bool
    ) -> str:
        assert not tokenize and add_generation_prompt
        return "OCR prompt"

    def __call__(
        self,
        *,
        text: list[str],
        images: list[Image],
        padding: bool,
        return_tensors: str,
    ) -> BatchFeature:
        assert text == ["OCR prompt", "OCR prompt"]
        assert padding and return_tensors == "pt"
        self.images.extend(images)
        return BatchFeature(
            data={
                "input_ids": torch.tensor([[11, 12], [13, 14]]),
                "token_type_ids": torch.zeros((2, 2), dtype=torch.long),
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
        assert torch.equal(tokens, torch.tensor([[31], [32]]))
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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
