"""Private ordinary-track simulator for targeted post-closure production.

No legal conclusions, sealed assessment or hidden schedule enter a party view.
The base controller owns general closure, ordinary service and late filings.
This overlay keeps the limited channel separate throughout its lifetime.
"""

import re
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from valdorne_court import Act, Court, Event, Kind, Scenario, Side, View


class Route(StrEnum):
    """Controller-selected procedural authority for a notice or bundle."""

    ORDINARY = "ordinary"
    AUTHORITY = "authority"
    LIMITED = "limited"
    COMMENTS = "comments"


class Event31(Event):
    """Private event. The route is not a field in a served Act."""

    route: Route = Route.ORDINARY


class _Frozen(BaseModel):
    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )


class Scenario31(_Frozen):
    """A distinct schedule with its own pre-execution commitment."""

    events: tuple[Event31, ...] = Field(min_length=1, max_length=512)


class IncidentStatus(_Frozen):
    """One party's visible scope and receipts, without adjudicating sufficiency."""

    side: Side
    revision: int
    scope: Literal["open", "closed", "limited"]
    limited_to: str | None
    renewed_notice: bool
    reply_until: AwareDatetime | None
    authority_receipt: bool


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid incident transition")


def _special(event: Event31) -> bool:
    return event.route in (Route.LIMITED, Route.COMMENTS)


def _act(event: Event31) -> Act:
    return Act.model_validate(event.model_dump(include=set(Act.model_fields)))


def _immediate(event: Event31) -> bool:
    return (event.kind == Kind.ORDER and event.due in (None, event.at)) or (
        event.kind == Kind.HEARING and event.due == event.at
    )


