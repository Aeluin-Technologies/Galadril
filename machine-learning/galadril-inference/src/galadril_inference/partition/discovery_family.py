"""Construct the comparison family without access to detector scores."""

from collections import deque
from dataclasses import dataclass, field

from .contracts import Axis, DiscoveryRequest, Plan, Snapshot
from .grouping import Bucket, SpatialIndex, groups
from .replay import digest


@dataclass(frozen=True, slots=True)
class Slice:
    """An ordered path and its eligible observation indices."""

    key: str
    parent: str | None
    label: str
    members: tuple[int, ...]
    path: tuple[int, ...]


@dataclass(slots=True)
class Family:
    """Enumerate eligible comparisons before exposing a single outcome to ranking."""

    root: Slice
    size: int
    children: dict[str, dict[int, list[Slice]]] = field(default_factory=dict)
    truncated: bool = False
    remaining: int = 262144
    slots: int = 4095

    def enumerate_paths(
        self,
        plan: Plan,
        request: DiscoveryRequest,
        snapshot: Snapshot,
        spatial: SpatialIndex | None,
        floor: int,
        reference: int,
    ) -> None:
        axes = sorted(
            range(len(plan.axes)),
            key=lambda i: digest(plan.axes[i].model_dump()),
        )
        queue = deque([self.root])
        while queue:
            parent = queue.popleft()
            if len(parent.path) >= request.max_depth:
                continue
            for index in axes:
                if index in parent.path:
                    continue
                if self.slots == 0 or self.remaining < len(parent.members):
                    self.truncated = True
                    return
                axis = plan.axes[index]
                parts = self._expand(parent, axis, snapshot, spatial)
                for bucket, members in parts:
                    if len(members) < floor or len(parent.members) - len(
                        members
                    ) < max(1, reference):
                        continue
                    child = Slice(
                        digest([parent.key, axis.model_dump(), bucket])[:32],
                        parent.key,
                        str(bucket),
                        members,
                        parent.path + (index,),
                    )
                    self.children.setdefault(parent.key, {}).setdefault(
                        index, []
                    ).append(child)
                    self.size += 1
                    self.slots -= 1
                    queue.append(child)

    def _expand(
        self,
        parent: Slice,
        axis: Axis,
        snapshot: Snapshot,
        spatial: SpatialIndex | None,
    ) -> list[tuple[Bucket, tuple[int, ...]]]:
        """Charge membership work even when grouping exhausts a limit."""
        parts = groups(
            snapshot,
            parent.members,
            axis,
            spatial,
            self.remaining,
            self.slots,
        )
        if parts is None:
            self.truncated = True
            # A failed grouping can still consume membership work. Charge
            # the maximum expansion allowed by the corresponding axis.
            factor = {"relation": 32, "time": 16}.get(axis.kind, 1)
            self.remaining -= factor * len(parent.members)
            return []
        self.remaining -= sum(len(members) for _, members in parts)
        return parts
