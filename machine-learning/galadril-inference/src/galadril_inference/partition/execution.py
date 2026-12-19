"""Bounded breadth-first inference. Publication is atomic at command return."""

import json
from abc import abstractmethod
from collections import deque
from collections.abc import Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field, replace
from itertools import batched
from types import MappingProxyType

from galadril_inference.common.types import (
    ModelSchema,
    PredictionRequest,
    PredictionResult,
)
from galadril_inference.models.base import BaseModel, validate_model_schema

from .contracts import (
    Capabilities,
    Cell,
    Estimate,
    Forecast,
    Node,
    Plan,
    Policy,
    Report,
    Snapshot,
    Values,
    Work,
)
from .grouping import SpatialIndex
from .refinement import Refinement, Task
from .replay import Cut, ReplayIdentity, restore_cut
from .replay import digest as digest


def _tick(value: Cell) -> int:
    if type(value) is not int or abs(value) >= 2**53:
        raise ValueError("Unsafe forecast tick")
    return value


@dataclass(slots=True)
class Memo:
    """One owner's last committed frontier, with no raw rows or lease handles."""

    entries: dict[str, bytes] = field(default_factory=dict)
    hits: int = 0


@dataclass(frozen=True, slots=True)
class Job:
    """Trusted adapter input. Reuse requires a separately admitted scope."""

    plan: Plan
    snapshot: Snapshot
    spatial: SpatialIndex | None = None
    memo: Memo | None = None
    scope: str = ""
    node_bytes: int = 104 * 1024
    prior: Report | tuple[Report, ...] | None = None


class PartitionModel(BaseModel):
    """Implement batch estimation and declare all cross-partition dependencies."""

    # Re-entry is opt-in. The estimator must be pure and safe to share across trials.
    scenario_safe: bool = False

    @abstractmethod
    def capabilities(self) -> Capabilities:
        """Declare topology, concurrency, batching and fan-in constraints."""

    @abstractmethod
    def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
        """Return one independent result per work item, in input order."""

    def refine(self, node: Node, policy: Policy) -> str:
        """Choose split, keep or merge. Admission and quotas remain host-owned."""
        return "split" if policy.relevant(node.estimate) else "keep"

    def evaluate(
        self, estimate: Estimate, observed: tuple[float, ...]
    ) -> dict[str, float]:
        """Score held-out observations for a single forecast or override the metric."""
        forecasts = [
            v for v in estimate.values.values() if isinstance(v, Forecast)
        ]
        if len(forecasts) != 1:
            raise ValueError("Expected one forecast for evaluation")
        return forecasts[0].evaluate(observed)

    def reconcile(
        self, parent: Estimate, children: tuple[Node, ...]
    ) -> tuple[Estimate, ...]:
        """Return aligned child estimates before any descendants are scheduled."""
        raise NotImplementedError("Missing reconciliation")

    def aggregate(self, root: Node, frontier: tuple[Node, ...]) -> Values:
        """Reduce a complete cut using model-defined algebra."""
        raise NotImplementedError("Missing aggregation")

    def compose(self, nodes: tuple[Node, ...]) -> Values:
        """Compose all levels, defaulting to a reduction of the adaptive frontier."""
        return self.aggregate(
            nodes[0], tuple(n for n in nodes if n.decision != "split")
        )

    def input_schema(self) -> ModelSchema:
        """Describe the serializable deployment parameters."""
        return validate_model_schema(Plan.model_json_schema())

    def output_schema(self) -> ModelSchema:
        """Describe the partition report returned to downstream consumers."""
        return validate_model_schema(Report.model_json_schema())

    def predict(self, request: PredictionRequest) -> PredictionResult:
        """Execute only host-constructed jobs, never interpret raw feature flags."""
        job = request.features.get("partition_job")
        if not isinstance(job, Job):
            raise ValueError("Missing partition job")
        result = execute(
            self,
            job.plan,
            job.snapshot,
            spatial=job.spatial,
            memo=job.memo,
            scope=job.scope,
            node_bytes=job.node_bytes,
            prior=job.prior,
        )
        return PredictionResult(
            result.model,
            result.version,
            {"partition": result.model_dump(mode="json")},
        )


