"""One independent membership check under a direct-parent fault model."""

from collections import Counter
from decimal import Decimal
from itertools import combinations
from typing import Literal

from pydantic import BaseModel, ConfigDict

from science.causrca import alias
from science.causrca.channels import CHANNELS
from science.causrca_eval.runner import projected_changes

type Graph = tuple[tuple[str, str], ...]
type Rivals = tuple[tuple[str, ...], ...]

_ALARMS = frozenset(alias(k) for k, kind in CHANNELS.items() if kind == "Alarm")
_UNIVERSE = frozenset(map(alias, CHANNELS))
_MAX_FAULTS = 3


class CheckPlan(BaseModel):
    """Conditional fault sets with checks frozen under the minimal model."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
    prefix_sha256: str
    graph_sha256: str
    repeated_edges: int
    self_loops: int
    status: Literal[
        "ambiguous_state",
        "no_active_alarm",
        "uncovered_alarm",
        "beyond_budget",
        "single_cover",
        "check_available",
        "unresolved",
    ]
    rivals: Rivals = ()
    checks: tuple[str, ...] = ()

    def worst_remaining(self, channel: str | None) -> int:
        """Return the larger branch size after a perfect binary inspection."""
        yes = sum(channel in rival for rival in self.rivals)
        return max(yes, len(self.rivals) - yes)


def active_alarms(prefix: bytes) -> frozenset[str] | None:
    """Withhold on conflicting final publications at the same clock tick."""
    last: dict[str, tuple[Decimal, set[bool]]] = {}
    if not prefix:
        raise ValueError("empty diagnostic prefix")
    for at, key, value in projected_changes(prefix):
        if key in _ALARMS:
            if key not in last or at > last[key][0]:
                last[key] = (at, set())
            last[key][1].add(value == "True")
    if any(len(states) > 1 for _, states in last.values()):
        return None
    return frozenset(key for key, (_, states) in last.items() if True in states)


def alarm_parents(active: frozenset[str], edges: Graph) -> tuple[set[str], ...]:
    """Project the expert multigraph onto distinct non-alarm parents.

    Repeated edges cannot add independent support. Self-loops never cross
    the non-alarm to alarm boundary. Validate even the unused endpoints.
    """
    if any(a not in _UNIVERSE or b not in _UNIVERSE for a, b in edges):
        raise ValueError("invalid expert graph")
    return tuple(
        {a for a, b in edges if b == alarm and a not in _ALARMS}
        for alarm in sorted(active)
    )


def minimal_covers(parents: tuple[set[str], ...]) -> Rivals:
    """Keep every inclusion-minimal cover within the three-fault profile.

    Each chosen fault must be the sole explanation for at least one alarm.
    This witness test removes redundant supersets without discarding larger
    alternatives that do not contain a smaller explanation.
    """
    candidates = sorted(set[str]().union(*parents))
    result: list[tuple[str, ...]] = []
    for size in range(1, _MAX_FAULTS + 1):
        for choice in combinations(candidates, size):
            if all(not group.isdisjoint(choice) for group in parents) and all(
                any(group.intersection(choice) == {key} for group in parents)
                for key in choice
            ):
                result.append(choice)
    return tuple(result)


def minimax_checks(rivals: Rivals) -> tuple[str, ...]:
    """Maximize guaranteed eliminations with equal, noiseless check costs."""
    counts = Counter(key for rival in rivals for key in rival)
    gains = {key: min(n, len(rivals) - n) for key, n in counts.items()}
    best = max(gains.values(), default=0)
    return tuple(
        sorted(key for key, gain in gains.items() if gain == best and gain)
    )


def parent_supersets(parents: tuple[set[str], ...], minimal: Rivals) -> Rivals:
    """Expand only within active parents, preserving the original size cap.

    Every finite cover contains an inclusion-minimal cover. Distinct minimal
    seeds can yield the same superset, which must count only once.
    """
    candidates = set[str]().union(*parents)
    covers = set(minimal)
    for seed in minimal:
        remaining = sorted(candidates.difference(seed))
        for size in range(1, _MAX_FAULTS - len(seed) + 1):
            for extra in combinations(remaining, size):
                covers.add(tuple(sorted((*seed, *extra))))
    return tuple(sorted(covers, key=lambda group: (len(group), group)))
