"""Weightless measurement encoder for isolated scientific Vision workers."""

import json
import math
from abc import abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import override

from galadril_inference.common.exceptions import ModelLoadError
from galadril_inference.common.types import (
    ModelMeta,
    ModelSchema,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.models.base import BaseModel
from pydantic import ConfigDict, TypeAdapter

from science.contracts import Observation

_DECODE: Callable[..., object] = json.loads
_ROW = TypeAdapter(
    dict[str, str | int], config=ConfigDict(hide_input_in_errors=True)
)
_CHANNELS = tuple(f"x{i}" for i in range(96))


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate measurement field")
    return record


def _parse(data: object) -> Observation:
    if not isinstance(data, str) or len(data) > 1_048_576:
        raise ValueError("Invalid measurement payload")
    try:
        record = _DECODE(data, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError("Invalid measurement payload") from None
    fields = _ROW.validate_python(record, strict=True)
    index = fields.pop("index", None)
    time = fields.pop("timestamp", None)
    if (
        not isinstance(index, int)
        or index >= 2**64
        or not isinstance(time, str)
    ):
        raise ValueError("Invalid measurement coordinate")
    values: list[tuple[str, str]] = []
    for key, cell in fields.items():
        if key not in _CHANNELS or not isinstance(cell, str):
            raise ValueError("Invalid channel")
        values.append((key, cell))
    return Observation(index, time, tuple(values))


def _encode(row: Observation) -> tuple[list[float], dict[str, float]]:
    """Encode presence, numeric type and bounded magnitude per channel."""
    cells = dict(row.values)
    vector: list[float] = []
    evidence: dict[str, float] = {}
    for channel in _CHANNELS:
        value = cells.get(channel)
        if not value:
            vector.extend((0.0, 0.0, 0.0))
            continue
        try:
            number = float(value)
        except ValueError:
            vector.extend((1.0, 0.0, 0.0))
            continue
        if not math.isfinite(number):
            raise ValueError("Non-finite measurement")
        evidence[channel] = number
        vector.extend((1.0, 1.0, math.atan(number)))
    if not any(vector) or len(evidence) > 16:
        raise ValueError("Empty measurement or too many Vision scalars")
    return vector, evidence


class _Observer(BaseModel):
    def __init__(self) -> None:
        self._loaded = False

    @property
    @abstractmethod
    def owner(self) -> str:
        """Return the single compiled ontology identifier."""

    @override
    def meta(self) -> ModelMeta:
        """Identify the operator-installed model without resolving a provider."""
        return ModelMeta(name=self.owner.replace(".", "_"), version="1.0.1")

    def _release(self) -> bytes:
        return f"{self.owner}/{self.meta().version}\n".encode("ascii")

    @override
    def load(self, artifact_path: str) -> None:
        """Use only the declared, weightless encoder release."""
        self._loaded = False
        release = self._release()
        with (Path(artifact_path) / "observer.release").open("rb") as source:
            actual = source.read(len(release) + 1)
        if actual != release:
            raise ModelLoadError(self.meta().name, "Unknown observer release")
        self._loaded = True

    @override
    def download(self, target_path: str) -> None:
        """Stage the ontology and release marker for the native artifact store."""
        (Path(target_path) / "observer.release").write_bytes(self._release())

    @override
    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Preserve raw coordinates and expose only finite measured scalars."""
        if not self._loaded:
            raise RuntimeError("Observer is inactive")
        if request.model_name != self.meta().name:
            raise ValueError("Wrong observer")
        row = _parse(request.features.get("data"))
        vector, evidence = _encode(row)
        prediction: dict[str, object] = {
            "embedding": vector,
            "label": "measurement",
            "gol_symbol_key": self.owner + "::Subject",
            "gol_value": {"display_name": "measurement"},
            "gol_event_value": {
                "kind": "measurement",
                "sample_index": str(row.index),
                "coordinate": row.timestamp,
            },
        }
        if evidence:
            prediction["scalar_evidence"] = evidence
        return PredictionResult(
            model_name=request.model_name,
            model_version=self.meta().version,
            request_id=request.request_id,
            prediction=prediction,
        )

    @override
    def input_schema(self) -> ModelSchema:
        """Expect one JSON-encoded observation from the text decoder."""
        return {
            "type": "object",
            "required": ["data"],
            "properties": {"data": {"type": "string"}},
        }

    @override
    def output_schema(self) -> ModelSchema:
        """Require the projection needed by the bound resolver and sink."""
        return {
            "type": "object",
            "required": [
                "embedding",
                "gol_symbol_key",
                "gol_value",
                "gol_event_value",
            ],
        }

    @override
    def cleanup(self) -> None:
        """End the model lifetime."""
        self._loaded = False


class MachineObserver(_Observer):
    """Project machine sensor events for the machine ontology."""

    @property
    @override
    def owner(self) -> str:
        return "science.machine"


class RiverObserver(_Observer):
    """Project river gauge readings for the river ontology."""

    @property
    @override
    def owner(self) -> str:
        return "science.river"
