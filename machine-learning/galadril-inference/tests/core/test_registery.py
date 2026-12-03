"""Unit tests for the model registry."""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from typing import ClassVar

import pytest
import structlog
from galadril_inference.common.exceptions import ModelNotFoundError
from galadril_inference.common.types import (
    ModelMeta,
    ModelSchema,
    ModelStatus,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.core.registry import ModelRegistry
from galadril_inference.models.base import BaseModel


class DummyTestModel(BaseModel):
    """A mock model implementation for testing registry logic without ML overhead."""

    def meta(self) -> ModelMeta:
        return ModelMeta(
            name="dummy_test",
            version="1.0.0",
            description="Dummy",
            tags={},
        )

    def load(self, artifact_path: str) -> None:
        return None

    def predict(self, request: PredictionRequest) -> PredictionResult:
        return PredictionResult(
            model_name="dummy_test",
            model_version="1.0.0",
            prediction={"result": "ok"},
            confidence=1.0,
        )

    def input_schema(self) -> ModelSchema:
        return {}

    def output_schema(self) -> ModelSchema:
        return {}

    def cleanup(self) -> None:
        return None

    def download(self, target_path: str) -> None:
        return None


def test_registry_discovery() -> None:
    """Verifies that the registry can scan and register available model classes.

    Note: discovery only finds BaseModel subclasses that are already imported.
    Production code ensures this via InferenceEngine module auto-import.
    """
    registry = ModelRegistry()
    count = registry.discover()

    assert count > 0
    assert len(registry.list_models()) == len(registry)


def test_rediscovery_preserves_registered_model_and_status() -> None:
    class ModelWithResources(DummyTestModel):
        created: ClassVar[int] = 0

        def __init__(self) -> None:
            ModelWithResources.created += 1

        def meta(self) -> ModelMeta:
            return ModelMeta(name="reusable", version="1.0.0")

    registry = ModelRegistry()
    registry.discover()
    registered = registry.get("reusable")
    assert isinstance(registered, ModelWithResources)
    registry.set_status("reusable", ModelStatus.READY)

    registry.discover()

    assert registry.get("reusable") is registered
    assert registry.status("reusable") is ModelStatus.READY
    assert ModelWithResources.created == 1


def test_overlapping_discovery_builds_each_model_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    constructing = Event()
    duplicate = Event()
    release = Event()

    class BlockingModel(DummyTestModel):
        name: ClassVar[str] = "concurrent_discovery_fixture"
        observe: ClassVar[Callable[[BlockingModel], None] | None] = None

        def __init__(self) -> None:
            observe = BlockingModel.observe
            if observe is not None:
                observe(self)

        def meta(self) -> ModelMeta:
            return ModelMeta(name=self.name, version="1.0.0")

    created = 0

    def observe_construction(_model: BlockingModel) -> None:
        nonlocal created
        created += 1
        entered = constructing if created == 1 else duplicate
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(BlockingModel, "observe", observe_construction)
    registry = ModelRegistry()
    with ThreadPoolExecutor(max_workers=2) as discovery:
        first = discovery.submit(registry.discover)
        try:
            assert constructing.wait(5)
            second = discovery.submit(registry.discover)
            assert not duplicate.wait(0.25)
        finally:
            release.set()

        assert first.result(timeout=5) > 0
        assert second.result(timeout=5) == 0

    assert isinstance(registry.get(BlockingModel.name), BlockingModel)
    assert registry.status(BlockingModel.name) is ModelStatus.UNLOADED
    assert created == 1


def test_registry_discovery_supports_stdlib_logging() -> None:
    """Test discovery fields do not collide with standard LogRecord fields."""
    root_logger = logging.getLogger()
    previous_level = root_logger.level
    root_logger.setLevel(logging.INFO)
    structlog.configure(
        processors=[structlog.stdlib.render_to_log_kwargs],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    try:
        assert ModelRegistry().discover() > 0
    finally:
        root_logger.setLevel(previous_level)
        structlog.reset_defaults()


def test_registry_get_and_status() -> None:
    """Tests retrieval of model instances and status management within the registry."""
    registry = ModelRegistry()
    registry.discover()

    models = registry.list_models()
    assert models  # Non-empty, discover() returned > 0 earlier.

    first_name = models[0].name
    assert registry.status(first_name) == ModelStatus.UNLOADED

    registry.set_status(first_name, ModelStatus.READY)
    assert registry.status(first_name) == ModelStatus.READY


def test_registry_not_found() -> None:
    """Verifies that missing models raise ModelNotFoundError."""
    registry = ModelRegistry()

    with pytest.raises(ModelNotFoundError):
        registry.get("unknown_model")

    with pytest.raises(ModelNotFoundError):
        registry.status("unknown_model")


def test_registry_cleanup_resets_statuses() -> None:
    """Verifies that cleanup_all() resets model statuses across the registry."""
    registry = ModelRegistry()
    registry.discover()

    models = registry.list_models()
    assert models

    name = models[0].name
    registry.set_status(name, ModelStatus.READY)

    registry.cleanup_all()

    assert registry.status(name) == ModelStatus.UNLOADED


def test_infer_category_uncategorized_for_top_level_module() -> None:
    """Models defined directly under galadril_inference.models.* are uncategorized."""

    class TopLevel(DummyTestModel):
        __module__ = "galadril_inference.models.top_level"

        def meta(self) -> ModelMeta:
            return ModelMeta(name="top", version="0.0.1")

    registry = ModelRegistry()
    registry.discover()

    assert isinstance(registry.get("top"), TopLevel)
    assert registry.category("top") == "uncategorized"


def test_infer_category_from_subpackage_module() -> None:
    """Models defined under galadril_inference.models.<category>.* infer that category."""

    class Embedding(DummyTestModel):
        __module__ = "galadril_inference.models.embedding.bgem3"

        def meta(self) -> ModelMeta:
            return ModelMeta(name="emb", version="0.0.1")

    class AlternateEmbedding(Embedding):
        __module__ = Embedding.__module__

        def meta(self) -> ModelMeta:
            return ModelMeta(name="second_embedding", version="0.0.1")

    registry = ModelRegistry()
    registry.discover()

    assert isinstance(registry.get("emb"), Embedding)
    assert isinstance(registry.get("second_embedding"), AlternateEmbedding)
    assert registry.category("emb") == "embedding"
    index = registry.categories_index()
    assert index["embedding"] == ["emb", "second_embedding"]
    assert list(index) == sorted(index)


def test_modelmeta_deprecated_default_false() -> None:
    """ModelMeta.deprecated defaults to False for backward compatibility."""
    meta = ModelMeta(name="m", version="1.0.0")
    assert meta.deprecated is False


def test_modelmeta_deprecated_true_roundtrip() -> None:
    """ModelMeta.deprecated can be explicitly enabled."""
    meta = ModelMeta(name="m", version="1.0.0", deprecated=True)
    assert meta.deprecated is True


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
