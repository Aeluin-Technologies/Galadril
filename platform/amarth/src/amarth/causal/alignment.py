"""Construct evidence grids without inspecting outcomes or fitting models."""

from collections import defaultdict, deque
from hashlib import sha256
from math import fsum

import pandas as pd

from amarth.experiment import Investigation
from amarth.observations import ObservationWindow


def object_key(node: str) -> str:
    """Derive the stable key used in the study plan."""
    return "sha256:" + sha256(node.encode()).hexdigest()


def _claim_record(seen: set[str], key: str) -> None:
    """Prevent replays before time aggregation or within-record expansion."""
    if not key.strip() or key in seen:
        raise ValueError("Missing or repeated sampling record")
    seen.add(key)


def _independent_grid(
    plan: Investigation, window: ObservationWindow
) -> pd.DataFrame:
    """Unpivot complete measurement tuples within one signed observation at a time."""
    first = plan.variables[0]
    kind = first.feature.partition(".")[0]
    fields = {
        unit: {
            v.name: f"{v.feature.partition('.')[2]}_{unit}"
            for v in plan.variables
        }
        for unit in plan.independent_units
    }
    rows: deque[dict[str, float]] = deque(maxlen=plan.max_samples)
    positions: deque[int] = deque(maxlen=plan.max_samples)
    seen: set[str] = set()
    for ordinal, observation in enumerate(window.observations):
        if observation.observation_type != kind or (
            first.node is not None
            and first.node
            not in (
                observation.graph_node_id,
                object_key(observation.graph_node_id),
            )
        ):
            continue
        scalars = observation.scalar_values
        claimed = False
        for unit, binding in enumerate(fields.values()):
            if all(key in scalars for key in binding.values()):
                if plan.modifier is not None and not claimed:
                    _claim_record(seen, observation.observation_id)
                    claimed = True
                # Preserve both original axes even after missingness and tail capping.
                positions.append(ordinal * len(fields) + unit)
                rows.append(
                    {name: scalars[key] for name, key in binding.items()}
                )
    return pd.DataFrame(
        list(rows),
        index=pd.Index(list(positions), dtype="int64"),
        columns=[v.name for v in plan.variables],
        dtype=float,
    )


def grid(
    plan: Investigation, window: ObservationWindow, scale: int
) -> pd.DataFrame:
    """Aggregate only selected features without filling missing time or allocating empty buckets."""
    if plan.independent_units:
        return _independent_grid(plan, window)
    width = window.bucket * scale
    cells: dict[str, dict[int, list[float]]] = {
        v.name: defaultdict(list) for v in plan.variables
    }
    seen: set[str] = set()
    for observation in window.observations:
        claimed = False
        prefix = observation.observation_type + "."
        tick = (observation.observed_at - window.start) // width
        for variable in plan.variables:
            if (
                variable.node is not None
                and variable.node != observation.graph_node_id
                and variable.node != object_key(observation.graph_node_id)
            ):
                continue
            if variable.feature.startswith(prefix):
                value = observation.scalar_values.get(
                    variable.feature[len(prefix) :]
                )
                if value is not None:
                    if plan.modifier is not None and not claimed:
                        _claim_record(seen, observation.observation_id)
                        claimed = True
                    cells[variable.name][tick].append(value)
    columns = {
        name: {
            tick: fsum(values) / len(values) for tick, values in buckets.items()
        }
        for name, buckets in cells.items()
    }
    return pd.DataFrame(columns).sort_index().tail(plan.max_samples)


def aligned(plan: Investigation, data: pd.DataFrame) -> pd.DataFrame:
    """Shift by elapsed ticks before complete-case selection, never by row position."""
    return pd.DataFrame(
        {
            v.name: data[v.name].set_axis(
                pd.Index(data.index.to_numpy(dtype="int64") + v.lag)
            )
            for v in plan.variables
        }
    ).reindex(data.index)