@dataclass(slots=True)
class _Run:
    model: PartitionModel
    plan: Plan
    refinement: Refinement
    limits: Capabilities
    namespace: str
    features: tuple[Mapping[str, Cell], ...]
    serialized_rows: tuple[dict[str, Cell], ...]
    prior: Mapping[str, bytes] | None
    node_bytes: int
    replay: Cut
    staged: Memo = field(default_factory=Memo)
    staging_bytes: int = 8 * 1024 * 1024

    def evaluate(
        self, tasks: list[Task], pool: ThreadPoolExecutor
    ) -> list[Node]:
        """Skip unchanged inputs, bound queued batches and restore canonical order."""
        if (
            not tasks
            or self.limits.context != "previous"
            or tasks[0].depth != len(self.plan.axes)
        ):
            return self._parallel(tasks, pool)
        streams: dict[str | None, deque[Task]] = {}
        for task in tasks:
            streams.setdefault(task.parent, deque[Task]()).append(task)
        completed: dict[str, Node] = {}
        ready: list[Task] = [stream.popleft() for stream in streams.values()]
        while ready:
            wave = self._parallel(ready, pool)
            ready = []
            for node in wave:
                completed[node.key] = node
                if stream := streams[node.parent]:
                    ready.append(
                        replace(stream.popleft(), context=node.estimate)
                    )
        return [completed[task.key] for task in tasks]

    def _lookup(self, task: Task, signatures: dict[str, str]) -> bytes | None:
        if self.prior is not None:
            signature = digest(
                [
                    self.namespace,
                    task.key,
                    [self.serialized_rows[index] for index in task.members],
                    task.context.model_dump() if task.context else None,
                ]
            )
            signatures[task.key] = signature
            if (saved := self.prior.get(signature)) is not None:
                return saved
        if candidate := self.replay.get(task.key):
            node, context = candidate
            if (
                context == task.context
                and node.size == len(task.members)
                and node.depth == task.depth
                and node.parent == task.parent
                and node.label == task.label
                and node.axis_index
                == (
                    task.axis_index
                    if self.plan.crossed and task.depth
                    else None
                )
            ):
                return node.estimate.model_dump_json().encode()
        return None

    def _stage(self, encoded: bytes, signature: str | None) -> None:
        self.staging_bytes -= len(encoded)
        if self.staging_bytes < 0:
            raise ValueError("Exceeded estimator staging capacity")
        if signature:
            self.staged.entries[signature] = encoded

    def _parallel(
        self, tasks: list[Task], pool: ThreadPoolExecutor
    ) -> list[Node]:
        results: dict[str, Estimate] = {}
        signatures: dict[str, str] = {}
        pending: list[Work] = []
        for task in tasks:
            if (saved := self._lookup(task, signatures)) is not None:
                self._stage(saved, signatures.get(task.key))
                results[task.key] = Estimate.model_validate_json(saved)
                self.staged.hits += 1
                continue
            rows = tuple(self.features[index] for index in task.members)
            work = Work(
                task.key,
                self.plan.features,
                rows,
                task.context.model_copy(deep=True) if task.context else None,
                task.depth,
                task.label,
                self.plan.axes[task.axis_index] if task.depth else None,
                self.plan.forecast,
            )
            pending.append(work)

        for batch, estimates in self._batches(pending, pool):
            for item, estimate in zip(batch, estimates, strict=True):
                checked = Estimate.model_validate(estimate.model_dump())
                encoded = checked.model_dump_json().encode()
                self._stage(encoded, signatures.get(item.key))
                results[item.key] = checked
        nodes: list[Node] = []
        for task in tasks:
            estimate = results[task.key]
            self._validate_output(task, estimate)
            nodes.append(
                Node(
                    key=task.key,
                    parent=task.parent,
                    depth=task.depth,
                    axis_index=task.axis_index
                    if self.plan.crossed and task.depth
                    else None,
                    label=task.label,
                    size=len(task.members),
                    estimate=estimate,
                )
            )
        return nodes

    def _validate_output(self, task: Task, estimate: Estimate) -> None:
        interval = estimate.statistical
        if interval and (
            interval.samples > len(task.members)
            or self.limits.uncertainty != "confidence_interval"
        ):
            raise ValueError("Incompatible confidence interval")
        request = self.plan.forecast
        if request is None:
            return
        forecasts = [
            v for v in estimate.values.values() if isinstance(v, Forecast)
        ]
        last = max(
            _tick(self.features[index][request.tick]) for index in task.members
        )
        if not forecasts or any(
            pred.origin != last
            or len(pred.point) != request.horizon
            or pred.step != request.step
            for pred in forecasts
        ):
            raise ValueError("Forecast does not match the requested horizon")

    def _batches(
        self, pending: list[Work], pool: ThreadPoolExecutor
    ) -> Iterator[tuple[tuple[Work, ...], tuple[Estimate, ...]]]:
        batches = batched(pending, min(self.plan.batch, self.limits.max_batch))
        for wave in batched(
            batches, min(self.plan.workers, self.limits.parallelism)
        ):
            if len(wave) == 1:
                yield wave[0], self.model.estimate(wave[0])
            else:
                futures = [
                    pool.submit(copy_context().run, self.model.estimate, batch)
                    for batch in wave
                ]
                for batch, future in zip(wave, futures, strict=True):
                    yield batch, future.result()

    def _reserve(self, nodes: list[Node]) -> bool:
        """Reserve a complete sibling set in the JSON string transfer envelope."""
        size = sum(
            len(json.dumps(node.model_dump_json(), ensure_ascii=False).encode())
            + 4
            for node in nodes
        )
        if size > self.node_bytes:
            return False
        self.node_bytes -= size
        return True

    def _align(self, parent: Node, children: list[Node]) -> list[Node]:
        if not self.limits.reconcile:
            return children
        aligned = self.model.reconcile(parent.estimate, tuple(children))
        return [
            child.model_copy(
                update={
                    "estimate": Estimate.model_validate(estimate.model_dump())
                }
            )
            for child, estimate in zip(children, aligned, strict=True)
        ]

    def tree(self, pool: ThreadPoolExecutor) -> tuple[Node, ...]:
        tasks: list[Task] = [
            Task(digest([])[:32], None, 0, "", tuple(range(len(self.features))))
        ]
        nodes: list[Node] = self.evaluate(tasks, pool)
        output: list[Node] = []
        root = nodes[0]
        if not self._reserve(nodes):
            raise ValueError("Root estimate exceeds transfer budget")
        available = min(self.plan.budget, self.limits.max_nodes) - 1
        while nodes:
            following: list[Task] = []
            parents: list[tuple[int, int, int]] = []
            for task, node in zip(tasks, nodes, strict=True):
                resolved, children = self.refinement.expand(
                    task,
                    node,
                    root,
                    available - len(following),
                    self.model.refine,
                )
                output.append(resolved)
                if children:
                    start = len(following)
                    following.extend(children)
                    parents.append((len(output) - 1, start, len(following)))
            available -= len(following)
            estimates = self.evaluate(following, pool)
            tasks = []
            nodes = []
            for index, start, end in parents:
                parent = output[index]
                siblings = self._align(parent, estimates[start:end])
                if self.limits.reconcile:
                    for task, child in zip(
                        following[start:end], siblings, strict=True
                    ):
                        self._validate_output(task, child.estimate)
                if self._reserve(siblings):
                    nodes.extend(siblings)
                    tasks.extend(following[start:end])
                else:
                    output[index] = parent.model_copy(
                        update={"decision": "budget"}
                    )
        self.refinement.verify_overrides()
        return tuple(output)


