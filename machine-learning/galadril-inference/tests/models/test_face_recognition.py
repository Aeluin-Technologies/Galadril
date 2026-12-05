"""Verify the InsightFace wrapper with local tensors and fake native modules."""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from threading import Barrier, Lock
from types import ModuleType
from zipfile import ZipFile

import numpy as np
import pytest
from galadril_inference.common.exceptions import (
    ModelLoadError,
    SchemaValidationError,
)
from galadril_inference.common.types import PredictionRequest
from galadril_inference.models.image import face_recognition
from galadril_inference.models.image.face_recognition import (
    FaceRecognitionModel,
)
from numpy.typing import NDArray


@dataclass(frozen=True)
class _NativeFace:
    bbox: object
    det_score: object
    kps: object = None
    embedding: object = None


class _App:
    """Track only prepared inference, with distinct backends for reload tests."""

    def __init__(
        self, faces: list[object], *, fail_prepare: bool = False
    ) -> None:
        self.faces = faces
        self.fail_prepare = fail_prepare
        self.models: dict[str, object] = {
            "detection": object(),
            "recognition": object(),
        }
        self.prepared: tuple[int, tuple[int, int]] | None = None
        self.images: list[NDArray[np.uint8] | NDArray[np.float32]] = []

    def prepare(self, *, ctx_id: int, det_size: tuple[int, int]) -> None:
        if self.fail_prepare:
            raise RuntimeError("native preparation failed")
        self.prepared = ctx_id, det_size

    def get(
        self, image: NDArray[np.uint8] | NDArray[np.float32], /
    ) -> list[object]:
        if self.prepared is None:
            raise RuntimeError("inference used an unprepared backend")
        self.images.append(image)
        return self.faces


def _install_runtime(
    monkeypatch: pytest.MonkeyPatch,
    applications: list[_App],
    constructed: list[tuple[str, tuple[str, ...]]],
) -> None:
    instances = iter(applications)

    def create_face_analysis(
        *,
        name: str,
        root: str,
        allowed_modules: list[str],
        providers: list[str],
    ) -> _App:
        assert name == "buffalo_l"
        assert allowed_modules == ["detection", "recognition"]
        constructed.append((root, tuple(providers)))
        return next(instances)

    def get_available_providers() -> list[str]:
        return ["CUDAExecutionProvider", "CPUExecutionProvider"]

    package = ModuleType("insightface")
    native = ModuleType("insightface.app")
    onnxruntime = ModuleType("onnxruntime")
    monkeypatch.setattr(
        native, "FaceAnalysis", create_face_analysis, raising=False
    )
    monkeypatch.setattr(
        onnxruntime,
        "get_available_providers",
        get_available_providers,
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "insightface", package)
    monkeypatch.setitem(sys.modules, "insightface.app", native)
    monkeypatch.setitem(sys.modules, "onnxruntime", onnxruntime)


def _request(
    action: object = "detect", image: object = None
) -> PredictionRequest:
    return PredictionRequest(
        "face_recognition",
        {
            "action": action,
            "image": np.zeros((2, 3, 3), dtype=np.uint8)
            if image is None
            else image,
        },
    )


def _face() -> _NativeFace:
    return _NativeFace(
        np.array([0.0, 0.0, 2.0, 1.0], dtype=np.float32),
        np.float32(0.75),
        np.array([[0.5, 0.5], [1.5, 0.5]], dtype=np.float32),
        np.array([0.25, 0.5, 0.75], dtype=np.float32),
    )


def test_cpu_load_and_both_prediction_shapes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    native = _App([_face()])
    constructed: list[tuple[str, tuple[str, ...]]] = []
    _install_runtime(monkeypatch, [native], constructed)
    root = tmp_path / ".insightface"
    (root / "models" / "buffalo_l").mkdir(parents=True)

    model = FaceRecognitionModel()
    model.load(str(tmp_path), device="cpu")
    assert constructed == [(str(root), ("CPUExecutionProvider",))]
    assert native.prepared == (-1, (640, 640))

    detect = model.predict(_request())
    embed = model.predict(_request("embed"))
    assert detect.confidence == embed.confidence == 0.75
    assert detect.prediction == {
        "faces_count": 1,
        "faces": [
            {
                "bbox": [0.0, 0.0, 2.0, 1.0],
                "keypoints": [[0.5, 0.5], [1.5, 0.5]],
                "confidence": 0.75,
            }
        ],
    }
    assert embed.prediction == {
        "faces_count": 1,
        "faces": [
            {
                "bbox": [0.0, 0.0, 2.0, 1.0],
                "confidence": 0.75,
                "embedding": [0.25, 0.5, 0.75],
                "embedding_dim": 3,
            }
        ],
    }


