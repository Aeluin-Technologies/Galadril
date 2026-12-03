"""Regression tests for the Prithvi configuration and tensor boundaries."""

import json
from pathlib import Path

import pytest
import torch
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.image import prithvi
from galadril_inference.models.image.prithvi import PrithviEOModel


def test_prithvi_rejects_non_object_artifact_configuration(
    tmp_path: Path,
) -> None:
    (tmp_path / "config.json").write_text(
        json.dumps({"pretrained_cfg": []}), encoding="utf-8"
    )
    (tmp_path / "Prithvi_EO_V2_600M.pt").touch()

    with pytest.raises(ModelLoadError, match="pretrained_cfg"):
        PrithviEOModel().load(str(tmp_path))


def _write_upstream_configuration(tmp_path: Path) -> None:
    config = {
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


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
