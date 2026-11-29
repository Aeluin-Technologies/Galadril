"""Inference engine core entry point."""

from __future__ import annotations

import asyncio
import importlib
import os
import pkgutil
import shutil
import tempfile
import time
from collections.abc import Sequence
from typing import Any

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

logger = get_logger(__name__)


class InferenceEngine:
    """Manages model lifecycles and handles prediction orchestration."""

    def __init__(self, loader: ArtifactLoader) -> None:
        """Initializes the inference engine.

        Args:
            loader: The artifact loader backend instance.
        """
        self._loader = loader
        self._registry = ModelRegistry()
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

    async def load_model(self, name: str, **kwargs: Any) -> None:
        """Loads a model's artifacts into memory, bootstrapping from the backend if required.

        Args:
            name: Name of the model to load.
            **kwargs: Additional parameters passed to the model's load hook.

        Raises:
            ModelLoadError: If loading, downloading, or bootstrapping fails.
        """
        if name not in self._registry:
            await asyncio.to_thread(self._discover_models, name)

        model = self._registry.get(name)
        meta = model.meta()

        if self._registry.status(name) == ModelStatus.READY:
            logger.debug("model_already_loaded", model_name=name)
            return

        self._registry.set_status(name, ModelStatus.LOADING)

        try:
            if not await self._loader.exists(meta.name, meta.version):
                logger.warning(
                    "model_missing_on_remote_storage_starting_bootstrap",
                    model_name=meta.name,
                    version=meta.version,
                )

                tmpdir = await asyncio.to_thread(tempfile.mkdtemp)
                try:
                    logger.info(
                        "instantiating_model_for_upstream_download",
                        model_name=meta.name,
                        version=meta.version,
                    )
                    await asyncio.to_thread(model.download, tmpdir)

                    logger.info(
                        "uploading_bootstrapped_artifacts_to_remote",
                        model_name=meta.name,
                        version=meta.version,
                    )

                    if hasattr(self._loader, "upload"):
                        await self._loader.upload(
                            meta.name, meta.version, tmpdir
                        )
                    elif hasattr(self._loader, "bucket") and hasattr(
                        self._loader, "prefix"
                    ):
                        import aioboto3

                        session = aioboto3.Session()
                        endpoint_url = getattr(
                            self._loader, "endpoint_url", None
                        )
                        bucket = self._loader.bucket
                        remote_prefix = f"{self._loader.prefix}/{meta.name}/{meta.version}".strip(
                            "/"
                        )

                        def _collect_local_files() -> list[tuple[str, str]]:
                            collected = []
                            for root, _, files in os.walk(tmpdir):
                                for file in files:
                                    local_file_path = os.path.join(root, file)
                                    relative_path = os.path.relpath(
                                        local_file_path, tmpdir
                                    )
                                    collected.append(
                                        (local_file_path, relative_path)
                                    )
                            return collected

                        local_files = await asyncio.to_thread(
                            _collect_local_files
                        )
                        io_semaphore = asyncio.Semaphore(10)

                        client_context: Any = session.client(
                            "s3", endpoint_url=endpoint_url
                        )
                        async with client_context as s3_client:

                            async def _upload_task(
                                local_path: str, rel_path: str
                            ) -> None:
                                s3_key = f"{remote_prefix}/{rel_path}"
                                async with io_semaphore:
                                    await s3_client.upload_file(
                                        local_path, bucket, s3_key
                                    )

                            await asyncio.gather(
                                *(
                                    _upload_task(lp, rp)
                                    for lp, rp in local_files
                                )
                            )
                    else:
                        raise NotImplementedError(
                            f"The artifact loader '{type(self._loader).__name__}' does not implement 'upload' "
                            f"and no agnostical S3 fallback layout could be determined."
                        )
                finally:
                    await asyncio.to_thread(shutil.rmtree, tmpdir)

            artifact_path = await self._loader.resolve(meta.name, meta.version)
            await asyncio.to_thread(model.load, artifact_path, **kwargs)

        except Exception as exc:
            self._registry.set_status(name, ModelStatus.ERROR)
            raise ModelLoadError(name, str(exc)) from exc

        self._registry.set_status(name, ModelStatus.READY)
        logger.info("model_ready", model_name=meta.name, version=meta.version)

    async def load_all(self) -> None:
        """Discovers and loads all available models."""
        await asyncio.to_thread(self._discover_models)
        for meta in self._registry.list_models():
            try:
                await self.load_model(meta.name)
            except ModelLoadError:
                logger.exception("model_load_skipped", model_name=meta.name)

    def unload_model(self, name: str) -> None:
        """Unloads the specified model and triggers its cleanup method.

        Args:
            name: Name of the model to unload.
        """
        model = self._registry.get(name)
        model.cleanup()
        self._registry.set_status(name, ModelStatus.UNLOADED)
        logger.info("model_unloaded", model_name=name)

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Executes execution on the given request payload and measures execution latency.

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
