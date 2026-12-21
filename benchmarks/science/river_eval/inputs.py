"""Finite samples and frozen graph batches for discovery only."""

from datetime import datetime
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

type Matrix = tuple[tuple[FiniteFloat, ...], ...]


class _Input(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", strict=True, hide_input_in_errors=True
    )


class Series(_Input):
    """One chronological window after the coordinator makes the split."""

    timestamps: tuple[str, ...] = Field(min_length=3, max_length=1_000_000)
    values: tuple[tuple[FiniteFloat | None, ...], ...]

    @model_validator(mode="after")
    def aligned(self) -> Self:
        """Reject ambiguous time axes and malformed station vectors."""
        if len(self.timestamps) != len(self.values):
            raise ValueError("Unequal row counts")
        width = len(self.values[0])
        if not 2 <= width <= 64 or any(
            len(row) != width for row in self.values
        ):
            raise ValueError("Invalid river station count")
        previous = None
        for stamp in self.timestamps:
            point = datetime.fromisoformat(stamp)
            if point.tzinfo or (previous is not None and point <= previous):
                raise ValueError("Expected strictly ordered dataset timestamps")
            previous = point
        return self


def _check_grid(values: list[float]) -> None:
    low, high = min(values), max(values)
    # Upstream max_accuracy allocates a grid ending at high + low.
    if (
        low < 0
        or high > 1e100
        or (high > low and (high - low < high / 100 or (high - low) / 100 == 0))
    ):
        raise ValueError("Unsupported VAR or binary threshold grid")


class Batch(_Input):
    """Frozen predictions and private labels, each indexed by effect then cause."""

    predictions: tuple[Matrix, ...] = Field(min_length=1, max_length=10000)
    labels: tuple[tuple[tuple[int, ...], ...], ...]

    @model_validator(mode="after")
    def aligned(self) -> Self:
        """Require one equal-width, nondegenerate reference per prediction."""
        n = len(self.predictions[0])
        if not 2 <= n <= 64 or len(self.labels) != len(self.predictions):
            raise ValueError("Incompatible graph batches")
        extrema: list[float] = []
        for graph, label in zip(self.predictions, self.labels, strict=True):
            for matrix in (graph, label):
                if len(matrix) != n or any(len(row) != n for row in matrix):
                    raise ValueError("Non-square graph")
            if any(label[i][i] for i in range(n)):
                raise ValueError("Unexpected self-label")
            pairs = [(i, j) for i in range(n) for j in range(n) if i != j]
            if {label[i][j] for i, j in pairs} != {0, 1}:
                raise ValueError("Expected both edge classes")
            values = [graph[i][j] for i, j in pairs]
            _check_grid(values)
            extrema.extend((min(values), max(values)))
        _check_grid(extrema)
        return self
