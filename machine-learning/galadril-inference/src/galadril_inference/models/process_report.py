"""Aggregate projected events and object-relative traces at their respective grains."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field

from galadril_inference.partition.contracts import ResultRow, Tables

from .process_events import Event
from .process_metrics import Diagnostics, resources, totals
from .process_policy import Policy, integer
from .process_traces import Budget, Step, Trace, reconstruct


@dataclass(slots=True)
class Links:
    """One deterministic witness per relation with exact object-relative counts."""

    rows: dict[tuple[str, str], ResultRow] = field(default_factory=dict)

    def add(
        self,
        source: str,
        target: str,
        before: Event,
        after: Event,
        gap: bool = False,
    ) -> None:
        """Observe one directed transition or one canonically oriented pair."""
        if (source, target) not in self.rows and len(self.rows) >= 512:
            raise ValueError("Too many process links for a complete report")
        row = self.rows.setdefault(
            (source, target),
            dict(
                source=source,
                target=target,
                example=before.key,
                successor=after.key,
                count=0,
            ),
        )
        row["count"] = integer(row["count"]) + 1
        if gap:
            row["gap_ms"] = integer(
                integer(row.get("gap_ms", 0)) + after.start - before.end
            )

    def export(self) -> tuple[ResultRow, ...]:
        """Maintain stable output independent of input row ordering."""
        return tuple(self.rows[k] for k in sorted(self.rows))


def _bindings(events: list[Event]) -> tuple[ResultRow, ...]:
    """Describe typed, qualified links at event-object grain without flattening costs."""
    rows: dict[tuple[str, str, str], ResultRow] = {}
    types: dict[str, str] = {}
    for event in events:
        if not event.types and not event.qualifiers:
            continue
        for i, identity in enumerate(event.objects):
            kind = event.types[i] if event.types else ""
            role = event.qualifiers[i] if event.qualifiers else ""
            if types.setdefault(identity, kind) != kind:
                raise ValueError("An object cannot change type")
            key = (event.activity, kind, role)
            if key not in rows:
                if len(rows) >= 512:
                    raise ValueError("Too many distinct participation roles")
                rows[key] = dict(
                    activity=event.activity,
                    count=0,
                    example=event.key,
                    participant=identity,
                )
                if kind:
                    rows[key]["object_type"] = kind
                if role:
                    rows[key]["qualifier"] = role
            rows[key]["count"] = integer(rows[key]["count"]) + 1
    return tuple(rows[key] for key in sorted(rows))


@dataclass(slots=True)
class Profile:
    """Activity, state and variant evidence for one admitted population."""

    policy: Policy
    diagnostics: Diagnostics = field(default_factory=Diagnostics)
    repeats: Counter[str] = field(default_factory=Counter)
    ambiguous: int = 0
    overlaps: int = 0
    edges: Links = field(default_factory=Links)
    parallel: Links = field(default_factory=Links)
    states: Links = field(default_factory=Links)
    variants: dict[str, ResultRow] = field(default_factory=dict)

    def _record_step(self, step: Step, identity: str) -> None:
        current = step.event
        if step.repeat:
            self.repeats[current.activity] += 1
            if self.policy.no_rework:
                self.diagnostics.violation(
                    "rework", current.activity, current.key
                )
        self.ambiguous += len(step.tied)
        self.overlaps += len(step.concurrent)
        for other in step.concurrent:
            a, b = sorted((current, other), key=lambda e: (e.activity, e.key))
            self.parallel.add(a.activity, b.activity, a, b)
        for previous in step.follows:
            arc = (previous.activity, current.activity)
            self.edges.add(
                *arc, previous, current, "start_ms" in self.policy.roles
            )
            source_state = previous.state_of(identity)
            target_state = current.state_of(identity)
            if source_state is not None and target_state is not None:
                self.states.add(source_state, target_state, previous, current)
            if self.policy.expected and arc not in self.policy.expected:
                self.diagnostics.violation(
                    "unexpected_transition", current.activity, current.key
                )

    def record(self, identity: str, trace: Trace) -> None:
        """Evaluate requirements independently on each observed object trace."""
        if trace.variant not in self.variants and len(self.variants) >= 512:
            raise ValueError("Too many variants for a complete report")
        row = self.variants.setdefault(
            trace.variant,
            dict(
                variant=trace.variant,
                path=trace.path,
                example=identity,
                objects=0,
            ),
        )
        row["objects"] = integer(row["objects"]) + 1
        if "start_ms" in self.policy.roles:
            row["duration_ms"] = integer(
                integer(row.get("duration_ms", 0)) + trace.duration
            )
        observed = set[str]()
        for step in trace.steps:
            self._record_step(step, identity)
            observed.add(step.event.activity)
        for required in self.policy.required:
            if required not in observed:
                self.diagnostics.violation(
                    "missing_activity", required, identity
                )

    def activity(self, activity: str, batch: list[Event]) -> ResultRow:
        """A joint event counts once, while rework is per participating object."""
        row = totals(batch, self.policy)
        row.update(
            activity=activity,
            objects=len({obj for event in batch for obj in event.objects}),
            repeats=self.repeats[activity],
            synchronizations=sum(len(e.objects) > 1 for e in batch),
            example=batch[0].key,
        )
        return row

    def summarize(self, events: list[Event]) -> Tables:
        """Do not combine independent slices or infer unobserved temporal metrics."""
        by_object: dict[str, list[Event]] = defaultdict(list)
        by_activity: dict[str, list[Event]] = defaultdict(list)
        for event in events:
            by_activity[event.activity].append(event)
            for identity in event.objects:
                by_object[identity].append(event)
        budget = Budget()
        for identity, batch in sorted(by_object.items()):
            self.record(identity, reconstruct(batch, budget))
        allocations = resources(events, self.policy, self.diagnostics)
        summary = totals(events, self.policy)
        summary.update(
            objects=len(by_object),
            variants=len(self.variants),
            repeats=self.repeats.total(),
            synchronizations=sum(len(e.objects) > 1 for e in events),
            violations=self.diagnostics.violations,
            ambiguous_pairs=self.ambiguous,
            parallel_pairs=self.overlaps,
        )
        if self.policy.window:
            start, end = self.policy.window
            summary["throughput_per_hour"] = (
                len(events) * 3600000 / (end - start)
            )
        rows: Tables = {
            "summary": (summary,),
            "bindings": _bindings(events),
            "activities": tuple(
                self.activity(name, batch)
                for name, batch in sorted(by_activity.items())
            ),
            "variants": tuple(self.variants[k] for k in sorted(self.variants)),
            "edges": self.edges.export(),
            "parallel": self.parallel.export(),
            "states": self.states.export(),
            "resources": allocations,
            "diagnostics": tuple(
                self.diagnostics.rows[k] for k in sorted(self.diagnostics.rows)
            ),
        }
        return {key: table for key, table in rows.items() if table}
