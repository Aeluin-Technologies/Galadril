"""Plan complete sibling sets within one command's membership budget."""

from collections.abc import Callable
from dataclasses import dataclass, field

from .contracts import Capabilities, Estimate, Node, Plan, Policy, Snapshot
from .grouping import SpatialIndex, groups
from .replay import digest


@dataclass(frozen=True, slots=True)
class Task:
    """An ordered partition membership with optional incoming context."""

    key: str
    parent: str | None
    depth: int
    label: str
    members: tuple[int, ...]
    context: Estimate | None = None
    axis_index: int = -1


@dataclass(slots=True)
class Refinement:
    """Keep resource and override accounting local to a single tree."""

    plan: Plan
    snapshot: Snapshot
    spatial: SpatialIndex | None
    limits: Capabilities
    remaining: int = 262144
    visited: set[str] = field(default_factory=set)

    def verify_overrides(self) -> None:
        """Reject instructions for nodes absent from the final cut."""
        if self.visited != self.plan.overrides.keys():
            raise ValueError("Unreachable partition override")

    def expand(
        self,
        task: Task,
        node: Node,
        root: Node,
        capacity: int,
        refine: Callable[[Node, Policy], str],
    ) -> tuple[Node, list[Task]]:
        """Choose a complete refinement, or retain the parent with a reason."""
        action: str | None = self.plan.overrides.get(task.key)
        if action:
            self.visited.add(task.key)
        start = task.axis_index + 1
        if start == len(self.plan.axes):
            if action == "split":
                raise ValueError("No deeper axis")
            return node, []
        if action is None:
            action = refine(node, self.plan.policy)
        if action in {"keep", "merge"}:
            return node.model_copy(update={"decision": action}), []
        if action != "split":
            raise ValueError("Unsupported refinement decision")

        floor = max(self.limits.min_rows, self.plan.policy.min_samples)
        context = {"parent": node.estimate, "shared": root.estimate}.get(
            self.limits.context
        )
        stop = len(self.plan.axes) if self.plan.crossed else start + 1
        children: list[Task] = []
        remaining = self.remaining
        for index in range(start, stop):
            axis = self.plan.axes[index]
            parts = groups(
                self.snapshot,
                task.members,
                axis,
                self.spatial,
                remaining,
                capacity - len(children),
            )
            if parts is None:
                return node.model_copy(update={"decision": "budget"}), []
            if any(len(indices) < floor for _, indices in parts):
                return node.model_copy(update={"decision": "merge"}), []
            remaining -= sum(len(indices) for _, indices in parts)
            for key, indices in parts:
                identity: list[object] = [task.key, axis.model_dump(), key]
                if self.plan.crossed:
                    identity.append(index)
                children.append(
                    Task(
                        digest(identity)[:32],
                        task.key,
                        task.depth + 1,
                        str(key),
                        indices,
                        context,
                        index,
                    )
                )
        self.remaining = remaining
        return node.model_copy(update={"decision": "split"}), children
