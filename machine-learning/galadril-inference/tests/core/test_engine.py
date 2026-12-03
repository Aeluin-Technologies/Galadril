"""Exercise the public inference lifecycle with typed, offline adapters."""

import asyncio
import importlib
import pkgutil
import shutil
import traceback
from collections.abc import Awaitable, Callable, Iterable, Iterator
from importlib.machinery import FileFinder
from pathlib import Path
from threading import Event
from types import ModuleType
from typing import ClassVar

import pytest
from galadril_inference.common.exceptions import (
    ModelLoadError,
    ModelNotFoundError,
    ModelNotReadyError,
)
from galadril_inference.common.types import (
    ModelMeta,
    ModelSchema,
    ModelStatus,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.core.engine import InferenceEngine
from galadril_inference.loading.loader import ArtifactLoader
from galadril_inference.models.base import BaseModel, validate_model_schema
from pydantic import ValidationError

_MODEL = "engine_test"
_VERSION = "1.0.0"


class TestArtifacts(ArtifactLoader):
    __test__ = False

    def __init__(self, path: Path) -> None:
        self.path = path
        self.present = True
        self.uploaded: str | None = None

    async def exists(self, model_name: str, version: str) -> bool:
        assert (model_name, version) == (_MODEL, _VERSION)
        return self.present

    async def resolve(self, model_name: str, version: str) -> str:
        assert (model_name, version) == (_MODEL, _VERSION)
        assert self.present
        return str(self.path)

    async def upload(
        self, model_name: str, version: str, local_path: str
    ) -> None:
        assert (model_name, version) == (_MODEL, _VERSION)
        self.uploaded = local_path
        self.path.write_text((Path(local_path) / "weights").read_text())
        self.present = True


class PausedArtifacts(TestArtifacts):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.started = asyncio.Event()
        self.resume = asyncio.Event()
        self.attempts = 0

    async def resolve(self, model_name: str, version: str) -> str:
        self.attempts += 1
        self.started.set()
        await self.resume.wait()
        return await super().resolve(model_name, version)


class CancellableArtifacts(TestArtifacts):
    """Capture the engine-owned task for shutdown tests through the loader port."""

    cancel_load: Callable[[], bool] | None = None

    async def exists(self, model_name: str, version: str) -> bool:
        owner = asyncio.current_task()
        assert owner is not None
        self.cancel_load = owner.cancel
        return self.present

    async def resolve(self, model_name: str, version: str) -> str:
        return str(self.path)


class OfflineModel(BaseModel):
    def __init__(self) -> None:
        self._weights: str | None = None

    def meta(self) -> ModelMeta:
        return ModelMeta(name=_MODEL, version=_VERSION)

    def load(self, artifact_path: str) -> None:
        self._weights = Path(artifact_path).read_text()

    def download(self, target_path: str) -> None:
        (Path(target_path) / "weights").write_text("bootstrapped")

    def predict(self, request: PredictionRequest) -> PredictionResult:
        assert self._weights is not None
        return PredictionResult(
            model_name=_MODEL,
            model_version=_VERSION,
            prediction={"weights": self._weights},
            confidence=1.0,
        )

    def input_schema(self) -> ModelSchema:
        return {}

    def output_schema(self) -> ModelSchema:
        return {}

    def cleanup(self) -> None:
        self._weights = None


def test_model_schema_requires_json_values() -> None:
    schema = {"type": "object", "properties": {"name": {"type": "string"}}}
    assert validate_model_schema(schema) == schema

    with pytest.raises(ValidationError):
        validate_model_schema({"default": object()})


@pytest.fixture
def artifacts(tmp_path: Path) -> TestArtifacts:
    path = tmp_path / "weights"
    path.write_text("existing")
    return TestArtifacts(path)


@pytest.mark.asyncio
async def test_discovery_never_scans_unrelated_installed_packages(
    artifacts: TestArtifacts, monkeypatch: pytest.MonkeyPatch
) -> None:
    def iter_modules(
        path: Iterable[str] | None = None, prefix: str = ""
    ) -> Iterator[pkgutil.ModuleInfo]:
        assert path is not None, (
            "Discovery must be scoped to the model package."
        )
        return iter(())

    monkeypatch.setattr(pkgutil, "iter_modules", iter_modules)
    engine = InferenceEngine(loader=artifacts)

    with pytest.raises(ModelNotFoundError):
        await engine.load_model("unregistered")


def test_builtin_discovery_recovers_from_unavailable_optional_model(
    artifacts: TestArtifacts, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_name = "optional_backend_success"
    package = "galadril_inference.models"
    imported: list[str] = []

    def walk_packages(
        path: Iterable[str] | None = None, prefix: str = ""
    ) -> Iterator[pkgutil.ModuleInfo]:
        assert path is not None
        assert prefix == package + "."
        finder = FileFinder(str(artifacts.path.parent))
        return iter(
            (
                pkgutil.ModuleInfo(finder, package + ".tests", False),
                pkgutil.ModuleInfo(finder, package + ".unavailable", False),
                pkgutil.ModuleInfo(finder, package + ".available", False),
            )
        )

    def import_module(name: str, package: str | None = None) -> ModuleType:
        imported.append(name)
        if name.endswith(".unavailable"):
            raise ImportError("Optional native backend unavailable.")

        class AvailableModel(OfflineModel):
            def meta(self) -> ModelMeta:
                return ModelMeta(name=model_name, version=_VERSION)

        module = ModuleType(name)
        vars(module)["AvailableModel"] = AvailableModel
        return module

    monkeypatch.setattr(pkgutil, "walk_packages", walk_packages)
    monkeypatch.setattr(importlib, "import_module", import_module)
    engine = InferenceEngine(loader=artifacts)

    with pytest.raises(ModelNotReadyError, match=model_name):
        engine.predict(PredictionRequest(model_name=model_name, features={}))

    assert engine.model_status(model_name) is ModelStatus.UNLOADED
    assert imported == [package + ".unavailable", package + ".available"]


@pytest.mark.asyncio
async def test_engine_loads_a_model_then_releases_it(
    artifacts: TestArtifacts,
) -> None:
    engine = InferenceEngine(loader=artifacts)
    request = PredictionRequest(model_name=_MODEL, features={})
    with pytest.raises(ModelNotReadyError, match="not ready"):
        engine.predict(request)

    await engine.load_model(_MODEL)

    assert engine.ready_models() == [_MODEL]
    assert engine.predict(request).prediction == {"weights": "existing"}

    engine.unload_model(_MODEL)

    assert engine.model_status(_MODEL) is ModelStatus.UNLOADED
    assert engine.ready_models() == []


@pytest.mark.asyncio
async def test_engine_publishes_missing_artifacts_before_loading(
    artifacts: TestArtifacts,
) -> None:
    artifacts.present = False
    engine = InferenceEngine(loader=artifacts)

    await engine.load_model(_MODEL)

    uploaded = artifacts.uploaded
    assert uploaded is not None
    assert not Path(uploaded).exists()
    assert artifacts.path.read_text() == "bootstrapped"
    assert engine.model_status(_MODEL) is ModelStatus.READY


@pytest.mark.asyncio
async def test_engine_failed_load_can_be_retried(
    artifacts: TestArtifacts,
) -> None:
    artifacts.path.unlink()
    engine = InferenceEngine(loader=artifacts)

    with pytest.raises(ModelLoadError):
        await engine.load_model(_MODEL)

    assert engine.model_status(_MODEL) is ModelStatus.ERROR
    artifacts.path.write_text("restored")

    await engine.load_model(_MODEL)

    assert engine.ready_models() == [_MODEL]


@pytest.mark.asyncio
async def test_upload_failure_cleans_staging_and_redacts_provider_details(
    artifacts: TestArtifacts,
) -> None:
    class UnavailableArtifacts(TestArtifacts):
        async def upload(
            self, model_name: str, version: str, local_path: str
        ) -> None:
            self.uploaded = local_path
            raise RuntimeError("private provider diagnostic")

    backend = UnavailableArtifacts(artifacts.path)
    backend.present = False
    engine = InferenceEngine(loader=backend)

    with pytest.raises(ModelLoadError) as failure:
        await engine.load_model(_MODEL)

    uploaded = backend.uploaded
    assert uploaded is not None
    assert not Path(uploaded).exists()
    assert engine.model_status(_MODEL) is ModelStatus.ERROR
    assert "private provider diagnostic" not in "".join(
        traceback.format_exception(failure.value)
    )


@pytest.mark.asyncio
async def test_load_reports_upload_failure_when_staging_cleanup_also_fails(
    artifacts: TestArtifacts, monkeypatch: pytest.MonkeyPatch
) -> None:
    class UnavailableArtifacts(TestArtifacts):
        async def upload(
            self, model_name: str, version: str, local_path: str
        ) -> None:
            self.uploaded = local_path
            raise ConnectionError("fixture unavailable")

    warnings: dict[str, object] = {}

    def warning(event: str, *, error_type: object, **_fields: object) -> None:
        warnings[event] = error_type

    def fail_cleanup(_path: str) -> None:
        raise PermissionError("fixture cleanup denied")

    backend = UnavailableArtifacts(artifacts.path)
    backend.present = False
    engine = InferenceEngine(loader=backend)

    with monkeypatch.context() as overrides:
        overrides.setattr(shutil, "rmtree", fail_cleanup)
        overrides.setattr(
            "galadril_inference.core.engine.logger.warning", warning
        )
        with pytest.raises(ModelLoadError):
            await engine.load_model(_MODEL)

    uploaded = backend.uploaded
    assert uploaded is not None
    shutil.rmtree(uploaded)

    assert warnings == {
        "model_artifact_cleanup_failed": "PermissionError",
        "model_load_failed": "ConnectionError",
    }
    assert engine.model_status(_MODEL) is ModelStatus.ERROR


@pytest.mark.asyncio
async def test_cancelled_load_drains_native_download_before_cleaning_staging(
    artifacts: TestArtifacts,
) -> None:
    loop = asyncio.get_running_loop()
    started: asyncio.Future[Path] = loop.create_future()
    finish = Event()

    class SlowDownload(OfflineModel):
        name: ClassVar[str] = "native_staging_test"

        def meta(self) -> ModelMeta:
            return ModelMeta(name=self.name, version=_VERSION)

        def download(self, target_path: str) -> None:
            directory = Path(target_path)
            loop.call_soon_threadsafe(started.set_result, directory)
            assert finish.wait(5)
            (directory / "weights").write_text("staged")

    backend = CancellableArtifacts(artifacts.path)
    backend.present = False
    engine = InferenceEngine(loader=backend)
    model_name = SlowDownload.name

    async with asyncio.timeout(7), asyncio.TaskGroup() as loads:
        caller = loads.create_task(engine.load_model(model_name))
        try:
            directory = await started
            assert backend.cancel_load is not None
            assert backend.cancel_load()
            await asyncio.sleep(0)
            assert backend.cancel_load()

            completed, _ = await asyncio.wait({caller}, timeout=0.25)
            assert not completed
            assert directory.is_dir()
        finally:
            finish.set()

        with pytest.raises(asyncio.CancelledError):
            await caller

    assert not directory.exists()
    assert backend.uploaded is None
    assert engine.model_status(model_name) is ModelStatus.ERROR


@pytest.mark.asyncio
async def test_cancelled_initialization_keeps_model_busy_until_native_exit(
    artifacts: TestArtifacts,
) -> None:
    loop = asyncio.get_running_loop()
    started = asyncio.Event()
    finish = Event()
    released = Event()

    class SlowInitialization(OfflineModel):
        name: ClassVar[str] = "native_initialization_test"

        def meta(self) -> ModelMeta:
            return ModelMeta(name=self.name, version=_VERSION)

        def load(self, artifact_path: str) -> None:
            loop.call_soon_threadsafe(started.set)
            assert finish.wait(5)
            super().load(artifact_path)

        def cleanup(self) -> None:
            super().cleanup()
            released.set()

    backend = CancellableArtifacts(artifacts.path)
    engine = InferenceEngine(loader=backend)
    model_name = SlowInitialization.name

    async with asyncio.timeout(7), asyncio.TaskGroup() as loads:
        caller = loads.create_task(engine.load_model(model_name))
        try:
            await started.wait()
            assert backend.cancel_load is not None
            assert backend.cancel_load()

            completed, _ = await asyncio.wait({caller}, timeout=0.25)
            assert not completed
            assert not released.is_set()
            assert engine.model_status(model_name) is ModelStatus.LOADING
            with pytest.raises(ModelNotReadyError, match="initialization"):
                engine.unload_model(model_name)
        finally:
            finish.set()

        with pytest.raises(asyncio.CancelledError):
            await caller

    assert engine.model_status(model_name) is ModelStatus.ERROR
    assert released.is_set()
    await engine.load_model(model_name)
    assert engine.model_status(model_name) is ModelStatus.READY


@pytest.mark.asyncio
async def test_native_initialization_cancellation_cleans_weights_for_retry(
    artifacts: TestArtifacts, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cancellation from native initialization reaches cleanup and eviction."""
    engine = InferenceEngine(loader=artifacts)
    released = Event()
    cleanup = OfflineModel.cleanup
    shield = asyncio.shield
    shielded: list[object] = []

    def initialize(model: BaseModel, artifact_path: str) -> None:
        model.load(artifact_path)
        raise asyncio.CancelledError("initializer stopped")

    def release_weights(model: OfflineModel) -> None:
        cleanup(model)
        released.set()

    def guard_shield[T](work: Awaitable[T]) -> asyncio.Future[T]:
        if any(previous is work for previous in shielded):
            pytest.fail("The engine tried to await completed native work again")
        shielded.append(work)
        return shield(work)

    with monkeypatch.context() as overrides:
        overrides.setattr(asyncio, "shield", guard_shield)
        overrides.setattr(OfflineModel, "cleanup", release_weights)
        with pytest.raises(asyncio.CancelledError):
            await engine.load_model(_MODEL, initialize=initialize)

    assert released.is_set()
    assert engine.model_status(_MODEL) is ModelStatus.ERROR

    await engine.load_model(_MODEL)

    assert engine.model_status(_MODEL) is ModelStatus.READY


@pytest.mark.asyncio
async def test_ready_model_keeps_its_weights_on_repeated_load(
    artifacts: TestArtifacts,
) -> None:
    engine = InferenceEngine(loader=artifacts)
    await engine.load_model(_MODEL)
    artifacts.path.write_text("replacement")

    await engine.load_model(_MODEL)

    request = PredictionRequest(model_name=_MODEL, features={})
    prediction = engine.predict(request)
    assert prediction.prediction == {"weights": "existing"}
    assert prediction.request_id == request.request_id
    assert prediction.latency_ms is not None


@pytest.mark.asyncio
async def test_engine_executes_the_typed_model_initializer_once(
    artifacts: TestArtifacts,
) -> None:
    engine = InferenceEngine(loader=artifacts)
    initialized: list[Path] = []

    def initialize(model: BaseModel, artifact_path: str) -> None:
        assert model.meta().name == _MODEL
        initialized.append(Path(artifact_path))
        model.load(artifact_path)

    await engine.load_model(_MODEL, initialize=initialize)
    await engine.load_model(_MODEL, initialize=initialize)

    assert initialized == [artifacts.path]
    assert engine.ready_models() == [_MODEL]


@pytest.mark.asyncio
async def test_concurrent_callers_share_artifact_preparation(
    artifacts: TestArtifacts,
) -> None:
    backend = PausedArtifacts(artifacts.path)
    engine = InferenceEngine(loader=backend)

    async with asyncio.timeout(5), asyncio.TaskGroup() as loads:
        first = loads.create_task(engine.load_model(_MODEL))
        await backend.started.wait()
        second = loads.create_task(engine.load_model(_MODEL))
        await asyncio.sleep(0)

        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first

        backend.resume.set()
        await second

    assert backend.attempts == 1
    assert engine.model_status(_MODEL) is ModelStatus.READY


@pytest.mark.asyncio
async def test_unload_cannot_interrupt_model_initialization(
    artifacts: TestArtifacts,
) -> None:
    backend = PausedArtifacts(artifacts.path)
    engine = InferenceEngine(loader=backend)
    async with asyncio.timeout(5), asyncio.TaskGroup() as loads:
        load = loads.create_task(engine.load_model(_MODEL))
        await backend.started.wait()
        assert engine.model_status(_MODEL) is ModelStatus.LOADING

        with pytest.raises(ModelNotReadyError, match="initialization"):
            engine.unload_model(_MODEL)

        backend.resume.set()
        await load

    assert engine.model_status(_MODEL) is ModelStatus.READY


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "--import-mode=importlib"]))
