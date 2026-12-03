"""Public GeoCLIP contracts with real image and tensor fixtures on CPU."""

from __future__ import annotations

import asyncio
import sys
import types
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

import pytest
import torch
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.osint import geoclip
from galadril_inference.models.osint.geoclip import GeoCLIPModel
from PIL import Image
from torch import Tensor


@dataclass
class _ImageLocator:
    gps_gallery: Tensor = field(default_factory=lambda: torch.zeros((6, 2)))
    locations: Tensor = field(
        default_factory=lambda: torch.tensor([[10.0, -20.0], [30.0, 40.0]])
    )
    probabilities: Tensor = field(
        default_factory=lambda: torch.tensor([0.75, 0.125])
    )
    opened_source: BinaryIO | None = None
    prepared_device: str | None = None
    called: int = 0
    cancel: bool = False

    def to(self, device: str) -> _ImageLocator:
        self.prepared_device = device
        return self

    def eval(self) -> _ImageLocator:
        return self

    def predict(
        self, source: str | Path | BinaryIO, /, *, top_k: int
    ) -> tuple[Tensor, Tensor]:
        self.called += 1
        if not isinstance(source, (str, Path)):
            self.opened_source = source
            with Image.open(source) as image:
                assert image.size == (4, 3)
                assert image.getpixel((0, 0)) == (21, 33, 45)
        if self.cancel:
            raise asyncio.CancelledError
        return self.locations[:top_k], self.probabilities[:top_k]


@dataclass
class _LocationEncoder:
    prepared_device: str | None = None
    received: Tensor | None = None
    override: Tensor | None = None

    def to(self, device: str) -> _LocationEncoder:
        self.prepared_device = device
        return self

    def eval(self) -> _LocationEncoder:
        return self

    def __call__(self, value: Tensor) -> Tensor:
        assert not torch.is_grad_enabled()
        self.received = value
        if self.override is not None:
            return self.override
        return value * 0.5


@dataclass
class _Backend:
    image: _ImageLocator = field(default_factory=_ImageLocator)
    location: _LocationEncoder = field(default_factory=_LocationEncoder)
    location_failure: bool = False

    def GeoCLIP(self) -> _ImageLocator:
        return self.image

    def LocationEncoder(self) -> _LocationEncoder:
        if self.location_failure:
            raise RuntimeError("location encoder fixture failed")
        return self.location


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> _Backend:
    fixture = _Backend()
    package = types.ModuleType("geoclip")
    vars(package).update(
        GeoCLIP=fixture.GeoCLIP, LocationEncoder=fixture.LocationEncoder
    )
    monkeypatch.setitem(sys.modules, "geoclip", package)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    monkeypatch.setattr(torch.cuda, "empty_cache", lambda: None)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: False)
    return fixture


@pytest.fixture
def image_path(tmp_path: Path) -> Path:
    path = tmp_path / "fixture.png"
    with Image.new("RGB", (4, 3), (21, 33, 45)) as image:
        image.save(path)
    return path


def _predict(model: GeoCLIPModel, **features: object) -> Mapping[str, object]:
    return model.predict(
        PredictionRequest(model_name="geoclip", features=features)
    ).prediction


