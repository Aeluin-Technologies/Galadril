"""Finite advisory reviews over reauthorized generations and external decisions."""

from hashlib import sha256
from typing import Annotated, Literal, Self

from amarth.intervention import Contract, Digest
from pydantic import ConfigDict, Field, model_validator

type Action = Annotated[str, Field(min_length=3, max_length=256)]
type Outcome = Literal[
    "qualified", "approved", "published", "rejected", "abstained"
]
type Stop = Literal[
    "attempt_limit",
    "depth_limit",
    "propagation_limit",
    "converged",
    "oscillation",
    "duplicate",
]
type Status = Literal["open", "candidate"] | Outcome | Stop


class _Record(Contract):
    model_config = ConfigDict(strict=True)


class Budget(_Record):
    """Bound all proposals, approved lineage depth and cumulative scheduled actions."""

    attempts: int = Field(ge=1, le=64)
    depth: int = Field(ge=1, le=64)
    propagation: int = Field(ge=1, le=16384)


class Generation(_Record):
    """Commit to the GOL recipe, certificate bytes and full requalification scope."""

    specification: Digest
    certificate: Digest
    actions: tuple[Action, ...] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def unique(self) -> Self:
        """Reject ambiguous action rosters."""
        if len(set(self.actions)) != len(self.actions):
            raise ValueError("Repeated action")
        return self


class Candidate(_Record):
    """Bind the proposed replacement and its evidence to a review parent."""

    parent: Digest
    proposed: Generation
    evidence: Digest
    change: Literal["parametric", "structural", "withdrawal"]


class Decision(_Record):
    """Record an independently verified external receipt. Never confer permission."""

    kind: Outcome
    predecessor: Digest
    receipt: Digest
    qualified_actions: tuple[Action, ...] = Field(default=(), max_length=256)


type Event = Candidate | Decision

_ALLOWED: dict[Outcome, tuple[Status, ...]] = {
    "qualified": ("candidate",),
    "approved": ("qualified",),
    "published": ("approved",),
    "rejected": ("candidate", "qualified"),
    "abstained": ("open", "candidate", "qualified", "approved", "rejected"),
}


class _Replay:
    def __init__(self, baseline: Generation, budget: Budget) -> None:
        self.budget = budget
        self.lineage = [baseline]
        self.attempted: set[str] = set()
        self.receipts: set[str] = set()
        self.pending = baseline
        self.cost = 0
        self.status: Status = "open"
        self.commitment = sha256(
            b"amarth.review.v1\0"
            + budget.model_dump_json().encode()
            + b"\0"
            + baseline.model_dump_json().encode()
        ).hexdigest()

    def apply(self, event: Event) -> None:
        if isinstance(event, Candidate):
            self.status = self._propose(event)
        else:
            self.status = self._decide(event)
        self.commitment = sha256(
            bytes.fromhex(self.commitment) + event.model_dump_json().encode()
        ).hexdigest()

    def _propose(self, event: Candidate) -> Status:
        head = self.lineage[-1].specification
        if (
            self.status not in ("open", "approved", "rejected")
            or event.parent != head
        ):
            raise ValueError("Invalid proposal predecessor")
        key = event.proposed.specification
        if key == head:
            return "converged"
        if any(previous.specification == key for previous in self.lineage):
            return "oscillation"
        if key in self.attempted:
            return "duplicate"
        if len(self.attempted) >= self.budget.attempts:
            return "attempt_limit"
        if len(self.lineage) > self.budget.depth:
            return "depth_limit"
        self.cost += len(event.proposed.actions)
        if self.cost > self.budget.propagation:
            return "propagation_limit"
        self.attempted.add(key)
        self.pending = event.proposed
        return "candidate"

    def _decide(self, event: Decision) -> Status:
        if (
            self.status not in _ALLOWED[event.kind]
            or event.predecessor != self.commitment
            or event.receipt in self.receipts
        ):
            raise ValueError("Out-of-order or stale review receipt")
        expected = self.pending.actions if event.kind == "qualified" else ()
        if event.qualified_actions != expected:
            raise ValueError("Incomplete or unexpected qualification roster")
        self.receipts.add(event.receipt)
        if event.kind == "approved":
            self.lineage.append(self.pending)
        if (
            event.kind == "rejected"
            and len(self.attempted) >= self.budget.attempts
        ):
            return "attempt_limit"
        return event.kind


class Cycle(_Record):
    """Replay a linear review. The host must authenticate the complete history.

    An approval advances only the private review head. A published event
    attests to an already completed external publication and closes the cycle.
    """

    baseline: Generation
    budget: Budget
    events: tuple[Event, ...] = Field(default=(), max_length=193)

    def _replay(self) -> _Replay:
        state = _Replay(self.baseline, self.budget)
        for event in self.events:
            state.apply(event)
        return state

    @model_validator(mode="after")
    def validate_history(self) -> Self:
        """Reject malformed or continued terminal histories on every read."""
        self._replay()
        return self

    @property
    def head(self) -> Generation:
        """Return the last approved private generation, or the autonomous one."""
        return self._replay().lineage[-1]

    @property
    def status(self) -> Status:
        """Return the current phase or reason to stop."""
        return self._replay().status

    @property
    def commitment(self) -> str:
        """Bind the next review receipt to the exact preceding branch."""
        return self._replay().commitment

    def append(self, event: Event) -> Self:
        """Return a checked immutable successor without touching the parent."""
        return type(self)(
            baseline=self.baseline,
            budget=self.budget,
            events=(*self.events, event),
        )
