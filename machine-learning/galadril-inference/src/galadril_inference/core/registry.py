"""Model registry with automatic discovery."""

from __future__ import annotations

from dataclasses import dataclass
from inspect import isabstract
from threading import Lock

from structlog.stdlib import get_logger

from galadril_inference.common.exceptions import ModelNotFoundError
from galadril_inference.common.types import ModelMeta, ModelStatus
from galadril_inference.models.base import BaseModel

logger = get_logger(__name__)


@dataclass(slots=True)
class _RegisteredModel:
    """Keep a model, its category, and its state under one registry identity."""

    instance: BaseModel
    category: str
    status: ModelStatus = ModelStatus.UNLOADED


class ModelRegistry:
    """Publish complete model entries for callers on the engine's event loop."""

    def __init__(self) -> None:
        self._models: dict[str, _RegisteredModel] = {}
        self._discovered_types: set[type[BaseModel]] = set()
        self._discovery_lock = Lock()

    def discover(self) -> int:
        """Register newly imported concrete models without recreating instances."""
        with self._discovery_lock:
            current = self._models
            staged = current.copy()
            try:
                self._discover_into(staged)
            finally:
                # Readers retain a stable mapping while discovery runs off-loop.
                if len(staged) > len(current):
                    self._models = staged

            return len(staged) - len(current)

    def _discover_into(self, staged: dict[str, _RegisteredModel]) -> None:
        """Register concrete models in the discovery owner's unpublished map."""
        for model_cls in self._all_concrete_subclasses(BaseModel):
            if model_cls in self._discovered_types:
                continue

            instance = model_cls()
            meta = instance.meta()
            self._discovered_types.add(model_cls)

            if meta.name in staged:
                logger.debug(
                    "model_already_registered",
                    model_name=meta.name,
                    class_name=model_cls.__name__,
                )
                continue

            category = self._infer_category(model_cls)
            staged[meta.name] = _RegisteredModel(instance, category)
            logger.info(
                "model_discovered",
                model_name=meta.name,
                version=meta.version,
                class_name=model_cls.__name__,
                category=category,
            )

    def get(self, name: str) -> BaseModel:
        """Return a model instance by name.

        Raises:
            ModelNotFoundError: if no model with that name is registered.
        """
        return self._entry(name).instance

    def list_models(self) -> list[ModelMeta]:
        """Return metadata for every registered model."""
        return [model.instance.meta() for model in self._models.values()]

    def category(self, name: str) -> str:
        """Return the inferred category for a model name.

        Models defined directly in :mod:`galadril_inference.models` (no
        subpackage) are categorized as "uncategorized".
        """
        return self._entry(name).category

    def categories_index(self) -> dict[str, list[str]]:
        """Return a stable index of category -> sorted model names."""
        index: dict[str, list[str]] = {}
        for name, model in self._models.items():
            index.setdefault(model.category, []).append(name)

        for names in index.values():
            names.sort()

        return dict(sorted(index.items(), key=lambda kv: kv[0]))

    def __contains__(self, name: str) -> bool:
        return name in self._models

    def __len__(self) -> int:
        return len(self._models)

    def status(self, name: str) -> ModelStatus:
        """Return the current lifecycle status of a model."""
        return self._entry(name).status

    def set_status(self, name: str, status: ModelStatus) -> None:
        """Update the lifecycle status of a model."""
        model = self._entry(name)
        previous = model.status
        model.status = status

        logger.debug(
            "model_status_changed",
            model_name=name,
            old_status=previous.value,
            new_status=status.value,
        )

    def cleanup_all(self) -> None:
        """Release resources registered when cleanup starts."""
        for name, model in self._models.items():
            try:
                model.instance.cleanup()
                model.status = ModelStatus.UNLOADED
                logger.info("model_cleaned_up", model_name=name)
            except Exception as error:
                logger.error(
                    "model_cleanup_failed",
                    model_name=name,
                    error_type=type(error).__name__,
                )

    def _entry(self, name: str) -> _RegisteredModel:
        """Resolve the entry shared by lookup, category, and lifecycle APIs."""
        try:
            return self._models[name]
        except KeyError:
            raise ModelNotFoundError(
                f"Model '{name}' not found. Available: {sorted(self._models)}"
            ) from None

    @staticmethod
    def _infer_category(model_cls: type[BaseModel]) -> str:
        """Infer the category from the model class module path.

        Supports both standard internal models and client-inserted models.
        """
        module = model_cls.__module__
        prefix = "galadril_inference.models."

        if not module.startswith(prefix):
            if ".models." in module:
                remainder = module.split(".models.", 1)[1]
                if remainder and "." in remainder:
                    return remainder.split(".", 1)[0]
            elif "." in module:
                return module.split(".", 1)[0]
            return "uncategorized"

        remainder = module[len(prefix) :]
        if not remainder or "." not in remainder:
            return "uncategorized"

        return remainder.split(".", 1)[0] or "uncategorized"

    @staticmethod
    def _all_concrete_subclasses(
        base: type[BaseModel],
    ) -> list[type[BaseModel]]:
        """Walk the subclass tree and return only concrete (non-abstract) classes.

        Returns a sorted list (by class name) for deterministic discovery order.
        """
        result: list[type[BaseModel]] = []
        visited: set[type[BaseModel]] = set()
        work = list(base.__subclasses__())

        while work:
            child = work.pop()
            if child in visited:
                continue

            visited.add(child)
            work.extend(child.__subclasses__())
            if not isabstract(child):
                result.append(child)

        return sorted(result, key=lambda c: c.__name__)
