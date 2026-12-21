"""Host-side projection of Amarth PCMCI results into benchmark edges."""

from collections.abc import Mapping, Sequence

import numpy as np
import pandas as pd

from science.contracts import Edge, Observation
from science.engine.window import matrix


def _lag(attributes: Mapping[str, object], maximum: int) -> int:
    lag = attributes.get("optimal_lag")
    if type(lag) is not int or not 1 <= lag <= maximum:
        raise ValueError("Amarth returned an invalid lag")
    return lag


def discover(rows: Sequence[Observation], max_lag: int) -> tuple[Edge, ...]:
    """Run Amarth on one dense, regularly spaced recording.

    Raises:
        ValueError: If sampling, variation, channel or lag checks fail.
    """
    if type(max_lag) is not int or not 1 <= max_lag <= 64:
        raise ValueError("Expected a lag between 1 and 64 samples")
    names, values, _ = matrix(rows, max(32, 3 * max_lag + 1))
    if len(names) < 2 or any(
        np.ptp(values[:, i]) == 0 for i in range(len(names))
    ):
        raise ValueError("Discovery requires at least two varying channels")

    from amarth.discovery.pcmci import PcmciDiscoverer

    graph = PcmciDiscoverer(tau_max=max_lag).fit(
        pd.DataFrame(values, columns=list(names))
    )
    edges: list[Edge] = []
    for source, target, attributes in graph.edges(data=True):
        if not isinstance(source, str) or not isinstance(target, str):
            raise ValueError("Invalid discovery labels")
        if source not in names or target not in names or source == target:
            raise ValueError("Invalid discovery endpoints")
        edges.append(
            Edge(source=source, target=target, lag=_lag(attributes, max_lag))
        )
    return tuple(sorted(edges, key=lambda e: (e.source, e.target, e.lag)))
