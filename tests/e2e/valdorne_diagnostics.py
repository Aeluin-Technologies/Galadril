"""Private operator diagnostics. These records are never supplied to an agent."""

from dataclasses import dataclass
from enum import StrEnum


class Stage(StrEnum):
    """First unconfirmed boundary, or the explicitly observed reason for stopping."""

    SETUP = "setup"
    RESERVATION = "reservation_refused"
    GENERATION_TIMEOUT = "generation_timeout"
    PHASE_TIMEOUT = "phase_timeout"
    GENERATION = "generation"
    VALIDATION = "validation"
    PERSISTENCE = "persistence"
    PROJECTION = "projection"
    COMPILATION = "compilation"
    REOPEN = "reopen"
    TECHNICAL = "reopened"


@dataclass(frozen=True, slots=True)
class Attempt:
    """Only explicit completion events advance a stage. Never infer a timeout from elapsed time."""

    indexed: bool = False
    received: bool = False
    validated: bool = False
    stored: bool = False
    projected: bool = False
    rendered: bool = False
    reread: bool = False
    refused: bool = False
    generation_timeout: bool = False
    deadline: bool = False

    def stage(self) -> Stage:
        """Reject conflicting evidence, even when a PDF is present."""
        steps = (
            (self.indexed, Stage.SETUP),
            (self.received, Stage.GENERATION),
            (self.validated, Stage.VALIDATION),
            (self.stored, Stage.PERSISTENCE),
            (self.projected, Stage.PROJECTION),
            (self.rendered, Stage.COMPILATION),
            (self.reread, Stage.REOPEN),
        )
        stops = (
            (self.refused, Stage.RESERVATION),
            (self.generation_timeout, Stage.GENERATION_TIMEOUT),
            (self.deadline, Stage.PHASE_TIMEOUT),
        )
        if any(type(value) is not bool for value, _ in steps + stops):
            raise ValueError("Invalid execution signal")
        if any(
            not a and b
            for (a, _), (b, _) in zip(steps, steps[1:], strict=False)
        ):
            raise ValueError("Out-of-order completion")
        halted = [stage for active, stage in stops if active]
        if (
            len(halted) > 1
            or (halted and self.reread)
            or (
                (self.refused or self.generation_timeout)
                and (not self.indexed or self.received)
            )
        ):
            raise ValueError("Contradictory terminal signals")
        if halted:
            return halted[0]
        return next((step for done, step in steps if not done), Stage.TECHNICAL)


class Issue(StrEnum):
    """Independent diagnostics, not assertions about which guard failed first."""

    DELIVERY = "missing_document_receipt"
    INVENTORY = "invalid_selection"
    AUTHORITY = "missing_version_receipt"


@dataclass(frozen=True, slots=True, repr=False)
class Review:
    """A reference, a catalog entry and a receipt have separate evidentiary value."""

    own: frozenset[str]
    referenced: frozenset[str]
    retained: tuple[str, ...]
    omitted: tuple[str, ...]
    observed: frozenset[str]
    proposed: frozenset[str]
    versions: frozenset[str]

    def missing(self) -> frozenset[str]:
        """Every decision, including an exclusion, requires a delivered original."""
        return (self.own | self.referenced).union(
            self.retained, self.omitted
        ) - self.observed

    def issues(self) -> tuple[Issue, ...]:
        """Retain secondary issues without treating version checks as legal review."""
        result: list[Issue] = []
        if self.missing():
            result.append(Issue.DELIVERY)
        decisions = self.retained + self.omitted
        if len(decisions) != len(self.own) or frozenset(decisions) != self.own:
            result.append(Issue.INVENTORY)
        if self.proposed - self.versions:
            result.append(Issue.AUTHORITY)
        return tuple(result)