def execute(
    model: PartitionModel,
    plan: Plan,
    snapshot: Snapshot,
    *,
    spatial: SpatialIndex | None = None,
    memo: Memo | None = None,
    scope: str = "",
    node_bytes: int = 500 * 1024,
    prior: Report | tuple[Report, ...] | None = None,
) -> Report:
    """Run one authorized snapshot. Commit reusable estimates only after fan-in.

    The host must authenticate any prior report and reauthorize the same
    principal, deployment, sources and projection before providing it.
    """
    meta = model.meta()
    if meta.version != plan.version:
        raise ValueError("Model version mismatch")
    limits = model.capabilities()
    limits.check(plan, len(snapshot.root))
    fields = plan.fields
    if any(not fields <= row.keys() for row in snapshot.root):
        raise ValueError("Missing observation field")
    identity = ReplayIdentity.bind(meta, limits, plan, snapshot, scope)
    replay = restore_cut(prior, identity, plan, limits, node_bytes)
    if plan.discovery:
        from .discovery import DiscoveryModel, scan

        if not isinstance(model, DiscoveryModel):
            raise ValueError("Model does not support discovery")
        result = scan(
            model,
            plan,
            plan.discovery,
            snapshot,
            limits,
            spatial,
            node_bytes,
            identity.data_digest,
            identity.replay_digest,
            memo=memo,
            namespace=identity.namespace if scope and limits.reusable else "",
        )
        return result

    columns = plan.features
    if plan.forecast:
        tick = plan.forecast.tick
        last = max(_tick(row[tick]) for row in snapshot.root)
        if last + plan.forecast.step * plan.forecast.horizon >= 2**53:
            raise ValueError("Unsafe forecast horizon")
        if tick not in columns:
            columns += (tick,)
    projected = tuple(
        {key: row[key] for key in columns} for row in snapshot.root
    )
    run = _Run(
        model,
        plan,
        Refinement(plan, snapshot, spatial, limits),
        limits,
        identity.namespace,
        tuple(MappingProxyType(row) for row in projected),
        projected,
        memo.entries if memo and limits.reusable else None,
        node_bytes,
        replay,
    )
    with ThreadPoolExecutor(
        max_workers=min(plan.workers, limits.parallelism)
    ) as pool:
        nodes = run.tree(pool)
    total = nodes[0].estimate.values
    if limits.aggregation == "custom":
        total = model.compose(nodes)
    report = Report(
        model=meta.name,
        version=meta.version,
        methods=limits.methods(),
        plan_digest=digest(plan.model_dump()),
        node_bytes=node_bytes,
        data_digest=identity.data_digest,
        replay_digest=identity.replay_digest,
        nodes=nodes,
        aggregate=total,
    )
    if len(report.model_dump_json().encode()) > 524288:
        raise ValueError("Partition result exceeds transfer budget")
    if memo is not None:
        memo.entries, memo.hits = run.staged.entries, run.staged.hits
    return report
