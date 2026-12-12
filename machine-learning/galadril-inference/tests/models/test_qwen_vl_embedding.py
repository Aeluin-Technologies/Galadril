"""Multimodal retrieval must pool the trained token and use the provided pixels."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from typing import Protocol, runtime_checkable

import huggingface_hub
import pytest
import torch
import transformers
from galadril_inference.models.embedding.qwen_vl import Qwen3VLEmbeddingModel
from PIL import Image


@dataclass
class FakeEncoder:
    """Return distinguishable hidden states and count native invocations."""

    device: torch.device = torch.device("cpu")
    dtype: object = torch.bfloat16
    is_quantized: bool = False
    eval_calls: int = 0
    forward_calls: int = 0
    output: Output = field(default_factory=lambda: Output())

    def eval(self) -> None:
        self.eval_calls += 1

    def __call__(self, **inputs: object) -> Output:
        assert inputs["use_cache"] is False
        self.forward_calls += 1
        return self.output


@dataclass
class Output:
    last_hidden_state: torch.Tensor = field(
        default_factory=lambda: torch.tensor(
            [
                [
                    [9.0, 0.0] + [0.0] * 62 + [7.0],
                    [3.0, 4.0] + [0.0] * 62 + [8.0],
                    [0.0, 9.0] + [0.0] * 62 + [9.0],
                ]
            ]
        )
    )


class FakeTokenizer:
    padding_side = "right"


class FakeProcessor:
    tokenizer = FakeTokenizer()
    image_processor = object()

    def __init__(self) -> None:
        self.messages: object = None
        self.images: list[Image.Image] = []
        self.consumes_pixels = False
        self.input_ids = torch.tensor([[1, 2, 0]])
        self.attention_mask = torch.tensor([[1, 1, 0]])

    def apply_chat_template(self, messages: object, **options: object) -> str:
        self.messages = messages
        assert options == {"tokenize": False, "add_generation_prompt": True}
        return "formatted"

    def __call__(
        self, *, images: list[Image.Image] | None, **inputs: object
    ) -> dict[str, torch.Tensor]:
        assert inputs["truncation"] is False
        if images is not None:
            self.images.extend(images)
            self.consumes_pixels = True
        return {
            "input_ids": self.input_ids,
            "attention_mask": self.attention_mask,
        }


@dataclass
class _Fixture:
    encoder: FakeEncoder
    processor: FakeProcessor
    checkpoint_options: dict[str, object]
    load_info: dict[str, object]


@pytest.fixture
def model_loaders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Fixture:
    for asset in (
        "model.safetensors",
        "config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "preprocessor_config.json",
        "chat_template.jinja",
    ):
        (tmp_path / asset).write_bytes(b"synthetic")
    fixture = _Fixture(FakeEncoder(), FakeProcessor(), {}, {})

    def download(**options: object) -> str:
        assert options["revision"] == "9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda"
        return str(tmp_path)

    def load_encoder(
        artifact: str, **options: object
    ) -> tuple[FakeEncoder, dict[str, object]]:
        assert artifact == str(tmp_path)
        fixture.checkpoint_options.update(options)
        fixture.encoder.dtype = options["dtype"]
        fixture.encoder.is_quantized = "quantization_config" in options
        return fixture.encoder, fixture.load_info

    def load_processor(artifact: str, **options: object) -> FakeProcessor:
        assert artifact == str(tmp_path)
        assert options["trust_remote_code"] is False
        assert options["local_files_only"] is True
        return fixture.processor

    monkeypatch.setattr(huggingface_hub, "snapshot_download", download)
    monkeypatch.setattr(
        transformers.Qwen3VLModel, "from_pretrained", load_encoder
    )
    monkeypatch.setattr(
        transformers.Qwen3VLProcessor, "from_pretrained", load_processor
    )
    return fixture


@pytest.fixture
def model(model_loaders: _Fixture) -> Qwen3VLEmbeddingModel:
    instance = Qwen3VLEmbeddingModel(dimensions=64)
    instance.load("/cache")
    return instance


def test_last_nonpadding_pooling_then_mrl_truncation_and_normalization(
    model: Qwen3VLEmbeddingModel, model_loaders: _Fixture
) -> None:
    assert model.embed("chat") == pytest.approx((0.6, 0.8) + (0.0,) * 62)
    assert not model_loaders.processor.consumes_pixels


def test_fully_padded_inputs_are_not_cached_as_valid_embeddings(
    model: Qwen3VLEmbeddingModel, model_loaders: _Fixture
) -> None:
    model_loaders.processor.attention_mask = torch.zeros(
        (1, 3), dtype=torch.long
    )

    with pytest.raises(ValueError, match="at least one active token"):
        model.embed("empty mask")
    assert model_loaders.encoder.forward_calls == 0

    model_loaders.processor.attention_mask = torch.tensor([[1, 1, 0]])
    assert model.embed("empty mask") == pytest.approx((0.6, 0.8) + (0.0,) * 62)


def test_non_finite_norm_cannot_publish_zero_embeddings(
    model: Qwen3VLEmbeddingModel, model_loaders: _Fixture
) -> None:
    model_loaders.encoder.output = Output(
        torch.full((1, 3, 65), 1e30, dtype=torch.float32)
    )

    with pytest.raises(ValueError, match="Invalid Qwen3-VL embedding output"):
        model.embed("overflowed norm")


@pytest.mark.parametrize(
    ("token_count", "mask_count", "active", "error"),
    [
        (3, 2, 1, "aligned token and mask"),
        (3, 3, 2, "attention masks must be binary"),
        (8193, 8193, 1, "context exceeded"),
    ],
)
def test_preprocessing_rejects_invalid_attention_inputs_before_inference(
    model: Qwen3VLEmbeddingModel,
    model_loaders: _Fixture,
    token_count: int,
    mask_count: int,
    active: int,
    error: str,
) -> None:
    model_loaders.processor.input_ids = torch.ones(
        (1, token_count), dtype=torch.long
    )
    model_loaders.processor.attention_mask = torch.full(
        (1, mask_count), active, dtype=torch.long
    )

    with pytest.raises(ValueError, match=error):
        model.embed("invalid native input")

    assert model_loaders.encoder.forward_calls == 0


def test_pixels_and_ocr_share_the_same_embedding_profile(
    model: Qwen3VLEmbeddingModel, model_loaders: _Fixture
) -> None:
    with io.BytesIO() as content:
        raster = Image.new("RGB", (40, 20), "white")
        try:
            raster.save(content, format="PNG")
        finally:
            raster.close()
        image = content.getvalue()
    profile = model.profile_id

    model.embed("synthetic caption", image=image)

    processor = model_loaders.processor
    assert processor.consumes_pixels
    assert [received.size for received in processor.images] == [(40, 20)]
    with pytest.raises(ValueError, match="closed image"):
        processor.images[0].getpixel((0, 0))
    assert "synthetic caption" in str(processor.messages)
    model.embed("keyword", query=True)
    assert model.profile_id == profile


def test_corrupt_images_never_fall_back_to_text_embeddings(
    model: Qwen3VLEmbeddingModel,
) -> None:
    with pytest.raises(ValueError, match="Image decoding rejected"):
        model.embed("cat", image=b"not an image")


def test_quantization_profiles_cannot_mix_and_reject_unknown_modes() -> None:
    reference = Qwen3VLEmbeddingModel(compute_type="bf16")
    quantized = Qwen3VLEmbeddingModel(compute_type="int8")
    assert reference.profile_id != quantized.profile_id
    with pytest.raises(ValueError, match="compute type"):
        Qwen3VLEmbeddingModel(compute_type="int4")


def test_embedding_reuses_identical_inputs_without_another_forward_pass(
    model_loaders: _Fixture,
) -> None:
    model = Qwen3VLEmbeddingModel(dimensions=64, private_cache=True)
    model.load("/cache")
    expected = model.embed("repeated evidence")

    assert model.embed("repeated evidence") == expected
    assert model_loaders.encoder.forward_calls == 1
    model.cleanup()
    model.load("/cache")
    assert model.embed("repeated evidence") == expected
    assert model_loaders.encoder.forward_calls == 2


@pytest.mark.parametrize("query", [False, True])
def test_shared_model_retains_no_input_vectors_between_requests(
    model: Qwen3VLEmbeddingModel, model_loaders: _Fixture, query: bool
) -> None:
    expected = model.embed("same input", query=query)
    assert model.embed("same input", query=query) == expected
    assert model_loaders.encoder.forward_calls == 2
    assert model.profile_id != Qwen3VLEmbeddingModel().profile_id


@runtime_checkable
class _TorchAoQuantization(Protocol):
    def Int8WeightOnlyConfig(self, *, version: int) -> object: ...
    def quantize_(
        self, module: torch.nn.Module, configuration: object
    ) -> object: ...


def test_int8_weight_only_runs_on_cpu_without_cuda_kernels() -> None:
    quantization = import_module("torchao.quantization")
    assert isinstance(quantization, _TorchAoQuantization)
    layer = torch.nn.Linear(64, 64, bias=False, dtype=torch.bfloat16)
    weights = torch.linspace(-0.15, 0.15, steps=64 * 64, dtype=torch.bfloat16)
    inputs = torch.linspace(-1, 1, steps=2 * 64, dtype=torch.bfloat16).reshape(
        2, 64
    )
    with torch.inference_mode():
        layer.weight.copy_(weights.reshape(64, 64))
        expected = layer.forward(inputs)
        quantization.quantize_(
            layer, quantization.Int8WeightOnlyConfig(version=2)
        )
        actual = layer.forward(inputs)
    assert torch.isfinite(actual).all()
    torch.testing.assert_close(actual, expected, atol=0.03, rtol=0.05)


@runtime_checkable
class _QuantizationConfig(Protocol):
    quant_type: object


@runtime_checkable
class _QuantizationType(Protocol):
    version: int


def test_int8_load_keeps_default_cpu_placement_without_accelerate(
    model_loaders: _Fixture,
) -> None:
    instance = Qwen3VLEmbeddingModel(compute_type="int8")
    instance.load("/cache")

    options = model_loaders.checkpoint_options
    assert "device_map" not in options
    assert options["dtype"] == torch.float32
    assert options["use_safetensors"] is True
    assert options["trust_remote_code"] is False
    config = options["quantization_config"]
    assert isinstance(config, _QuantizationConfig)
    config_type = config.quant_type
    assert isinstance(config_type, _QuantizationType)
    assert config_type.version == 2
    assert model_loaders.encoder.eval_calls == 1


def test_checkpoint_mismatch_preserves_unloaded_state(
    model_loaders: _Fixture,
) -> None:
    model_loaders.load_info["missing_keys"] = ["synthetic.layer.weight"]
    instance = Qwen3VLEmbeddingModel()

    with pytest.raises(ValueError, match="does not match"):
        instance.load("/cache")
    with pytest.raises(ValueError, match="not loaded"):
        instance.embed("query")
    assert model_loaders.encoder.eval_calls == 0


@pytest.mark.parametrize(
    "asset",
    [
        "model.safetensors",
        "tokenizer.json",
        "preprocessor_config.json",
        "chat_template.jinja",
    ],
)
def test_observation_covers_native_weights_and_preparation(
    asset: str, tmp_path: Path, model: Qwen3VLEmbeddingModel
) -> None:
    initial = model.observation
    (tmp_path / asset).write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        _ = model.observation
    model.cleanup()
    with pytest.raises(ValueError, match="not loaded"):
        _ = model.observation
    model.load("/cache")
    assert model.observation.artifact_sha256 != initial.artifact_sha256


@pytest.mark.parametrize(
    "asset", ["model.safetensors", "tokenizer.json", "preprocessor_config.json"]
)
def test_partial_artifacts_never_load(
    asset: str, tmp_path: Path, model_loaders: _Fixture
) -> None:
    (tmp_path / asset).unlink()
    with pytest.raises(ValueError, match="incomplete"):
        Qwen3VLEmbeddingModel().load("/cache")
    assert not model_loaders.encoder.eval_calls


def test_observation_rejects_an_unexpected_native_precision(
    model: Qwen3VLEmbeddingModel,
    model_loaders: _Fixture,
) -> None:
    model_loaders.encoder.dtype = torch.float32
    with pytest.raises(ValueError, match="precision"):
        _ = model.observation
    model_loaders.encoder.dtype = torch.bfloat16
    model_loaders.encoder.is_quantized = True
    with pytest.raises(ValueError, match="precision"):
        _ = model.observation


def test_observed_instruction_reaches_actual_chat_template(
    model_loaders: _Fixture,
) -> None:
    instance = Qwen3VLEmbeddingModel(
        dimensions=64, instruction="Find the passage."
    )
    instance.load("/cache")
    instance.embed("query", query=True)
    assert instance.observation.instruction == "Find the passage."
    assert model_loaders.processor.messages == [
        {
            "role": "system",
            "content": [
                {"type": "text", "text": instance.observation.instruction}
            ],
        },
        {"role": "user", "content": [{"type": "text", "text": "query"}]},
    ]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