def test_geoclip_image_prediction_preserves_order_and_closes_source(
    tmp_path: Path,
    image_path: Path,
    backend: _Backend,
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")

    result = model.predict(
        PredictionRequest(
            model_name="geoclip",
            features={"image_path": image_path, "top_k": 2},
        )
    )

    assert result.confidence == 0.75
    assert result.prediction == {
        "task": "image_to_gps",
        "predictions": [
            {"latitude": 10.0, "longitude": -20.0, "probability": 0.75},
            {"latitude": 30.0, "longitude": 40.0, "probability": 0.125},
        ],
    }
    source = backend.image.opened_source
    assert source is not None and source.closed


@pytest.mark.parametrize("top_k", [0, -1, 7, True, 2.5, "2", None])
def test_geoclip_rejects_invalid_top_k_before_localizing(
    tmp_path: Path,
    image_path: Path,
    backend: _Backend,
    top_k: object,
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")

    with pytest.raises(SchemaValidationError, match="top_k"):
        _predict(model, image_path=str(image_path), top_k=top_k)
    assert backend.image.called == 0


@pytest.mark.parametrize("invalid", [False, 5, [], {}, "", "invalid\0name"])
def test_geoclip_validates_local_image_path(
    tmp_path: Path,
    backend: _Backend,
    invalid: object,
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")

    with pytest.raises(SchemaValidationError, match="image_path"):
        _predict(model, image_path=invalid)
    assert backend.image.called == 0


def test_geoclip_rejects_non_image_and_oversized_headers_before_localizing(
    tmp_path: Path,
    image_path: Path,
    backend: _Backend,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")
    text = tmp_path / "a.txt"
    text.write_text("not an image")

    with pytest.raises(SchemaValidationError, match="image"):
        _predict(model, image_path=text, top_k=1)
    monkeypatch.setattr(geoclip, "_MAX_IMAGE_PIXELS", 8, raising=False)
    with pytest.raises(SchemaValidationError, match="pixel limit"):
        _predict(model, image_path=image_path, top_k=1)
    assert backend.image.called == 0


def test_geoclip_rejects_missing_or_oversized_files_before_prediction(
    tmp_path: Path,
    image_path: Path,
    backend: _Backend,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")
    with pytest.raises(FileNotFoundError, match="not found"):
        _predict(model, image_path=tmp_path / "missing.png", top_k=1)
    monkeypatch.setattr(geoclip, "_MAX_IMAGE_BYTES", 8)
    with pytest.raises(SchemaValidationError, match="byte limit"):
        _predict(model, image_path=image_path, top_k=1)

    assert backend.image.called == 0


@pytest.mark.parametrize(
    ("points", "expected"),
    [
        ([30, -40], [[15.0, -20.0]]),
        ([[-90, -180], [90, 180]], [[-45.0, -90.0], [45.0, 90.0]]),
    ],
)
def test_geoclip_encodes_bare_or_batched_gps_points_in_order(
    tmp_path: Path,
    backend: _Backend,
    points: object,
    expected: list[list[float]],
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")

    result = _predict(model, task="gps_to_embedding", gps_data=points)

    assert result == {
        "task": "gps_to_embedding",
        "embeddings": expected,
        "shape": [len(expected), 2],
    }
    received = backend.location.received
    assert received is not None
    assert received.device.type == "cpu"
    assert received.dtype == torch.float32


@pytest.mark.parametrize(
    "points",
    [
        [],
        [91, 0],
        [0, -181],
        [True, 1],
        ["9", 1],
        [float("nan"), 0],
        [1, float("inf")],
        [1],
        [[1, 2], [3]],
        [[0, 0]] * 1025,
    ],
    ids=[
        "empty",
        "latitude",
        "longitude",
        "bool",
        "string",
        "nan",
        "inf",
        "short",
        "ragged",
        "overflow",
    ],
)
def test_geoclip_rejects_invalid_gps_before_encountering_torch(
    tmp_path: Path,
    backend: _Backend,
    points: object,
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")

    with pytest.raises(SchemaValidationError, match="gps_data"):
        _predict(model, task="gps_to_embedding", gps_data=points)
    assert backend.location.received is None


@pytest.mark.parametrize(
    ("locations", "probabilities"),
    [
        (torch.tensor([[10.0, -20.0]]), torch.tensor([0.9, 0.1])),
        (torch.tensor([[110.0, -20.0], [0.0, 3.0]]), torch.tensor([0.9, 0.1])),
        (torch.zeros((2, 2)), torch.tensor([0.8, float("nan")])),
        (torch.zeros((2, 2)), torch.tensor([0.8, -0.5])),
    ],
)
def test_geoclip_rejects_invalid_native_point_predictions(
    tmp_path: Path,
    image_path: Path,
    backend: _Backend,
    locations: Tensor,
    probabilities: Tensor,
) -> None:
    backend.image.locations = locations
    backend.image.probabilities = probabilities
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")

    with pytest.raises(RuntimeError, match="GeoCLIP image"):
        _predict(model, image_path=image_path, top_k=2)


@pytest.mark.parametrize(
    "output", [torch.zeros((2, 2)), torch.tensor([[float("nan")]])]
)
def test_geoclip_rejects_invalid_native_embedding(
    tmp_path: Path,
    backend: _Backend,
    output: Tensor,
) -> None:
    backend.location.override = output
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")

    with pytest.raises(RuntimeError, match="GeoCLIP GPS"):
        _predict(model, task="gps_to_embedding", gps_data=[10, 4])


def test_geoclip_failed_reload_keeps_a_ready_state_then_cleanup_removes_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: _Backend,
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")
    initial_result = _predict(model, task="gps_to_embedding", gps_data=[10, 4])

    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    backend.image = _ImageLocator()
    backend.location_failure = True

    with pytest.raises(ModelLoadError):
        model.load(str(tmp_path), device="cuda")
    assert (
        _predict(model, task="gps_to_embedding", gps_data=[10, 4])
        == initial_result
    )

    model.cleanup()
    model.cleanup()
    with pytest.raises(ModelLoadError):
        _predict(model, task="gps_to_embedding", gps_data=[10, 4])


@pytest.mark.parametrize(
    ("requested", "cuda", "mps", "expected"),
    [
        ("auto", True, True, "cuda"),
        ("auto", False, True, "mps"),
        ("auto", False, False, "cpu"),
        ("mps", True, False, "cpu"),
        ("cuda", False, True, "cpu"),
        ("CPU", True, True, "cpu"),
    ],
)
def test_geoclip_selects_supported_device_without_starting_hardware(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: _Backend,
    requested: str,
    cuda: bool,
    mps: bool,
    expected: str,
) -> None:
    monkeypatch.setattr(torch.cuda, "is_available", lambda: cuda)
    monkeypatch.setattr(torch.backends.mps, "is_available", lambda: mps)

    model = GeoCLIPModel()
    model.load(str(tmp_path), device=requested)

    assert backend.location.prepared_device == expected
    assert backend.image.prepared_device == expected


def test_geoclip_closes_cancelled_image_source(
    tmp_path: Path,
    image_path: Path,
    backend: _Backend,
) -> None:
    backend.image.cancel = True
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")

    with pytest.raises(asyncio.CancelledError):
        _predict(model, image_path=image_path, top_k=1)

    source = backend.image.opened_source
    assert source is not None and source.closed


def test_geoclip_does_not_flush_cuda_cache_for_cpu_and_reuses_ready_pair(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    backend: _Backend,
) -> None:
    model = GeoCLIPModel()
    model.load(str(tmp_path), device="cpu")
    backend.location_failure = True

    def unexpected_flush() -> None:
        pytest.fail("A CPU-only GeoCLIP instance must not flush CUDA state.")

    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "empty_cache", unexpected_flush)
    model.load(str(tmp_path), device="cpu")
    assert _predict(model, task="gps_to_embedding", gps_data=[10, 4])[
        "shape"
    ] == [1, 2]
    model.cleanup()


@pytest.mark.parametrize("gallery", [torch.zeros((2, 1)), torch.zeros((0, 2))])
def test_geoclip_rejects_invalid_gallery_before_publishing(
    tmp_path: Path,
    backend: _Backend,
    gallery: Tensor,
) -> None:
    backend.image.gps_gallery = gallery
    model = GeoCLIPModel()
    with pytest.raises(ModelLoadError, match="initialize"):
        model.load(str(tmp_path), device="cpu")
    with pytest.raises(ModelLoadError, match="uninitialized"):
        _predict(model, task="gps_to_embedding", gps_data=[10, 4])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
