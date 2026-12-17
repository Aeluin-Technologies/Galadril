"""Object-centric discovery over admitted GOL occurrence projections."""

from collections.abc import Iterable, Iterator, Mapping
from hashlib import sha256
from pathlib import Path
from statistics import fmean

from galadril_inference.common.types import ModelMeta
from galadril_inference.partition.contracts import (
    Axis,
    Capabilities,
    Parameter,
    Plan,
    Row,
    Snapshot,
    Work,
)
from galadril_inference.partition.discovery import (
    Comparison,
    Detector,
    DiscoveryModel,
    Signal,
)

from .process_events import Event
from .process_policy import Policy
from .process_report import Profile


def _events(work: Work, policy: Policy) -> list[Event]:
    events = [Event.read(policy, work.features, row) for row in work.rows]
    if len({event.key for event in events}) != len(events):
        raise ValueError("Duplicate process event")
    return events


def _contrast(values: list[int], groups: tuple[tuple[int, ...], ...]) -> float:
    """Fraction of activity-time dispersion between eligible groups."""
    count = sum(map(len, groups))
    if not count:
        return 0.0
    center = fmean(values[i] for group in groups for i in group)
    total = sum((values[i] - center) ** 2 for group in groups for i in group)
    if not total:
        return 0.0
    between = sum(
        len(group) * (fmean(values[i] for i in group) - center) ** 2
        for group in groups
        if group
    )
    return min(1.0, between / total)


class ObjectCentricProcess(DiscoveryModel):
    """Object-relative temporal discovery and explicitly conditional diagnostics."""

    scenario_safe = True

    def meta(self) -> ModelMeta:
        """Identify the deployed algorithm independently of its feature bindings."""
        return ModelMeta(
            f"{type(self).__module__}.{type(self).__name__}", "1.0.0"
        )

    def capabilities(self) -> Capabilities:
        """Analyze each window independently. Event counts across slices are not additive."""
        return Capabilities(
            overlap=True,
            max_nodes=128,
            reusable=True,
            refinement="duration_concentration",
            composition="independent_evidence",
            uncertainty="none",
        )

    def detector(self, parameters: Mapping[str, Parameter]) -> Detector:
        """Declare the event roles and the meaning of an active finding."""
        policy = Policy.parse(parameters)
        return Detector(
            roles=policy.roles,
            method="object_interval_order",
            evaluation="declared_constraints_and_pressure",
            assumptions="Each row is one complete occurrence. Requirements apply per observed object within this slice. Capacity assumes constant slots. Two-half linear extrapolation is conditional. No causal inference.",
            min_rows=1,
            min_reference=0,
            sample_only=True,
            kind="score",
            phenomenon="process_pressure",
        )

    def batches(
        self,
        plan: Plan,
        components: Iterable[Snapshot],
        *,
        rows: int = 16384,
        bytes_limit: int = 1572864,
    ) -> Iterator[Snapshot]:
        """Pack independent components without splitting a connected trace.

        The caller supplies complete components from one authorized projection.
        Each yielded scope is independent. Commit a combined result only after
        exhaustion and successful admission of every scope. Keep time and
        resource statistics local to the population that witnessed them.
        """
        if not plan.discovery or plan.version != self.meta().version:
            raise ValueError("Expected a matching process discovery plan")
        if not 1 <= rows <= 16384 or not 1 <= bytes_limit <= 1572864:
            raise ValueError("Invalid process batch bounds")
        policy = Policy.parse(plan.discovery.parameters)
        fields = plan.fields
        seen_events: set[bytes] = set()
        seen_objects: set[bytes] = set()
        batch: list[Row] = []
        size = 2
        for component in components:
            if len(component.root) > rows or any(
                not fields <= row.keys() for row in component.root
            ):
                raise ValueError("Invalid process component")
            encoded = len(component.model_dump_json().encode())
            if encoded > bytes_limit:
                raise ValueError("Oversized process component")
            members: set[bytes] = set()
            for row in component.root:
                event = Event.read(policy, plan.features, row)
                key = sha256(event.key.encode()).digest()
                if key in seen_events:
                    raise ValueError("Expected independent event identities")
                seen_events.add(key)
                for identity in event.objects:
                    obj = sha256(identity.encode()).digest()
                    if obj in seen_objects:
                        raise ValueError(
                            "Expected independent object components"
                        )
                    members.add(obj)
                if len(seen_events) + len(seen_objects) + len(members) > 262144:
                    raise ValueError("Process identity budget exceeded")
            seen_objects.update(members)
            if batch and (
                len(batch) + len(component.root) > rows
                or size + encoded - 1 > bytes_limit
            ):
                yield Snapshot(tuple(batch))
                batch = []
                size = 2
            size += encoded - 2 + int(bool(batch))
            batch.extend(component.root)
        if not batch:
            raise ValueError("Missing process population")
        yield Snapshot(tuple(batch))

    def rank_axis(
        self,
        axis: Axis,
        work: Work,
        groups: tuple[tuple[int, ...], ...],
        parameters: Mapping[str, Parameter],
    ) -> float:
        """Prefer dimensions concentrating delays while preserving support."""
        events = _events(work, Policy.parse(parameters))
        score = max(
            _contrast([e.end - e.start for e in events], groups),
            _contrast([e.start - e.ready for e in events], groups),
        )
        if not score:
            return super().rank_axis(axis, work, groups, parameters) * 0.01
        return score * len({i for group in groups for i in group}) / len(events)

    def compare(self, comparison: Comparison) -> Signal:
        """Return full root evidence and comparable, bounded metrics on each refinement."""
        work = comparison.work
        policy = Policy.parse(comparison.parameters)
        events = sorted(
            _events(work, policy), key=lambda e: (e.start, e.end, e.key)
        )
        tables = Profile(policy).summarize(events)
        evidence = {
            k: float(v)
            for k, v in tables["summary"][0].items()
            if isinstance(v, (int, float))
        }
        alerts = sum(
            int(d["occurrences"]) for d in tables.get("diagnostics", ())
        )
        score = alerts / len(events)
        return Signal(
            value=score,
            threshold=0.0,
            active=alerts > 0,
            evidence=evidence,
            priority=score,
            tables=tables if work.depth <= policy.detail_depth else None,
        )

    def download(self, target_path: str) -> None:
        """Persist the method identity. No training data or external model is required."""
        Path(target_path, "algorithm").write_text(
            self.meta().name, encoding="utf-8"
        )

    def load(self, artifact_path: str) -> None:
        """Fail closed on a different deployment marker."""
        if (
            Path(artifact_path, "algorithm").read_text(encoding="utf-8")
            != self.meta().name
        ):
            raise ValueError("Unexpected process artifact")

    def cleanup(self) -> None:
        """The method retains no mutable evidence across executions."""