class IncidentCourt:
    """Trusted wrapper for a single limited inquiry within an ordinary case."""

    def __init__(self, scenario: Scenario31) -> None:
        self._events = scenario.events
        _check(
            all(
                a.at < b.at
                for a, b in zip(self._events, self._events[1:], strict=False)
            )
        )
        self._ordinary = Court(
            Scenario(events=tuple(e for e in self._events if not _special(e)))
        )
        self._next = 0
        self._pending: Event31 | None = None
        self._last_order: datetime | None = None
        self._reopened: datetime | None = None
        self._notice: datetime | None = None
        self._windows: dict[tuple[Side, str], datetime] = {}
        self._extra: dict[Side, list[Act]] = {s: [] for s in Side}
        self._documents: dict[Side, dict[str, str]] = {s: {} for s in Side}
        self._due: dict[Side, dict[str, datetime]] = {s: {} for s in Side}

    @classmethod
    def from_json(cls, text: str) -> "IncidentCourt":
        """Load a verified controller-only scenario."""
        return cls(Scenario31.model_validate_json(text))

    def view(self, side: Side) -> View:
        """Merge that party's limited channel into its ordinary journal."""
        normal = self._ordinary.view(side)
        acts = tuple(
            sorted((*normal.acts, *self._extra[side]), key=lambda a: a.at)
        )
        return normal.model_copy(
            update={
                "acts": acts,
                "revision": len(acts),
                "documents": normal.documents | self._documents[side],
                "deadlines": normal.deadlines | self._due[side],
            }
        )

    def status(self, side: Side) -> IncidentStatus:
        """Report a limited reopening only to parties already notified of it."""
        view = self.view(side)
        limited = view.closed_at is not None and any(
            a.at >= view.closed_at and a.name == Route.LIMITED.value
            for a in self._extra[side]
        )
        return IncidentStatus(
            side=side,
            revision=view.revision,
            scope="open"
            if view.closed_at is None
            else "limited"
            if limited
            else "closed",
            limited_to=Route.LIMITED.value if limited else None,
            renewed_notice=self._reopened is not None
            and self._notice is not None
            and self._notice > self._reopened,
            reply_until=view.deadlines.get(Route.COMMENTS.value),
            authority_receipt=Route.AUTHORITY.value in view.documents,
        )

    def hearing_notice_complete(self) -> bool:
        """Separate validity of the final warning from simulation timing."""
        return self._ordinary.hearing_notice_complete()

    def facts_admitted(
        self, *, claimant_fact: bool, contradicted: bool
    ) -> bool:
        """Reserve factual default for general closure after incidental proceedings."""
        if any(self.status(side).scope != "closed" for side in Side):
            return False
        return self._ordinary.facts_admitted(
            claimant_fact=claimant_fact, contradicted=contradicted
        )

    def finish_urgent_hearing(
        self, *, represented: bool, oral_observations_completed: bool
    ) -> None:
        """Finish a reduced-notice hearing on the controller's actual call."""
        self._ordinary.finish_urgent_hearing(
            represented=represented,
            oral_observations_completed=oral_observations_completed,
        )

    def must_reopen(
        self, name: str, *, unavailable: bool, material: bool
    ) -> bool:
        """Apply Lassus only to an unsolicited late production."""
        return self._ordinary.must_reopen(
            name, unavailable=unavailable, material=material
        )

    def advance(self, at: datetime) -> None:
        """Stop on each sealed filing slot and require a matching submission."""
        now = self._ordinary.view(Side.CITY).now
        _check(at.utcoffset() is not None and at >= now)
        if self._pending is not None:
            _check(at == now)
            return
        while self._next < len(self._events):
            event = self._events[self._next]
            if event.at > at:
                break
            if event.kind == Kind.FILE:
                _check(at == event.at)
            self._transition(event)
            if event.kind == Kind.FILE:
                self._pending = event
            self._next += 1
        self._ordinary.advance(at)

    def submit(self, side: Side, name: str, digest: str) -> None:
        """Receive a bundle under its own preassigned route only."""
        event = self._pending
        if event is None or side is not event.side or name != event.name:
            raise ValueError("Unexpected incident filing")
        if _special(event):
            _check(re.fullmatch("[0-9a-f]{64}", digest) is not None)
            self._documents[side][name] = digest
            del self._due[side][name]
            self._extra[side].append(_act(event))
        else:
            self._ordinary.submit(side, name, digest)
        self._pending = None

    def _transition(self, event: Event31) -> None:
        if event.route == Route.ORDINARY:
            _check(
                event.name
                not in {r.value for r in Route if r != Route.ORDINARY}
            )
        else:
            _check(event.name == event.route.value)
            _check(event.kind in (Kind.DEMAND, Kind.FILE, Kind.COMMUNICATE))
        if _special(event):
            self._ordinary.advance(event.at)
            self._limited(event)
            return
        if event.route == Route.AUTHORITY:
            self._regularization(event)
        if _immediate(event):
            # Court checks the two independent legal routes and ordinary windows.
            # Only a renewed closure needs a fresh forecast from this overlay.
            if self._reopened is not None:
                _check(self._notice is not None and event.at >= self._notice)
            _check(all(event.at > due for due in self._windows.values()))
        if event.kind == Kind.REOPEN:
            _check(all(not due for due in self._due.values()))
            _check(self._documents[Side.CLAIMANT] == self._documents[Side.CITY])
        self._ordinary.advance(event.at)
        if event.kind == Kind.FORECAST:
            self._notice = event.possible_at
        elif event.kind == Kind.POSTPONE:
            self._notice = None
        elif event.kind == Kind.ORDER:
            self._last_order = event.at
        elif event.kind == Kind.REOPEN:
            self._notice = None
            self._last_order = None
            self._reopened = event.at

    def _regularization(self, event: Event31) -> None:
        if event.kind == Kind.COMMUNICATE:
            return
        _check(event.side is Side.CLAIMANT)
        if event.kind == Kind.DEMAND:
            _check(
                event.due is not None
                and event.due - event.at >= timedelta(days=15)
            )
        else:
            _check(event.name in self._ordinary.view(Side.CLAIMANT).deadlines)

    def _limited(self, event: Event31) -> None:
        _check(
            self._last_order is not None
            and self._ordinary.view(Side.CITY).closed_at is not None
        )
        response = event.route == Route.COMMENTS
        sender = Side.CLAIMANT if response else Side.CITY
        recipient = Side.CITY if response else Side.CLAIMANT
        name = event.name
        if event.kind == Kind.COMMUNICATE:
            _check(
                name in self._documents[sender]
                and name not in self._documents[recipient]
            )
            self._documents[recipient][name] = self._documents[sender][name]
            for party in Side:
                self._extra[party].append(_act(event))
            return
        _check(event.side is sender and name not in self._documents[sender])
        if event.kind == Kind.DEMAND:
            if (
                event.due is None
                or event.due <= event.at
                or name in self._due[sender]
            ):
                raise ValueError("Invalid scoped response window")
            _check(
                not response or Route.LIMITED.value in self._documents[sender]
            )
            self._due[sender][name] = event.due
            self._windows[sender, name] = event.due
            self._extra[sender].append(_act(event))
        else:
            _check(
                name in self._due[sender]
                and event.at <= self._due[sender][name]
            )
