"""Append one attestable event to an authenticated optimization lineage.

The caller supplies the authorized parent and trusted occurrence time. No
request can replace the policy, assert its own provenance or trigger execution.
"""

from hashlib import sha256
from json import dumps
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue, StrictInt, TypeAdapter, field_validator

from amarth.decision import bind_method, evaluate
from amarth.decision_contract import (
    DecisionMethod,
    DecisionProtocol,
    Evaluation,
    Forecast,
    MethodContract,
    Observation,
    Revision,
)
from amarth.intervention import Contract, Digest, Name, Scalar
from amarth.learning.forecasts import feasible, forecasts
from amarth.learning.proposal import warm_start
from amarth.optimization_contract import Problem, Search
from amarth.scenario_contract import Result

type Instant = Annotated[StrictInt, Field(gt=0, le=2**53 - 1)]
type Phase = Literal[
    "registered", "approved", "executed", "learning", "frozen", "evaluated"
]


class Study(Contract):
    """Reference an admitted, non-invalidated hypothesis without copying its records."""

    entity: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
    run: Digest
    graph: Name
    digest: Digest


class Registration(Contract):
    """Preregister an outcome and its estimand before accepting observations."""

    kind: Literal["register"]
    protocol: DecisionProtocol
    study: Study | None = None


class Choice(Contract):
    """Record the selected feasible alternative, which may differ from the recommendation."""

    candidate: Name
    reason: Annotated[str, Field(min_length=1, max_length=256)]


class Approval(Choice):
    """This records an external decision, never an authorization."""

    kind: Literal["approve"]


class Delivery(Contract):
    """The reported implementation fraction is independent of approval."""

    fraction: Annotated[Scalar, Field(gt=0, le=1)]
    receipt: Annotated[str, Field(min_length=1, max_length=128)]


class Execution(Delivery):
    """Link to the recorded execution without actuating any resource."""

    kind: Literal["execute"]


class Batch(Contract):
    """Only Gateway can add a verified raw object digest to the resolved batch."""

    kind: Literal["observe"]
    rows: Annotated[tuple[Observation, ...], Field(min_length=1, max_length=64)]
    sha256: Digest | None = None

    @field_validator("rows")
    @classmethod
    def reject_derived_flags(
        cls, rows: tuple[Observation, ...]
    ) -> tuple[Observation, ...]:
        """Lateness is computed at admission and cannot be self-reported."""
        if any("late" in row.model_fields_set for row in rows):
            raise ValueError("Unexpected timeliness assertion")
        return rows


class Freeze(Contract):
    """Commit a learned revision before the one independent evaluation batch."""

    kind: Literal["freeze"]


type Action = Registration | Approval | Execution | Batch | Freeze


class Command(Contract):
    """Versioned command, parsed as a flat transport record by the adapter."""

    version: Annotated[StrictInt, Field(ge=1, le=1)]
    action: Annotated[Action, Field(discriminator="kind")]


class Entry(Contract):
    """Pointer to an existing signed parent, with a commitment to this change."""

    kind: Literal["register", "approve", "execute", "observe", "freeze"]
    run: Digest
    request_id: UUID
    at_ms: Instant
    count: Annotated[StrictInt, Field(ge=0, le=64)]
    source: Literal["control", "attested", "raw"]
    digest: Digest


class Memory(Contract):
    """A bounded decision branch embedded in the signed GOL partition event."""

    version: Literal[1] = 1
    origin: Digest
    proof: Digest
    phase: Phase
    protocol: DecisionProtocol
    method: MethodContract
    study: Study | None = None
    approved: Choice | None = None
    execution: Delivery | None = None
    history: Annotated[tuple[Entry, ...], Field(min_length=1, max_length=32)]
    sequence: Annotated[StrictInt, Field(ge=1, le=32)]
    samples: Annotated[tuple[Observation, ...], Field(max_length=128)] = ()
    forecasts: Annotated[tuple[Forecast, ...], Field(max_length=520)]
    learning: Evaluation | None = None
    evaluation: Evaluation | None = None
    revision: Revision | None = None
    proposal: Problem | None = None
    tables: dict[str, list[dict[str, JsonValue]]] = Field(default_factory=dict)


def _entry(action: Action, parent: str, request_id: str, at_ms: int) -> Entry:
    content = dumps(
        action.model_dump(mode="json"),
        sort_keys=True,
        allow_nan=False,
        separators=(",", ":"),
    )
    batch = action if isinstance(action, Batch) else None
    return Entry(
        run=parent,
        request_id=UUID(request_id),
        at_ms=at_ms,
        kind=action.kind,
        count=len(batch.rows) if batch else 0,
        source="control"
        if batch is None
        else "raw"
        if batch.sha256
        else "attested",
        digest=batch.sha256
        if batch and batch.sha256
        else sha256(content.encode()).hexdigest(),
    )


def _next(
    memory: Memory, entry: Entry, phase: Phase, **fields: object
) -> Memory:
    return Memory.model_validate(
        {
            **dict(memory),
            **fields,
            "phase": phase,
            "history": (*memory.history, entry),
            "sequence": memory.sequence + 1,
        }
    )


