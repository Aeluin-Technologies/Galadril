"""Runs independent PCMCI windows in a bounded Ray Data qualification job."""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Iterator, Mapping
from importlib import import_module
from typing import Literal, Protocol, runtime_checkable

import pandas as pd
from amarth.discovery.pcmci import PcmciDiscoverer
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator


class Signal(BaseModel):
    """Carries one finite, time-ordered feature series."""

    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1)
    samples: list[FiniteFloat] = Field(min_length=16, max_length=32768)


class CausalWindow(BaseModel):
    """Carries one complete aligned window with a manifest-local identity."""

    model_config = ConfigDict(extra="forbid", strict=True)
    window_id: str = Field(min_length=1)
    signals: list[Signal] = Field(min_length=2, max_length=32)

    @model_validator(mode="after")
    def validate_signals(self) -> CausalWindow:
        if len({signal.name for signal in self.signals}) != len(self.signals):
            raise ValueError("Signal names must be distinct")
        if len({len(signal.samples) for signal in self.signals}) != 1:
            raise ValueError("Signals must be aligned")
        return self

    def row(self) -> dict[str, object]:
        """Returns an Arrow-compatible row with a fixed schema."""
        return {
            "window_id": self.window_id,
            "signals": [
                {"name": signal.name, "samples": signal.samples}
                for signal in self.signals
            ],
        }


class CausalEdge(BaseModel):
    """Returns the scientific statistics needed to compare discovery runs."""

    model_config = ConfigDict(extra="forbid", strict=True)
    source: str
    target: str
    lag: int = Field(ge=1)
    effect: FiniteFloat
    q_value: FiniteFloat = Field(ge=0, le=1)

    def row(self) -> dict[str, object]:
        """Returns an Arrow-compatible edge result."""
        return {
            "source": self.source,
            "target": self.target,
            "lag": self.lag,
            "effect": self.effect,
            "q_value": self.q_value,
        }


class CausalWindowResult(BaseModel):
    """Binds scientific evidence to the originating manifest item."""

    model_config = ConfigDict(extra="forbid", strict=True)
    window_id: str
    edges: list[CausalEdge]


@runtime_checkable
class _Edges(Protocol):
    def __call__(
        self, *, data: Literal[True]
    ) -> Iterable[tuple[Hashable, Hashable, Mapping[str, object]]]: ...


type _Row = dict[str, object]


class _Dataset(Protocol):
    def map(
        self,
        fn: Callable[[_Row], _Row],
        *,
        compute: object,
        num_cpus: float,
    ) -> _Dataset: ...

    def iter_rows(self) -> Iterable[_Row]: ...


@runtime_checkable
class _RayData(Protocol):
    def from_items(
        self, items: list[_Row], *, override_num_blocks: int
    ) -> _Dataset: ...

    def TaskPoolStrategy(self, *, size: int) -> object: ...


_attribute: Callable[[object, str], object] = getattr


def analyze_window(window: CausalWindow) -> CausalWindowResult:
    """Executes Amarth's PCMCI kernel without time-series partitioning."""
    frame = pd.DataFrame(
        {signal.name: signal.samples for signal in window.signals}
    )
    graph = PcmciDiscoverer().fit(frame)
    edges_view = _attribute(graph, "edges")
    if not isinstance(edges_view, _Edges):
        raise TypeError("Missing NetworkX edge view")

    edges = [
        CausalEdge.model_validate(
            {
                "source": source,
                "target": target,
                "lag": attributes["optimal_lag"],
                "effect": attributes["effect_size"],
                "q_value": attributes["q_value"],
            }
        )
        for source, target, attributes in edges_view(data=True)
    ]
    edges.sort(key=lambda edge: (edge.source, edge.target))
    return CausalWindowResult(window_id=window.window_id, edges=edges)


def _analyze_row(row: _Row) -> _Row:
    result = analyze_window(CausalWindow.model_validate(row))
    return {
        "window_id": result.window_id,
        "edges": [edge.row() for edge in result.edges],
    }


def stream_causal_windows(
    windows: list[CausalWindow], *, parallelism: int
) -> Iterator[CausalWindowResult]:
    """Streams a small admitted manifest on an already connected Ray cluster.

    The caller owns authorization, result persistence, and cluster lifecycle.
    Dataset row order is unspecified. The manifest identity correlates results.
    """
    if parallelism <= 0:
        raise ValueError("Parallelism must be positive")
    if len({window.window_id for window in windows}) != len(windows):
        raise ValueError("Window identifiers must be distinct")
    if not windows:
        return

    sdk = import_module("ray.data")
    if not isinstance(sdk, _RayData):
        raise TypeError("Missing public Ray Data dataset API")

    dataset = sdk.from_items(
        [window.row() for window in windows],
        override_num_blocks=min(parallelism, len(windows)),
    )
    results = dataset.map(
        _analyze_row,
        compute=sdk.TaskPoolStrategy(size=parallelism),
        num_cpus=1,
    )
    for row in results.iter_rows():
        yield CausalWindowResult.model_validate(row)
