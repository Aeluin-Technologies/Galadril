"""Bounded discovery over an outcome-independent family of partition paths."""

import json
from abc import abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from heapq import heappop, heappush
from math import isfinite
from types import MappingProxyType
from typing import Annotated

from pydantic import Field, StrictBool, StrictInt

from .contracts import (
    Axis,
    Capabilities,
    Cell,
    Contract,
    DetectionKind,
    DiscoveryReport,
    DiscoveryRequest,
    Estimate,
    Evidence,
    Finding,
    Label,
    Metric,
    Name,
    Node,
    Number,
    Parameter,
    ParameterText,
    Plan,
    Rate,
    Report,
    Snapshot,
    Tables,
    Values,
    Work,
)
from .discovery_family import Family, Slice
from .execution import Memo, PartitionModel
from .grouping import SpatialIndex
from .replay import digest


class Detector(Contract):
    """Validated method declaration after interpreting the detector's parameters."""

    roles: Annotated[tuple[Name, ...], Field(max_length=32)] = ()
    defaults: Annotated[dict[Name, Parameter], Field(max_length=16)] = Field(
        default_factory=dict
    )
    method: ParameterText
    evaluation: ParameterText
    assumptions: Label
    phenomenon: ParameterText
    kind: DetectionKind
    min_rows: Annotated[StrictInt, Field(ge=1, le=16384)]
    min_reference: Annotated[StrictInt, Field(ge=0, le=16384)] = 1
    sample_only: StrictBool = False


@dataclass(frozen=True, slots=True)
class Comparison:
    """A sample and its parent's disjoint remainder, with the full testing budget."""

    work: Work
    reference: tuple[Mapping[str, Cell], ...]
    parameters: Mapping[str, Parameter]
    alpha: float
    family_size: int


class Signal(Contract):
    """A raw detector decision, subject to family-wise error control for tests."""

    value: Number
    threshold: Number
    active: StrictBool
    evidence: Evidence
    priority: Metric
    tables: Tables | None = None
    p_value: Rate | None = None
    probability: Rate | None = None


class DiscoveryModel(PartitionModel):
    """Implement a comparison on authorized features without receiving raw source handles."""

    @abstractmethod
    def detector(self, parameters: Mapping[str, Parameter]) -> Detector:
        """Reject unknown options and declare the exact assumptions and support."""

    @abstractmethod
    def compare(self, comparison: Comparison) -> Signal | None:
        """Return a positive or negative decision, or None when not evaluable."""

    def rank_axis(
        self,
        axis: Axis,
        work: Work,
        groups: tuple[tuple[int, ...], ...],
        parameters: Mapping[str, Parameter],
    ) -> float:
        """Prefer broadly supported, balanced dimensions. Indices address work.rows."""
        counts = [len(group) for group in groups]
        total = sum(counts)
        return min(1.0, total / len(work.rows)) * (
            1 - sum((n / total) ** 2 for n in counts)
        )

    def evaluate_findings(
        self, report: Report, outcomes: Mapping[str, object]
    ) -> dict[str, float]:
        """Score only explicitly adjudicated findings in this model's report.

        Outcomes must refer to the same population, horizon and event. Omit
        unlabeled comparisons. Undefined rates are absent from the result.
        Implementations can override this metric for other evaluation designs.
        """
        meta = self.meta()
        discovery = report.discovery
        if (
            discovery is None
            or report.model != meta.name
            or report.version != meta.version
        ):
            raise ValueError("Incompatible discovery report")
        by_key = {item.key: item for item in discovery.findings}
        if not outcomes or not outcomes.keys() <= by_key.keys():
            raise ValueError("Expected known discovery outcomes")
        tp = fp = tn = fn = 0
        losses: list[float] = []
        for key, observed in outcomes.items():
            if not isinstance(observed, bool):
                raise ValueError("Outcomes must be boolean")
            item = by_key[key]
            tp += int(observed and item.active)
            fp += int(not observed and item.active)
            tn += int(not observed and not item.active)
            fn += int(observed and not item.active)
            if item.probability is not None:
                losses.append((item.probability - int(observed)) ** 2)
        metrics: dict[str, float] = {
            "true_positive": tp,
            "false_positive": fp,
            "true_negative": tn,
            "false_negative": fn,
        }
        if tp + fp:
            metrics["precision"] = tp / (tp + fp)
        if tp + fn:
            metrics["recall"] = tp / (tp + fn)
        if losses:
            metrics["brier"] = sum(losses) / len(losses)
        return metrics

    def estimate(self, batch: tuple[Work, ...]) -> tuple[Estimate, ...]:
        """Require a discovery plan so comparisons cannot bypass family controls."""
        raise ValueError("Detector requires a discovery request")


def _cost(value: Contract) -> int:
    return (
        len(json.dumps(value.model_dump_json(), ensure_ascii=False).encode())
        + 4
    )


