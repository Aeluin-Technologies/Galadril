"""One fixed synthetic population under a caller-frozen identity assignment.

Assume complete registration, independent randomization, consistency, no
interference, overlap and outcome-blind linkage. The sixteen distinct external
subjects never enter linkage. The sole possible active-treatment record for
subject r0 is r1. It belongs to r0 exactly in the linked branch. This provider
neither reads partition weights nor infers, revises or pools assignments.
"""

from collections.abc import Hashable
from importlib.metadata import version
from math import isclose
from typing import Literal

import networkx as nx
import pandas as pd
from amarth import DowhyEstimator
from amarth.trials.identity import ConditionalEffect

type Assignment = Literal["linked", "separate"]


def estimate(assignment: Assignment) -> float:
    """Return DoWhy's one-versus-zero effect on the closed 17-subject register.

    Raises:
        ValueError: Unsupported branch, provider drift, missing identification,
            inconsistent evidence or failure of the fixed cell-mean oracle.
    """
    if assignment not in ("linked", "separate") or version("dowhy") != "0.14":
        raise ValueError("Unsupported identity sensitivity study")

    active = assignment == "linked"
    frame = pd.DataFrame(
        {
            "exposure": (0, 0, 1, 1) * 4 + (int(active),),
            "response": (0, 1, 0, 1) * 4 + (1,),
        }
    )
    graph: nx.DiGraph[Hashable] = nx.DiGraph([("exposure", "response")])
    estimator = DowhyEstimator(refutation_simulations=0)
    result = estimator.estimate_effect(frame, graph, "exposure", "response")
    if result is None:
        raise ValueError("Missing conditional estimate")
    effect = ConditionalEffect.model_validate(result, from_attributes=True)

    # The arm containing r0 has five successes in nine, the other four in eight.
    reference = 1 / 18 if active else -1 / 18
    if not isclose(effect.ate, reference, abs_tol=1e-10, rel_tol=0):
        raise ValueError("Conditional contrast disagrees with the register")
    return effect.ate
