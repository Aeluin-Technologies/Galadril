"""Regression tests for the Prithvi configuration and tensor boundaries."""

import json
import math
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TypeIs

import numpy as np
import pytest
import torch
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.image import prithvi
from galadril_inference.models.image.prithvi import PrithviEOModel
from numpy.typing import NDArray
from torch import Tensor


def test_prithvi_rejects_non_object_artifact_configuration(
    tmp_path: Path,
) -> None:
    (tmp_path / "config.json").write_text(
        json.dumps({"pretrained_cfg": []}), encoding="utf-8"
    )
    (tmp_path / "Prithvi_EO_V2_600M.pt").touch()

    with pytest.raises(ModelLoadError, match="pretrained_cfg"):
        PrithviEOModel().load(str(tmp_path))


def _write_upstream_configuration(tmp_path: Path, **overrides: object) -> None:
    config: dict[str, object] = {
        "img_size": 224,
        "patch_size": [1, 14, 14],
        "num_frames": 4,
        "in_chans": 6,
        "embed_dim": 1280,
        "depth": 32,
        "num_heads": 16,
        "mlp_ratio": 4,
        "decoder_embed_dim": 512,
        "decoder_depth": 8,
        "decoder_num_heads": 16,
        "coords_encoding": [],
        "bands": ["B02", "B03", "B04", "B05", "B06", "B07"],
        "mean": [1087.0, 1342.0, 1433.0, 2734.0, 1958.0, 1363.0],
        "std": [2248.0, 2179.0, 2178.0, 1850.0, 1242.0, 1049.0],
    }
    config.update(overrides)
    (tmp_path / "config.json").write_text(
        json.dumps({"pretrained_cfg": config}), encoding="utf-8"
    )


@pytest.mark.parametrize("wrapped", [False, True])
def test_prithvi_loads_bare_and_wrapped_tensor_weights(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wrapped: bool
) -> None:
    _write_upstream_configuration(tmp_path)
    projection = torch.nn.Linear(1, 1, bias=False)

    def miniature_model(_configuration: object) -> torch.nn.Linear:
        return projection

    monkeypatch.setattr(prithvi, "_PrithviMAE", miniature_model)
    weight = torch.tensor([[2.0]])
    state = {"module.weight": weight, "encoder.pos_embed": torch.zeros(1)}
    torch.save(
        {"state_dict": state} if wrapped else state,
        tmp_path / "Prithvi_EO_V2_600M.pt",
    )

    PrithviEOModel().load(str(tmp_path), device="cpu")

    torch.testing.assert_close(projection.weight, weight)
    assert not projection.training


@pytest.mark.parametrize(
    ("parameter", "message"),
    [
        ({"model.weight": "not a tensor"}, "parameter values must be tensors"),
        (
            {"model.weight": torch.ones((1, 1)).to_sparse()},
            "dense CPU floating-point",
        ),
        (
            {"model.weight": torch.ones((1, 1), dtype=torch.int64)},
            "dense CPU floating-point",
        ),
        (
            {"model.weight": torch.ones(1), "module.weight": torch.ones(1)},
            "duplicate parameter names",
        ),
    ],
)
def test_prithvi_rejects_malformed_weights_before_constructing_model(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    parameter: dict[str, object],
    message: str,
) -> None:
    _write_upstream_configuration(tmp_path)
    torch.save({"state_dict": parameter}, tmp_path / "Prithvi_EO_V2_600M.pt")

    def unexpected_model(_configuration: object) -> torch.nn.Module:
        pytest.fail(
            "Malformed checkpoints must fail before model construction."
        )

    monkeypatch.setattr(prithvi, "_PrithviMAE", unexpected_model)

    with pytest.raises(ModelLoadError, match=message):
        PrithviEOModel().load(str(tmp_path), device="cpu")


