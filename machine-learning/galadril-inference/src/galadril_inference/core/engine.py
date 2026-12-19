"""Inference engine core entry point."""

from __future__ import annotations

import asyncio
import importlib
import pkgutil
import shutil
import tempfile
import time
from collections.abc import Callable, Sequence
from contextvars import copy_context
from dataclasses import dataclass
from functools import partial

from structlog.stdlib import get_logger

import galadril_inference.models as _models_pkg
from galadril_inference.common.exceptions import (
    ModelLoadError,
    ModelNotReadyError,
)
from galadril_inference.common.types import (
    ModelMeta,
    ModelStatus,
    ModelSummary,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.core.registry import ModelRegistry
from galadril_inference.loading.loader import ArtifactLoader
from galadril_inference.models.base import BaseModel
from galadril_inference.partition.execution import PartitionModel

logger = get_logger(__name__)


@dataclass(slots=True)
class _StagingDirectory:
    """Keep the temporary path available to the owner if download fails."""

    path: str | None = None

    def download(self, model: BaseModel) -> str:
        path = tempfile.mkdtemp()
        self.path = path
        model.download(path)
        return path


async def _run_owned_native[T](
    operation: Callable[[], T], model_name: str
) -> T:
    """Drain native work before the caller releases its staging or model."""
    loop = asyncio.get_running_loop()
    work = loop.run_in_executor(None, copy_context().run, operation)
    try:
        return await asyncio.shield(work)
    except asyncio.CancelledError:
        while not work.done():
            try:
                # Waiting for completion does not propagate the native outcome.
                await asyncio.wait((work,))
            except asyncio.CancelledError:
                continue

        if not work.cancelled() and isinstance(
            error := work.exception(), Exception
        ):
            logger.warning(
                "model_native_work_failed_after_cancellation",
                model_name=model_name,
                error_type=type(error).__name__,
            )

        raise


async def _initialize_native_weights(
    model: BaseModel, initialize: Callable[[], None], name: str
) -> None:
    """Release native weights if initialization can no longer be published."""
    try:
        await _run_owned_native(initialize, name)
    except asyncio.CancelledError:
        try:
            await _run_owned_native(model.cleanup, name)
        except Exception as error:
            logger.warning(
                "cancelled_model_cleanup_failed",
                model_name=name,
                error_type=type(error).__name__,
            )
        raise


class InferenceEngine:
    """Own model initialization and dispatch predictions to ready models."""

    def __init__(self, loader: ArtifactLoader) -> None:
        """Initializes the inference engine.

        Args:
            loader: The artifact loader backend instance.
        """
        self._loader = loader
        self._registry = ModelRegistry()
        self._loads: dict[str, asyncio.Task[None]] = {}
        logger.info("engine_initialized")

    def _discover_models(self, target: str | None = None) -> None:
        """Load built-in model modules and register explicitly imported extensions."""
        self._registry.discover()
        if target is not None and target in self._registry:
            return

        for module in pkgutil.walk_packages(
            _models_pkg.__path__, prefix=_models_pkg.__name__ + "."
        ):
            if any(
                part in {"tests", "utils", "benchmarks"}
                or part.startswith("test_")
                for part in module.name.split(".")
            ):
                continue

            try:
                importlib.import_module(module.name)
            except Exception as exc:
                logger.warning(
                    "model_module_import_failed",
                    module_name=module.name,
                    error_type=type(exc).__name__,
                )
                continue

            self._registry.discover()
            if target is not None and target in self._registry:
                return

    async def load_model(
        self,
        name: str,
        *,
        initialize: Callable[[BaseModel, str], None] | None = None,
    ) -> None:
        """Load a model once per engine and let callers wait independently.

        The engine retains an in-progress load if a caller cancels its wait.
        Concurrent callers share the initializer of the initiating call.

        Args:
            name: Name of the model to load.
            initialize: Optional model adapter for non-default initialization.
                It receives the selected model and resolved artifact path.

        Raises:
            ModelLoadError: If loading, downloading, or bootstrapping fails.
        """
        if name not in self._registry:
            await asyncio.to_thread(self._discover_models, name)

        model = self._registry.get(name)

        if self._registry.status(name) == ModelStatus.READY:
            logger.debug("model_already_loaded", model_name=name)
            return

        task = self._loads.get(name)
        if task is None or task.done():
            self._registry.set_status(name, ModelStatus.LOADING)
            load = (
                model.load if initialize is None else partial(initialize, model)
            )
            task = asyncio.create_task(self._initialize_model(model, load))
            self._loads[name] = task
            task.add_done_callback(partial(self._release_load, name))

        await asyncio.shield(task)

    def _release_load(self, name: str, task: asyncio.Future[None]) -> None:
        """Release the completed load even when every caller has gone away."""
        if self._loads.get(name) is task:
            del self._loads[name]
        if not task.cancelled():
            task.exception()

    async def _initialize_model(
        self, model: BaseModel, initialize: Callable[[str], None]
    ) -> None:
        """Prepare and initialize weights while the engine owns the load."""
        meta = model.meta()
        try:
            if not await self._loader.exists(meta.name, meta.version):
                await self._bootstrap_artifacts(model, meta)

            artifact_path = await self._loader.resolve(meta.name, meta.version)
            await _initialize_native_weights(
                model, partial(initialize, artifact_path), meta.name
            )

        except asyncio.CancelledError:
            self._registry.set_status(meta.name, ModelStatus.ERROR)
            raise
        except Exception as exc:
            self._registry.set_status(meta.name, ModelStatus.ERROR)
            logger.warning(
                "model_load_failed",
                model_name=meta.name,
                version=meta.version,
                error_type=type(exc).__name__,
            )
            raise ModelLoadError(
                meta.name,
                "Artifact preparation or model initialization failed.",
            ) from None

        self._registry.set_status(meta.name, ModelStatus.READY)
        logger.info("model_ready", model_name=meta.name, version=meta.version)

    async def _bootstrap_artifacts(
        self, model: BaseModel, meta: ModelMeta
    ) -> None:
        """Stage upstream weights without obscuring a failed publication."""
        logger.info(
            "model_artifact_bootstrap_started",
            model_name=meta.name,
            version=meta.version,
        )

        staging = _StagingDirectory()
        published = False
        try:
            staged_path = await _run_owned_native(
                partial(staging.download, model), meta.name
            )
            await self._loader.upload(meta.name, meta.version, staged_path)
            published = True
        finally:
            path = staging.path
            if path is not None:
                try:
                    await _run_owned_native(
                        partial(shutil.rmtree, path), meta.name
                    )
                except OSError as error:
                    if published:
                        raise
                    logger.warning(
                        "model_artifact_cleanup_failed",
                        model_name=meta.name,
                        version=meta.version,
                        error_type=type(error).__name__,
                    )

    async def load_all(self) -> None:
        """Discovers and loads all available models."""
        await asyncio.to_thread(self._discover_models)
        for meta in self._registry.list_models():
            try:
                await self.load_model(meta.name)
            except ModelLoadError:
                logger.exception("model_load_skipped", model_name=meta.name)

    def unload_model(self, name: str) -> None:
        """Clean up the specified model when initialization has settled.

        Args:
            name: Name of the model to unload.

        Raises:
            ModelNotReadyError: If model initialization is in progress.
        """
        model = self._registry.get(name)
        if self._registry.status(name) == ModelStatus.LOADING:
            raise ModelNotReadyError(
                f"Model '{name}' cannot be unloaded during initialization."
            )

        model.cleanup()
        self._registry.set_status(name, ModelStatus.UNLOADED)
        logger.info("model_unloaded", model_name=name)

    def scenario_model(self, name: str) -> PartitionModel:
        """Borrow only an already loaded, explicitly side-effect-free estimator."""
        if (
            name not in self._registry
            or self._registry.status(name) != ModelStatus.READY
        ):
            raise ValueError("Scenario model not ready")
        model = self._registry.get(name)
        if not isinstance(model, PartitionModel) or not model.scenario_safe:
            raise ValueError("Model did not opt into isolated scenarios")
        return model

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Run a ready model and attach caller correlation and elapsed time.

        Args:
            request: Prediction request containing model intent and input payload.

        Returns:
            A populated PredictionResult tracking execution telemetry.

        Raises:
            ModelNotReadyError: If the targeted model is not in a READY state.
        """
        name = request.model_name

        if name not in self._registry:
            self._discover_models(name)

        status = self._registry.status(name)

        if status != ModelStatus.READY:
            raise ModelNotReadyError(
                f"Model '{name}' is not ready (status: {status}). "
                f"Call engine.load_model('{name}') first."
            )

        model = self._registry.get(name)

        if "partition_job" in request.features and not isinstance(
            model, PartitionModel
        ):
            raise ValueError("Model does not support partition execution")

        start = time.perf_counter()
        result = model.predict(request)
        elapsed_ms = (time.perf_counter() - start) * 1000

        return PredictionResult(
            model_name=result.model_name,
            model_version=result.model_version,
            prediction=result.prediction,
            confidence=result.confidence,
            request_id=request.request_id,
            latency_ms=round(elapsed_ms, 3),
        )

    def list_models(self) -> list[ModelMeta]:
        """Returns metadata for all discovered models."""
        return self._registry.list_models()

    def list_model_summaries(self) -> list[ModelSummary]:
        """Returns lightweight descriptions of all discovered models."""
        summaries: list[ModelSummary] = []
        for meta in self._registry.list_models():
            summaries.append(
                ModelSummary(
                    name=meta.name,
                    version=meta.version,
                    description=meta.description,
                    deprecated=meta.deprecated,
                )
            )
        return summaries

    def categories_index(self) -> dict[str, list[str]]:
        """Returns a mapping of model categories to model names."""
        return self._registry.categories_index()

    def model_status(self, name: str) -> ModelStatus:
        """Returns the current lifecycle status of a model.

        Args:
            name: Name of the model.
        """
        return self._registry.status(name)

    def ready_models(self) -> Sequence[str]:
        """Returns a sequence of names for models currently in a READY state."""
        return [
            meta.name
            for meta in self._registry.list_models()
            if self._registry.status(meta.name) == ModelStatus.READY
        ]