@dataclass(slots=True)
class _Search:
    model: DiscoveryModel
    plan: Plan
    request: DiscoveryRequest
    detector: Detector
    parameters: Mapping[str, Parameter]
    family: Family
    features: tuple[Mapping[str, Cell], ...]
    byte_budget: int
    identity: str
    namespace: str
    prior: Mapping[str, bytes]
    staged: Memo = field(default_factory=Memo)
    nodes: list[Node] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    visited: set[str] = field(default_factory=set)
    pending: list[tuple[float, int, Slice]] = field(default_factory=list)
    work_remaining: int = 262144
    tables: Tables | None = None

    def _work(self, part: Slice) -> Work:
        return Work(
            part.key,
            self.plan.features,
            tuple(self.features[i] for i in part.members),
            None,
            len(part.path),
            part.label,
            self.plan.axes[part.path[-1]] if part.path else None,
        )

    def _finding(self, key: str, signal: Signal) -> Finding:
        adjusted = (
            min(1.0, signal.p_value * self.family.size)
            if signal.p_value is not None
            else None
        )
        return Finding(
            key=digest([self.identity, key])[:32],
            node=key,
            phenomenon=self.detector.phenomenon,
            kind=self.detector.kind,
            value=signal.value,
            threshold=signal.threshold,
            active=signal.active
            and (adjusted is None or adjusted <= self.request.alpha),
            evidence=signal.evidence,
            p_value=signal.p_value,
            adjusted_p=adjusted,
            probability=signal.probability,
        )

    def _compare(self, part: Slice, parent: Slice | None) -> Signal | None:
        """Reuse only sample-only work, never prior admissions or ranking decisions."""
        work = self._work(part)
        reference: tuple[Mapping[str, Cell], ...] = ()
        if parent and not self.detector.sample_only:
            selected = set(part.members)
            reference = tuple(
                self.features[i] for i in parent.members if i not in selected
            )
        signature = ""
        if self.namespace and self.detector.sample_only:
            signature = digest(
                [
                    "comparison",
                    self.namespace,
                    self.identity,
                    self.family.size,
                    part.key,
                    part.path,
                    part.label,
                    work.axis.model_dump() if work.axis else None,
                    [dict(row) for row in work.rows],
                ]
            )
            if (prior := self.prior.get(signature)) is not None:
                saved = Signal.model_validate_json(prior)
                self.staged.entries[signature] = prior
                self.staged.hits += 1
                return saved
        signal = self.model.compare(
            Comparison(
                work,
                reference,
                self.parameters,
                self.request.alpha,
                self.family.size,
            )
        )
        if signal is not None and signature:
            self.staged.entries[signature] = signal.model_dump_json().encode()
        return signal

    def _visit(self, part: Slice, parent: Slice | None) -> bool:
        values: Values = {"support": float(len(part.members))}
        priority = 0.0
        finding = None
        signal = None
        if parent or (not self.detector.min_reference and self.family.size):
            values["reference"] = (
                float(len(parent.members) - len(part.members))
                if parent
                else 0.0
            )
            signal = self._compare(part, parent)
            if signal is not None:
                if signal.tables is not None and parent is None:
                    self.tables = signal.tables
                    encoded = json.dumps(
                        signal.tables, ensure_ascii=False, separators=(",", ":")
                    )
                    self.byte_budget -= (
                        len(json.dumps(encoded, ensure_ascii=False).encode())
                        + 16
                    )
                finding = self._finding(part.key, signal)
                priority = signal.priority
                values.update(finding.metrics())
                values["priority"] = priority
        node = Node(
            key=part.key,
            parent=part.parent,
            depth=len(part.path),
            label=part.label,
            axis_index=part.path[-1] if part.path else None,
            size=len(part.members),
            estimate=Estimate(values=values),
            tables=signal.tables
            if signal is not None and parent is not None
            else None,
        )
        cost = _cost(node) + (_cost(finding) if finding else 0)
        if cost > self.byte_budget:
            return False
        self.byte_budget -= cost
        if finding:
            self.findings.append(finding)
        action = self.plan.overrides.get(part.key)
        if action:
            self.visited.add(part.key)
        if action in {"keep", "merge"}:
            node = node.model_copy(update={"decision": action})
        elif part.key in self.family.children:
            if (
                parent is None
                or action == "split"
                or (finding and finding.active)
            ):
                heappush(self.pending, (-priority, len(self.nodes), part))
            else:
                node = node.model_copy(update={"decision": "keep"})
        elif action == "split":
            raise ValueError("No eligible discovery axis")
        self.nodes.append(node)
        return True

    def _rank(self, part: Slice) -> list[int]:
        work = self._work(part)
        positions = {i: j for j, i in enumerate(part.members)}
        scores: list[tuple[float, str, int]] = []
        for index, candidates in self.family.children[part.key].items():
            axis = self.plan.axes[index]
            memberships = tuple(
                tuple(positions[i] for i in child.members)
                for child in candidates
            )
            score = self.model.rank_axis(
                axis, work, memberships, self.parameters
            )
            if not isfinite(score):
                raise ValueError("Invalid discovery rank")
            scores.append((-score, digest(axis.model_dump()), index))
        return [index for _, _, index in sorted(scores)]

    def run(self, limit: int) -> None:
        self.work_remaining -= len(self.family.root.members)
        if not self._visit(self.family.root, None):
            raise ValueError("Discovery root exceeds transfer budget")
        while self.pending:
            _, position, parent = heappop(self.pending)
            expansions = 0
            for index in self._rank(parent):
                if expansions == self.request.max_axes:
                    break
                children = self.family.children[parent.key][index]
                cost = len(parent.members) * len(children)
                if (
                    len(self.nodes) + len(children) > limit
                    or cost > self.work_remaining
                ):
                    self.family.truncated = True
                    continue
                self.work_remaining -= cost
                before = len(self.nodes)
                findings = len(self.findings)
                entries, hits = len(self.staged.entries), self.staged.hits
                if not all(self._visit(child, parent) for child in children):
                    # Only complete sibling groups belong to the reusable cut.
                    while len(self.staged.entries) > entries:
                        self.staged.entries.popitem()
                    self.staged.hits = hits
                    for dropped in self.nodes[before:]:
                        self.visited.discard(dropped.key)
                    del self.nodes[before:]
                    del self.findings[findings:]
                    self.family.truncated = True
                    for _, i, _ in self.pending:
                        if i < before:
                            self.nodes[i] = self.nodes[i].model_copy(
                                update={"decision": "budget"}
                            )
                    self.pending.clear()
                    break
                expansions += 1
            self.nodes[position] = self.nodes[position].model_copy(
                update={"decision": "split" if expansions else "budget"}
            )
        if self.visited != self.plan.overrides.keys():
            raise ValueError("Unreachable discovery override")