def test_failed_reload_does_not_replace_active_backend(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    active = _App([_face()])
    broken = _App([], fail_prepare=True)
    _install_runtime(monkeypatch, [active, broken], [])
    model = FaceRecognitionModel()
    model.load(str(tmp_path))

    with pytest.raises(ModelLoadError):
        model.load(str(tmp_path))

    assert model.predict(_request()).prediction["faces_count"] == 1
    assert len(active.images) == 1
    assert not broken.images


def test_missing_native_dependency_leaves_model_unloaded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def missing_module(name: str) -> ModuleType:
        raise ModuleNotFoundError(name)

    monkeypatch.setattr(face_recognition, "import_module", missing_module)
    model = FaceRecognitionModel()
    with pytest.raises(ModelLoadError, match="required"):
        model.load(str(tmp_path))
    with pytest.raises(ModelLoadError, match="Model is not loaded"):
        model.predict(_request())


@pytest.mark.parametrize("has_factory", [False, True])
def test_malformed_native_backend_is_rejected_before_publication(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, has_factory: bool
) -> None:
    insightface = ModuleType("insightface.app")
    runtime = ModuleType("onnxruntime")

    def create_invalid_analysis(**options: object) -> object:
        return object()

    def providers() -> tuple[str, ...]:
        return ("CPUExecutionProvider",)

    if has_factory:
        monkeypatch.setattr(
            insightface, "FaceAnalysis", create_invalid_analysis, raising=False
        )
    monkeypatch.setattr(
        runtime, "get_available_providers", providers, raising=False
    )
    modules = {insightface.__name__: insightface, runtime.__name__: runtime}

    def import_native(name: str) -> ModuleType:
        return modules[name]

    monkeypatch.setattr(face_recognition, "import_module", import_native)
    model = FaceRecognitionModel()
    with pytest.raises(ModelLoadError, match="could not prepare"):
        model.load(str(tmp_path))
    with pytest.raises(ModelLoadError, match="Model is not loaded"):
        model.predict(_request())


def test_cleanup_during_prediction_keeps_the_selected_backend(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    model = FaceRecognitionModel()

    class _AppDuringCleanup(_App):
        def get(
            self, image: NDArray[np.uint8] | NDArray[np.float32], /
        ) -> list[object]:
            model.cleanup()
            return super().get(image)

    native = _AppDuringCleanup([_face()])
    _install_runtime(monkeypatch, [native], [])
    model.load(str(tmp_path))

    assert model.predict(_request()).prediction["faces_count"] == 1
    with pytest.raises(ModelLoadError, match="Model is not loaded"):
        model.predict(_request())


@pytest.mark.parametrize("action", ["detect", "embed"])
def test_empty_native_result_preserves_consumer_schema(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, action: str
) -> None:
    native = _App([])
    constructed: list[tuple[str, tuple[str, ...]]] = []
    _install_runtime(monkeypatch, [native], constructed)
    (tmp_path / "models" / "buffalo_l").mkdir(parents=True)

    model = FaceRecognitionModel()
    model.load(str(tmp_path), device="cuda")
    assert constructed == [
        (str(tmp_path), ("CUDAExecutionProvider", "CPUExecutionProvider"))
    ]
    assert native.prepared == (0, (640, 640))
    assert model.meta().tags["model_pack"] == "buffalo_l"
    assert model.input_schema()["required"] == ["action", "image"]
    assert "faces" in str(model.output_schema())

    result = model.predict(_request(action))
    assert result.confidence == 0.0
    assert result.prediction == {"faces_count": 0, "faces": []}


def test_float32_and_missing_native_embeddings_preserve_contract(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    face = {
        "bbox": np.array([0.0, 0.0, 2.0, 1.0], dtype=np.float32),
        "det_score": 0.5,
    }
    native = _App([face])
    _install_runtime(monkeypatch, [native], [])
    model = FaceRecognitionModel()
    model.load(str(tmp_path))
    image = np.zeros((2, 3, 3), dtype=np.float32)

    result = model.predict(_request("embed", image))
    assert native.images[0] is image
    assert result.prediction == {
        "faces_count": 1,
        "faces": [
            {
                "bbox": [0.0, 0.0, 2.0, 1.0],
                "confidence": 0.5,
                "embedding": None,
                "embedding_dim": 0,
            }
        ],
    }


@pytest.mark.parametrize(
    "image",
    [
        np.zeros((2, 3, 3), dtype=np.complex64),
        np.zeros((0, 3, 3), dtype=np.uint8),
        np.full((2, 3, 3), np.inf, dtype=np.float32),
    ],
)
def test_invalid_image_is_rejected_before_native_inference(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, image: object
) -> None:
    native = _App([_face()])
    _install_runtime(monkeypatch, [native], [])
    model = FaceRecognitionModel()
    model.load(str(tmp_path))

    with pytest.raises(SchemaValidationError):
        model.predict(_request(image=image))

    assert not native.images


def test_invalid_native_geometry_cannot_be_returned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    native = _App(
        [_NativeFace(np.array([0.0, 0.0, np.nan, 2.0], dtype=np.float32), 0.5)]
    )
    _install_runtime(monkeypatch, [native], [])
    model = FaceRecognitionModel()
    model.load(str(tmp_path))

    with pytest.raises(SchemaValidationError, match="bbox"):
        model.predict(_request())


@pytest.mark.parametrize(
    ("action", "field", "invalid"),
    [
        ("detect", "kps", np.ones((3, 3), dtype=np.float32)),
        ("detect", "det_score", np.float32(np.nan)),
        ("embed", "embedding", np.ones((2, 2), dtype=np.float32)),
    ],
)
def test_native_output_is_validated_before_projection(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    action: str,
    field: str,
    invalid: object,
) -> None:
    record: dict[str, object] = {
        "bbox": np.array([0.0, 0.0, 2.0, 1.0], dtype=np.float32),
        "det_score": 0.5,
    }
    record[field] = invalid
    _install_runtime(monkeypatch, [_App([record])], [])
    model = FaceRecognitionModel()
    model.load(str(tmp_path))

    with pytest.raises(SchemaValidationError, match=field):
        model.predict(_request(action))


def test_download_leaves_unrelated_archive_and_publishes_model_pack(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unrelated = tmp_path / "buffalo_l.zip"
    unrelated.write_bytes(b"existing file")

    def retrieve(url: str, filename: str | Path) -> None:
        assert url.startswith("https://")
        with ZipFile(filename, "w") as archive:
            archive.writestr("det_10g.onnx", "fake detector")
            archive.writestr("w600k_r50.onnx", "fake embedder")

    monkeypatch.setattr("urllib.request.urlretrieve", retrieve)
    FaceRecognitionModel().download(str(tmp_path))

    assert unrelated.read_bytes() == b"existing file"
    models = tmp_path / ".insightface" / "models"
    assert sorted(path.name for path in models.iterdir()) == ["buffalo_l"]
    assert (
        models / "buffalo_l" / "det_10g.onnx"
    ).read_text() == "fake detector"
    assert (
        models / "buffalo_l" / "w600k_r50.onnx"
    ).read_text() == "fake embedder"


def test_interrupted_extraction_preserves_published_weights(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pack = tmp_path / ".insightface" / "models" / "buffalo_l"
    pack.mkdir(parents=True)
    (pack / "det_10g.onnx").write_text("active detector")

    def retrieve(url: str, filename: str | Path) -> None:
        with ZipFile(filename, "w"):
            pass

    def failed_unpack(archive: ZipFile, path: str | Path) -> None:
        partial = Path(path)
        partial.mkdir(parents=True, exist_ok=True)
        (partial / "det_10g.onnx").write_text("uncommitted detector")
        raise OSError("fixture stopped during extraction")

    monkeypatch.setattr("urllib.request.urlretrieve", retrieve)
    monkeypatch.setattr(ZipFile, "extractall", failed_unpack)
    with pytest.raises(ModelLoadError):
        FaceRecognitionModel().download(str(tmp_path))

    assert (pack / "det_10g.onnx").read_text() == "active detector"
    assert sorted(path.name for path in pack.parent.iterdir()) == ["buffalo_l"]


def test_concurrent_downloads_use_independent_staging(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pack = tmp_path / ".insightface" / "models" / "buffalo_l"
    pack.mkdir(parents=True)
    (pack / "unrelated.txt").write_text("existing cache metadata")
    started = Barrier(2, timeout=5)
    archive_paths: set[Path] = set()
    paths_lock = Lock()

    def retrieve(url: str, filename: str | Path) -> None:
        with paths_lock:
            archive_paths.add(Path(filename))
        started.wait()
        with ZipFile(filename, "w") as archive:
            archive.writestr("det_10g.onnx", "fake detector")
            archive.writestr("w600k_r50.onnx", "fake embedder")

    monkeypatch.setattr("urllib.request.urlretrieve", retrieve)
    model = FaceRecognitionModel()
    with ThreadPoolExecutor(max_workers=2) as workers:
        downloads = [
            workers.submit(model.download, str(tmp_path)) for _ in range(2)
        ]
        for download in downloads:
            download.result(timeout=10)

    assert len(archive_paths) == 2
    assert all(not path.exists() for path in archive_paths)
    assert (pack / "det_10g.onnx").read_text() == "fake detector"
    assert (pack / "w600k_r50.onnx").read_text() == "fake embedder"
    assert (pack / "unrelated.txt").read_text() == "existing cache metadata"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