def _admit(
    memory: Memory, entry: Entry, batch: Batch
) -> tuple[Observation, ...]:
    """Bind new independent units to exactly one window and one spatial coordinate."""
    protocol = memory.protocol
    start = next(
        e.at_ms
        for e in reversed(memory.history)
        if e.kind in ("execute", "freeze")
    )
    cutoff = start + protocol.horizon_ms
    seen = {row.unit for row in memory.samples}
    incoming: list[Observation] = []
    for row in batch.rows:
        if (
            row.unit in seen
            or row.node not in protocol.nodes
            or not start
            < row.at_ms
            <= min(entry.at_ms, cutoff + protocol.grace_ms)
        ):
            raise ValueError("Ineligible decision observation")
        seen.add(row.unit)
        incoming.append(row.model_copy(update={"late": row.at_ms > cutoff}))
    if len(seen) > 128:
        raise ValueError("Observation quota exhausted")
    return tuple(incoming)


def _observe(
    result: Result,
    search: Search,
    memory: Memory,
    entry: Entry,
    batch: Batch,
    extensions: tuple[DecisionMethod, ...],
) -> Memory:
    choice = memory.approved
    execution = memory.execution
    if (
        not choice
        or not execution
        or memory.phase not in ("executed", "learning", "frozen")
    ):
        raise ValueError("Observation without eligible execution")
    rows = _admit(memory, entry, batch)
    samples = (*memory.samples, *rows)
    validation = memory.revision is not None
    evaluation = evaluate(
        memory.protocol,
        tuple(
            f
            for f in memory.forecasts
            if f.candidate in ("reference", choice.candidate)
        ),
        choice.candidate,
        execution.fraction,
        rows if validation else samples,
        memory.revision,
        extensions,
    )
    if evaluation.method != memory.method or evaluation.stage != (
        "validation" if validation else "learning"
    ):
        raise ValueError("Scientific method changed")
    metrics = [
        p.model_dump(mode="json", exclude={"calibration"})
        for p in evaluation.predictions
    ]
    proposal = None
    if memory.revision and evaluation.review == "improved":
        proposal = warm_start(result, search, choice.candidate, memory.revision)
    return _next(
        memory,
        entry,
        "evaluated" if validation else "learning",
        evaluation=evaluation,
        samples=samples,
        proposal=proposal,
        tables={"decision_metrics": metrics} if metrics else {},
    )


def advance(
    result: Result,
    previous: object,
    event: object,
    *,
    parent: str,
    request_id: str,
    at_ms: int,
    extensions: tuple[DecisionMethod, ...] = (),
) -> Memory:
    """Apply one observation or external attestation to a verified parent.

    Reject revision drift, invalid order, repeated units and reuse of the
    holdout. Forks keep their own parent pointers and never overwrite a run.
    """
    fields = TypeAdapter(dict[str, JsonValue]).validate_python(event)
    command = Command.model_validate(
        {"version": fields.pop("version", None), "action": fields}
    )
    action = command.action
    entry = _entry(action, parent, request_id, at_ms)
    search = result.optimization
    if not search or not result.plan.optimization or not entry.request_id.int:
        raise ValueError("Missing decision origin")
    if previous is None and isinstance(action, Registration):
        protocol = action.protocol
        return Memory(
            origin=parent,
            proof=search.proof,
            phase="registered",
            study=action.study,
            protocol=protocol,
            method=bind_method(protocol, extensions).contract,
            history=(entry,),
            sequence=1,
            forecasts=forecasts(result.plan, search, protocol),
        )
    memory = Memory.model_validate(previous)
    if (
        memory.proof != search.proof
        or memory.method != bind_method(memory.protocol, extensions).contract
        or memory.history[-1].at_ms >= at_ms
        or memory.sequence != len(memory.history)
        or any(
            e.request_id == entry.request_id or e.run == parent
            for e in memory.history
        )
    ):
        raise ValueError("Invalid decision lineage")
    if isinstance(action, Approval) and memory.phase == "registered":
        if not action.reason.strip() or not any(
            c.id == action.candidate for c in feasible(search)
        ):
            raise ValueError("Ineligible decision")
        return _next(
            memory,
            entry,
            "approved",
            approved=Choice(candidate=action.candidate, reason=action.reason),
        )
    if (
        isinstance(action, Execution)
        and memory.phase == "approved"
        and action.receipt.strip()
    ):
        return _next(
            memory,
            entry,
            "executed",
            execution=Delivery(
                fraction=action.fraction, receipt=action.receipt
            ),
        )
    if isinstance(action, Batch):
        return _observe(result, search, memory, entry, action, extensions)
    if isinstance(action, Freeze) and memory.phase == "learning":
        training = memory.evaluation
        if (
            training
            and training.status == "estimated"
            and training.proposal
            and len(memory.samples) < 128
        ):
            return _next(
                memory,
                entry,
                "frozen",
                learning=training,
                revision=training.proposal,
                evaluation=None,
                tables={},
            )
    raise ValueError("Invalid decision transition")