def scan(
    model: DiscoveryModel,
    plan: Plan,
    request: DiscoveryRequest,
    snapshot: Snapshot,
    limits: Capabilities,
    spatial: SpatialIndex | None,
    node_bytes: int,
    data_digest: str,
    replay_digest: str,
    *,
    memo: Memo | None = None,
    namespace: str = "",
) -> Report:
    """Analyze the authorized sample with deterministic, budgeted family selection."""
    detector = model.detector(MappingProxyType(request.parameters))
    if detector.sample_only and detector.min_reference:
        raise ValueError("A sample-only detector cannot require reference rows")
    if detector.roles and (
        len(detector.roles) != len(plan.features)
        or len(set(detector.roles)) != len(detector.roles)
    ):
        raise ValueError("Incompatible detector feature roles")
    effective = {**detector.defaults, **request.parameters}
    if len(effective) > 16:
        raise ValueError("Detector parameter budget exceeded")
    parameters = MappingProxyType(effective)
    if detector.kind == "test" and any(
        axis.field in plan.features or axis.longitude in plan.features
        for axis in plan.axes
    ):
        raise ValueError("Test dimensions must exclude response features")
    if (
        limits.context != "independent"
        or limits.reconcile
        or limits.aggregation != "root"
    ):
        raise ValueError("Discovery requires independent comparisons")
    floor = max(plan.policy.min_samples, detector.min_rows, limits.min_rows)
    root = Slice(
        digest([])[:32], None, "", tuple(range(len(snapshot.root))), ()
    )
    family = Family(
        root, int(detector.min_reference == 0 and len(root.members) >= floor)
    )
    if len(root.members) >= floor:
        family.enumerate_paths(
            plan, request, snapshot, spatial, floor, detector.min_reference
        )
    meta = model.meta()
    identity = digest(
        [
            meta.name,
            meta.version,
            meta.tags,
            request.series,
            detector.model_dump(
                exclude=set() if detector.sample_only else {"sample_only"}
            ),
            effective,
            request.alpha,
            plan.features,
        ]
    )
    features = tuple(
        MappingProxyType({key: row[key] for key in plan.features})
        for row in snapshot.root
    )
    search = _Search(
        model,
        plan,
        request,
        detector,
        parameters,
        family,
        features,
        node_bytes,
        identity,
        namespace if memo is not None else "",
        memo.entries if memo is not None else {},
    )
    search.run(min(plan.budget, limits.max_nodes))
    discovery = DiscoveryReport(
        series=request.series,
        method=detector.method,
        evaluation=detector.evaluation,
        assumptions=detector.assumptions,
        alpha=request.alpha,
        family_size=family.size,
        parameters=effective,
        feature_roles=dict(zip(detector.roles, plan.features, strict=True))
        if detector.roles
        else {},
        axes=plan.axes,
        findings=tuple(search.findings),
        truncated=family.truncated,
    )
    report = Report(
        model=meta.name,
        version=meta.version,
        methods=limits.methods(),
        replay_digest=replay_digest,
        plan_digest=digest(plan.model_dump()),
        node_bytes=node_bytes,
        data_digest=data_digest,
        nodes=tuple(search.nodes),
        aggregate=discovery.totals(),
        tables=search.tables,
        discovery=discovery,
    )
    if len(report.model_dump_json().encode()) > 524288:
        raise ValueError("Discovery exceeds transfer budget")
    if memo is not None:
        memo.entries, memo.hits = search.staged.entries, search.staged.hits
    return report