@pytest.mark.parametrize(
    "shape",
    [(0, 6, 1, 14, 14), (1, 6, 0, 14, 14), (1, 6, 1, 0, 14)],
)
def test_prithvi_rejects_empty_image_dimensions(
    monkeypatch: pytest.MonkeyPatch,
    shape: tuple[int, int, int, int, int],
) -> None:
    model = PrithviEOModel()
    monkeypatch.setattr(model, "_model", object())
    request = PredictionRequest(
        model_name="prithvi_eo_2_600m",
        features={
            "action": "embedding",
            "image": torch.empty(shape),
            "layout": "BCTHW",
        },
    )

    with pytest.raises(SchemaValidationError, match="non-empty"):
        model.predict(request)


def _miniature_weights() -> dict[str, Tensor]:
    """Build a reproducible state dictionary for a two-block encoder."""
    weight_shapes = {
        "encoder.cls_token": (1, 1, 16),
        "encoder.patch_embed.proj.weight": (16, 6, 1, 2, 2),
        "encoder.patch_embed.proj.bias": (16,),
        "encoder.norm.weight": (16,),
        "encoder.norm.bias": (16,),
        "decoder.mask_token": (1, 1, 16),
        "decoder.decoder_embed.weight": (16, 16),
        "decoder.decoder_embed.bias": (16,),
        "decoder.decoder_norm.weight": (16,),
        "decoder.decoder_norm.bias": (16,),
        "decoder.decoder_pred.weight": (24, 16),
        "decoder.decoder_pred.bias": (24,),
    }
    block_parameters = {
        "norm1.weight": (16,),
        "norm1.bias": (16,),
        "attn.qkv.weight": (48, 16),
        "attn.qkv.bias": (48,),
        "attn.proj.weight": (16, 16),
        "attn.proj.bias": (16,),
        "norm2.weight": (16,),
        "norm2.bias": (16,),
        "mlp.fc1.weight": (32, 16),
        "mlp.fc1.bias": (32,),
        "mlp.fc2.weight": (16, 32),
        "mlp.fc2.bias": (16,),
    }
    for block in (
        "encoder.blocks.0",
        "encoder.blocks.1",
        "decoder.decoder_blocks.0",
    ):
        weight_shapes.update(
            {
                f"{block}.{name}": shape
                for name, shape in block_parameters.items()
            }
        )

    rng = torch.Generator().manual_seed(19)
    return {
        name: (
            torch.ones(shape)
            if "norm" in name and name.endswith(".weight")
            else torch.randn(shape, generator=rng) * 0.02
        )
        for name, shape in weight_shapes.items()
    }


@pytest.fixture(scope="module")
def miniature_checkpoint(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("prithvi")
    _write_upstream_configuration(
        root,
        img_size=4,
        patch_size=[1, 2, 2],
        num_frames=2,
        embed_dim=16,
        depth=2,
        num_heads=4,
        mlp_ratio=2,
        decoder_embed_dim=16,
        decoder_depth=1,
        decoder_num_heads=4,
        mean=[0.0] * 6,
        std=[2.0] * 6,
    )
    torch.save(_miniature_weights(), root / "Prithvi_EO_V2_600M.pt")
    return root


def _load_miniature(root: Path, *, dtype: str = "float32") -> PrithviEOModel:
    model = PrithviEOModel()

    def allow_miniature(_configuration: object) -> None:
        return

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            PrithviEOModel,
            "_validate_upstream_config",
            staticmethod(allow_miniature),
        )
        model.load(str(root), device="cpu", dtype=dtype)
    return model


@pytest.fixture(scope="module")
def miniature_prithvi(miniature_checkpoint: Path) -> Generator[PrithviEOModel]:
    previous_threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        yield _load_miniature(miniature_checkpoint)
    finally:
        torch.set_num_threads(previous_threads)


def _predict(
    model: PrithviEOModel,
    image: Tensor,
    action: str,
    **overrides: object,
) -> Mapping[str, object]:
    features: dict[str, object] = {
        "image": image,
        "action": action,
        "tile_size": 4,
        "layout": "BCTHW",
        "normalized": True,
    }
    features.update(overrides)
    return model.predict(
        PredictionRequest(model_name=model.meta().name, features=features)
    ).prediction


def _is_array(value: object) -> TypeIs[NDArray[np.generic]]:
    return isinstance(value, np.ndarray)


def _array(value: object) -> NDArray[np.generic]:
    assert _is_array(value)
    return value


def _is_float32_array(value: object) -> TypeIs[NDArray[np.float32]]:
    return _is_array(value) and value.dtype == np.dtype(np.float32)


def _float32_array(value: object) -> NDArray[np.float32]:
    assert _is_float32_array(value)
    return value


@contextmanager
def _reconstruction_seed() -> Generator[None]:
    generator = torch.default_generator
    state = generator.get_state()
    generator.manual_seed(71)
    try:
        yield
    finally:
        generator.set_state(state)


def _is_mapping(value: object) -> TypeIs[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _feature_layers(output: Mapping[str, object]) -> Mapping[object, object]:
    layers = output["features"]
    assert _is_mapping(layers)
    return layers


@pytest.mark.parametrize(
    ("batch", "frames", "height", "width", "tile", "micro_batch"),
    [
        (1, 1, 1, 1, 4, 1),
        (2, 1, 3, 7, 4, 2),
        (1, 3, 6, 5, None, 1),
        (2, 2, 7, 9, 2, 3),
    ],
)
def test_prithvi_reconstruction_preserves_visible_pixels_and_unpadded_geometry(
    miniature_prithvi: PrithviEOModel,
    batch: int,
    frames: int,
    height: int,
    width: int,
    tile: int | None,
    micro_batch: int,
) -> None:
    image = torch.arange(
        batch * 6 * frames * height * width, dtype=torch.float32
    )
    image = image.reshape(batch, 6, frames, height, width) / 100
    with _reconstruction_seed():
        output = _predict(
            miniature_prithvi,
            image,
            "raw",
            batch_size=micro_batch,
            tile_size=tile,
            mask_ratio=0.75,
            return_normalized=True,
        )

    reconstruction = _array(output["reconstruction"])
    mask = _array(output["mask"])
    patches = _array(output["prediction"])
    loss = output["loss"]
    tile_height = tile or 2 * math.ceil(height / 2)
    tile_width = tile or 2 * math.ceil(width / 2)
    assert reconstruction.shape == (batch, 6, frames, height, width)
    assert mask.shape == (batch, 1, frames, height, width)
    assert np.issubdtype(mask.dtype, np.bool_)
    assert patches.shape == (
        batch * math.ceil(height / tile_height) * math.ceil(width / tile_width),
        frames * tile_height * tile_width // 4,
        24,
    )
    assert isinstance(loss, float) and math.isfinite(loss) and loss >= 0
    visible = np.broadcast_to(np.logical_not(mask), reconstruction.shape)
    np.testing.assert_array_equal(
        reconstruction[visible], image.numpy()[visible]
    )
    assert output["prediction_layout"] == "NLP"


@pytest.mark.parametrize(
    ("batch", "frames", "height", "width"),
    [(1, 1, 1, 1), (2, 1, 3, 7), (1, 3, 6, 5), (2, 2, 7, 9)],
)
def test_prithvi_feature_maps_stitch_tokens_in_image_order(
    miniature_prithvi: PrithviEOModel,
    batch: int,
    frames: int,
    height: int,
    width: int,
) -> None:
    image = torch.arange(
        batch * 6 * frames * height * width, dtype=torch.float32
    )
    image = image.reshape(batch, 6, frames, height, width) / 100
    tokens = _predict(
        miniature_prithvi, image, "features", output_layers=[-1, 0, 0]
    )
    maps = _predict(
        miniature_prithvi,
        image,
        "features",
        output_layers=[-2, 1],
        feature_format="maps",
        batch_size=3,
    )

    assert maps["layers"] == tokens["layers"] == [0, 1]
    rows = math.ceil(height / 4)
    cols = math.ceil(width / 4)
    patch_rows = math.ceil(height / 2)
    patch_cols = math.ceil(width / 2)
    for layer in ("0", "1"):
        layer_maps = _float32_array(_feature_layers(maps)[layer])
        layer_tokens = _float32_array(_feature_layers(tokens)[layer])
        assert layer_maps.shape == (batch, 16, frames, patch_rows, patch_cols)
        for sample in range(batch):
            for row in range(patch_rows):
                for col in range(patch_cols):
                    window = (sample * rows + row // 2) * cols + col // 2
                    offset = 1 + (row % 2) * 2 + col % 2
                    expected = layer_tokens[window, offset::4, :]
                    actual = layer_maps[sample, :, :, row, col].T
                    np.testing.assert_allclose(
                        actual, expected, rtol=2e-5, atol=2e-6
                    )


@pytest.mark.parametrize(
    ("layout", "arrangement"),
    [
        ("CHW", (0, 1, 2)),
        ("HWC", (1, 2, 0)),
        ("CTHW", (0, 1, 2, 3)),
        ("TCHW", (1, 0, 2, 3)),
        ("THWC", (1, 2, 3, 0)),
        ("BCTHW", (0, 1, 2, 3, 4)),
        ("BTCHW", (0, 2, 1, 3, 4)),
        ("BTHWC", (0, 2, 3, 4, 1)),
    ],
)
def test_prithvi_auto_layout_matches_the_declared_channel_order(
    miniature_prithvi: PrithviEOModel,
    layout: str,
    arrangement: tuple[int, ...],
) -> None:
    canonical = torch.arange(6 * 2 * 3 * 5, dtype=torch.float32).reshape(
        1, 6, 2, 3, 5
    )
    physical = canonical
    if len(arrangement) <= 4:
        physical = physical[0]
    if len(arrangement) == 3:
        physical = physical[:, 0]
        canonical = canonical[:, :, :1]
    physical = physical.permute(arrangement)

    expected = _predict(miniature_prithvi, canonical, "embedding")
    inferred = _predict(miniature_prithvi, physical, "embedding", layout="auto")
    declared = _predict(miniature_prithvi, physical, "embedding", layout=layout)

    np.testing.assert_array_equal(
        _array(inferred["embedding"]), _array(expected["embedding"])
    )
    np.testing.assert_array_equal(
        _array(declared["embedding"]), _array(expected["embedding"])
    )


@pytest.mark.parametrize("pooling", ["cls", "mean"])
def test_prithvi_embedding_is_pooled_per_image_from_final_layer(
    miniature_prithvi: PrithviEOModel,
    pooling: str,
) -> None:
    image = (
        torch.arange(2 * 6 * 2 * 3 * 7, dtype=torch.float32).reshape(
            2, 6, 2, 3, 7
        )
        / 100
    )
    tokens = _feature_layers(_predict(miniature_prithvi, image, "features"))
    final_tokens = _float32_array(tokens["1"])
    pooled = (
        final_tokens[:, 0]
        if pooling == "cls"
        else final_tokens[:, 1:].mean(axis=1)
    )
    expected = pooled.reshape(2, 2, 16).mean(axis=1)
    expected /= np.linalg.norm(expected, axis=1, keepdims=True)

    result = _predict(
        miniature_prithvi, image, "embedding", pooling=pooling, batch_size=2
    )

    assert result["pooling"] == pooling
    assert result["embedding_dim"] == 16
    np.testing.assert_allclose(
        _float32_array(result["embedding"]), expected, rtol=2e-5, atol=2e-6
    )


def test_prithvi_reconstruction_masks_at_least_one_patch_for_tiny_ratio(
    miniature_prithvi: PrithviEOModel,
) -> None:
    image = torch.ones((1, 6, 2, 4, 4))
    with _reconstruction_seed():
        result = _predict(
            miniature_prithvi,
            image,
            "reconstruction",
            mask_ratio=1e-20,
            return_normalized=False,
        )

    loss = result["loss"]
    assert isinstance(loss, float) and math.isfinite(loss)
    mask = _array(result["mask"])
    assert np.count_nonzero(mask) == 4
    visible = np.broadcast_to(np.logical_not(mask), (1, 6, 2, 4, 4))
    np.testing.assert_array_equal(
        _array(result["reconstruction"])[visible], 2.0
    )


@pytest.mark.parametrize(
    ("action", "key"), [("embedding", "embedding"), ("raw", "reconstruction")]
)
def test_prithvi_bfloat16_returns_numpy_arrays(
    miniature_checkpoint: Path,
    action: str,
    key: str,
) -> None:
    model = _load_miniature(miniature_checkpoint, dtype="bfloat16")
    result = _predict(model, torch.ones((1, 6, 2, 4, 4)), action)

    assert _array(result[key]).dtype == np.float32
    if action == "raw":
        assert _array(result["prediction"]).dtype == np.float32


def test_prithvi_rejects_an_unsupported_decoder_before_reading_weights(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_upstream_configuration(tmp_path, decoder_embed_dim=1024)
    (tmp_path / "Prithvi_EO_V2_600M.pt").touch()

    def unexpected_weight_read(*_args: object, **_kwargs: object) -> object:
        pytest.fail(
            "Unsupported architectures must fail before reading weights."
        )

    monkeypatch.setattr(torch, "load", unexpected_weight_read)

    with pytest.raises(ModelLoadError, match="decoder_embed_dim"):
        PrithviEOModel().load(str(tmp_path), device="cpu")


@pytest.mark.parametrize(
    ("action", "options", "message"),
    [
        ("raw", {"batch_size": 0}, "batch_size"),
        ("embedding", {"pooling": "median"}, "pooling"),
        ("features", {"feature_format": "list"}, "feature_format"),
        ("features", {"output_layers": []}, "At least one output layer"),
        ("features", {"output_layers": ["1"]}, "Every output layer"),
        ("features", {"output_layers": [2]}, "outside"),
        ("features", {"output_layers": "0"}, "integer array"),
        ("reconstruction", {"mask_ratio": "wrong"}, "must be a number"),
        ("reconstruction", {"mask_ratio": object()}, "must be a number"),
        ("reconstruction", {"mask_ratio": 1.0}, "strictly between"),
    ],
)
def test_prithvi_rejects_invalid_options_before_making_windows(
    miniature_prithvi: PrithviEOModel,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
    options: Mapping[str, object],
    message: str,
) -> None:
    def unexpected_windows(*_args: object, **_kwargs: object) -> object:
        pytest.fail(
            "Invalid geometry-independent options must fail before tiling."
        )

    monkeypatch.setattr(PrithviEOModel, "_make_windows", unexpected_windows)

    with pytest.raises(SchemaValidationError, match=message):
        _predict(
            miniature_prithvi, torch.ones((1, 6, 2, 4, 4)), action, **options
        )


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"tile_size": 0}, "positive integer or null"),
        ({"tile_size": 3}, "must be divisible"),
        ({"layout": "CTHW"}, "incompatible with rank"),
        ({"layout": "unknown"}, "incompatible with rank"),
    ],
)
def test_prithvi_rejects_invalid_image_geometry(
    miniature_prithvi: PrithviEOModel,
    options: Mapping[str, object],
    message: str,
) -> None:
    with pytest.raises(SchemaValidationError, match=message):
        _predict(
            miniature_prithvi,
            torch.ones((1, 6, 2, 4, 4)),
            "embedding",
            **options,
        )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
