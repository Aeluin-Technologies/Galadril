"""Private trial controller for an administrative hearing.

Only the serialized view of an authenticated side crosses the runner boundary.
A filing digest commits to the entire authorized bundle, including attachments.
No model can drive the clock, inspect the schedule or decide service.
"""

import calendar
import re
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class Side(StrEnum):
    """Party identity supplied by the controller, never by a model."""

    CLAIMANT = "claimant"
    CITY = "city"


class Kind(StrEnum):
    """Filing, procedural decision and actual service are distinct events."""

    FILE = "file"
    COMMUNICATE = "communicate"
    DEMAND = "demand"
    REMINDER = "reminder"
    FORECAST = "forecast"
    POSTPONE = "postpone"
    ORDER = "order"
    CLOSE = "close"
    REOPEN = "reopen"
    HEARING = "hearing"
    ISSUE = "issue"
    INFORMATION = "information"


class _Wire(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Act(_Wire):
    """An individual notice or receipt, scoped to a party's visible journal."""

    kind: Kind
    at: AwareDatetime
    text: str = Field(min_length=1, max_length=8192)
    name: str = Field(default="", pattern=r"^[a-z_]{0,48}$")
    side: Side | None = None
    due: AwareDatetime | None = None
    hearing: AwareDatetime | None = None
    possible_at: AwareDatetime | None = None


class Event(Act):
    """Private controller attestation, never inferred from prose or file names.

    FORECAST denotes formal R.611-11-1 information in a case ready for judgment.
    A qualified reminder additionally needs both certified reproduction receipts.
    An unclassified submission cannot establish the absence of a defence brief.
    """

    text: str = Field(
        default="Accusé de réception du dépôt.", min_length=1, max_length=8192
    )
    warnings: bool = False
    brief: bool | None = None
    reproduced: tuple[
        Literal["R613-1.3", "R613-2.3", "R731-3", "R732-1-1"], ...
    ] = ()
    rapporteur_access: str | None = Field(
        default=None, min_length=1, max_length=512
    )
    force_majeure: bool = False
    urgent_decision: bool = False
    unavailable: bool = False
    material: bool = False


class Scenario(_Wire):
    """Fixed service schedule held solely by the simulator."""

    events: tuple[Event, ...] = Field(min_length=1, max_length=512)


class View(_Wire):
    """Cumulative journal, operative calendar and document pins for one side."""

    side: Side
    now: AwareDatetime
    revision: int
    acts: tuple[Act, ...]
    deadlines: dict[str, AwareDatetime]
    documents: dict[str, str]
    forecast: AwareDatetime | None = None
    hearing: AwareDatetime | None = None
    possible_at: AwareDatetime | None = None
    close_at: AwareDatetime | None = None
    closed_at: AwareDatetime | None = None


def _month_later(due: datetime) -> datetime:
    year = due.year + int(due.month == 12)
    month = due.month % 12 + 1
    return due.replace(
        year=year,
        month=month,
        day=min(due.day, calendar.monthrange(year, month)[1]),
    )


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid procedural transition")


class Court:
    """Replay a private chronological prefix, stopping at every deposition."""

    def __init__(self, scenario: Scenario) -> None:
        self._events = scenario.events
        self._now = self._events[0].at
        _check(
            all(
                a.at < b.at
                for a, b in zip(self._events, self._events[1:], strict=False)
            )
        )
        self._next = 0
        self._pending: Event | None = None
        self._journal: dict[Side, list[Act]] = {s: [] for s in Side}
        self._deadlines: dict[Side, dict[str, datetime]] = {s: {} for s in Side}
        self._documents: dict[Side, dict[str, str]] = {s: {} for s in Side}
        self._filings: dict[str, Side] = {}
        self._late: set[str] = set()
        self._served: set[str] = set()
        self._review_required: set[str] = set()
        self._warned: dict[tuple[Side, str], datetime] = {}
        self._windows: dict[tuple[Side, str], datetime] = {}
        self._brief_requests: dict[tuple[Side, str], bool | None] = {}
        self._notices: dict[tuple[Side, str], datetime] = {}
        self._extended: set[tuple[Side, str]] = set()
        self._possible_defence: set[str] = set()
        self._urgent = False
        self._hearing_complete = False
        self._renewal_required = False
        self._forecast: datetime | None = None
        self._hearing: datetime | None = None
        self._possible: datetime | None = None
        self._ordered = False
        self._close: datetime | None = None
        self._closed: datetime | None = None

    @classmethod
    def from_json(cls, text: str) -> "Court":
        """Validate a private schedule before running either cabinet."""
        return cls(Scenario.model_validate_json(text))

    def view(self, side: Side) -> View:
        """Return a detached snapshot without other parties' receipts or future acts."""
        _check(side is Side.CITY or side is Side.CLAIMANT)
        return View(
            side=side,
            now=self._now,
            revision=len(self._journal[side]),
            acts=tuple(self._journal[side]),
            documents=self._documents[side].copy(),
            deadlines=self._deadlines[side].copy(),
            forecast=self._forecast,
            hearing=self._hearing,
            possible_at=self._possible,
            close_at=self._close,
            closed_at=self._closed,
        )

    def advance(self, at: datetime) -> None:
        """Process notices and due closures without skipping an unfilled slot."""
        _check(at.utcoffset() is not None and at >= self._now)
        if self._pending is not None:
            _check(at == self._now)
            return
        while self._next < len(self._events):
            event = self._events[self._next]
            if event.at > at:
                break
            if event.kind == Kind.FILE:
                _check(
                    at == event.at
                    and event.side is not None
                    and bool(event.name)
                )
                _check(event.name not in self._filings)
                self._pending = event
            self._tick(event.at)
            if event.kind != Kind.FILE:
                self._notice(event)
            self._next += 1
        self._tick(at)

    def submit(self, side: Side, name: str, digest: str) -> None:
        """Bind one sealed bundle to the expected filing, without serving it."""
        slot = self._pending
        if slot is None or slot.side is not side or name != slot.name:
            raise ValueError("Unexpected filing")
        _check(re.fullmatch("[0-9a-f]{64}", digest) is not None)
        self._documents[side][name] = digest
        self._filings[name] = side
        key = side, name
        if side == Side.CITY and slot.brief is not False:
            self._possible_defence.add(name)
        if self._brief_requests.get(key) is not True or slot.brief is not False:
            self._deadlines[side].pop(name, None)
            self._warned.pop(key, None)
        if self._closed is not None:
            self._late.add(name)
            if self.must_reopen(
                name, unavailable=slot.unavailable, material=slot.material
            ):
                self._review_required.add(name)
        self._journal[side].append(
            Act(
                at=slot.at, kind=Kind.FILE, text=slot.text, name=name, side=side
            )
        )

        self._pending = None

    def hearing_notice_complete(self) -> bool:
        """Check R.711-2 reproduction attestations separately from calendar replay."""
        return self._hearing is not None and self._hearing_complete

    def facts_admitted(
        self, *, claimant_fact: bool, contradicted: bool
    ) -> bool:
        """R.612-6 applies only to the independently reviewed claimant fact.

        Isolated exhibits do not constitute a defence brief. A late submission
        stays outside the debate until reopening and communication (CE 364637).
        """
        if (
            self._closed is None
            or self._review_required
            or claimant_fact is not True
            or contradicted is not False
        ):
            return False
        if any(
            name not in self._late or name in self._served
            for name in self._possible_defence
        ):
            return False
        return any(
            side == Side.CITY and due < self._closed
            for (side, _), due in self._notices.items()
        )

    def finish_urgent_hearing(
        self, *, represented: bool, oral_observations_completed: bool
    ) -> None:
        """Record actual oral completion or a call with all parties absent."""
        _check(
            self._urgent
            and self._hearing is not None
            and self._now >= self._hearing
            and not self._ordered
            and self._closed is None
            and type(represented) is bool
            and represented is oral_observations_completed
            and not self._review_required
        )
        self._close = self._now
        self._tick(self._now)

    def must_reopen(
        self, name: str, *, unavailable: bool, material: bool
    ) -> bool:
        """Lassus test after independent judicial review, without publishing its inputs."""
        _check(name in self._late and self._closed is not None)
        return unavailable and material

    def _both(self, act: Act) -> None:
        for side in Side:
            self._journal[side].append(act)

    def _tick(self, at: datetime) -> None:
        if (
            self._closed is None
            and self._close is not None
            and at >= self._close
        ):
            self._closed = self._close
            self._both(
                Act(
                    at=self._closed,
                    kind=Kind.CLOSE,
                    text="Clôture effective de l’instruction.",
                )
            )
        self._now = at

    def _notice(self, event: Event) -> None:
        act = Act.model_validate(
            event.model_dump(include=set(Act.model_fields))
        )
        match event.kind:
            case Kind.COMMUNICATE:
                _check(
                    self._closed is None
                    and event.name in self._filings
                    and event.name not in self._served
                )
                depositor = self._filings[event.name]
                recipient = (
                    Side.CITY if depositor == Side.CLAIMANT else Side.CLAIMANT
                )
                self._documents[recipient][event.name] = self._documents[
                    depositor
                ][event.name]
                self._served.add(event.name)
                self._review_required.discard(event.name)
            case Kind.DEMAND | Kind.REMINDER | Kind.ISSUE:
                self._request(event, act)
                return
            case Kind.FORECAST | Kind.POSTPONE:
                self._schedule(event)
            case Kind.ORDER | Kind.HEARING:
                self._set_closure(event)
                if event.kind == Kind.HEARING:
                    details = [act.text]
                    if self._urgent:
                        details.append(
                            "Urgence. Décision expresse du président de la formation de jugement réduisant le délai de convocation à deux jours."
                        )
                    elif event.due is not None:
                        details.append(
                            "L’instruction est close dès émission du présent avis."
                        )
                    elif not self._ordered:
                        details.append(
                            "L’instruction sera close trois jours francs avant l’audience."
                        )
                    if event.rapporteur_access:
                        details.append(
                            f"Accès au sens des conclusions du rapporteur public ou à la dispense ∶ {event.rapporteur_access}."
                        )
                    act = act.model_copy(update={"text": " ".join(details)})
            case Kind.REOPEN:
                _check(self._closed is not None)
                self._review_required.update(self._late - self._served)
                self._closed = self._close = self._possible = None
                self._ordered = False
                self._warned.clear()
                self._renewal_required = True
            case _:
                raise ValueError("Closure must follow a judicial act")
        self._both(act)
        self._tick(event.at)

    def _request(self, event: Event, act: Act) -> None:
        side, due = event.side, event.due
        if due is None or due <= event.at or not event.name:
            raise ValueError("Incomplete request")
        if event.kind == Kind.ISSUE:
            _check(side is None)
            for party in Side:
                self._deadlines[party][event.name] = due
            self._both(act)
            return
        if side is None or self._closed is not None:
            raise ValueError("Invalid addressee or closed inquiry")
        key = side, event.name
        deadlines = self._deadlines[side]
        if event.kind == Kind.REMINDER:
            _check(
                event.name in deadlines
                and deadlines[event.name] < event.at
                and event.brief is not False
            )
            _check(
                key in self._brief_requests
                and self._brief_requests[key] is not False
            )
            _check(
                event.force_majeure == (key in self._notices)
                and key not in self._extended
            )
            self._remind(event, side, due)
        else:
            _check(event.name not in deadlines)
            self._brief_requests[key] = event.brief
        self._windows[key] = due
        deadlines[event.name] = due
        self._journal[side].append(act)

    def _remind(self, event: Event, side: Side, due: datetime) -> None:
        """An ordinary reminder neither forecasts nor qualifies immediate closure."""
        key = side, event.name
        when = event.hearing
        if when is not None:
            _check(
                when > due
                and self._brief_requests[key] is True
                and event.warnings
                and sorted(event.reproduced) == ["R613-1.3", "R613-2.3"]
            )
            other = Side.CITY if side == Side.CLAIMANT else Side.CLAIMANT
            self._journal[other].append(
                Act(
                    kind=Kind.INFORMATION,
                    at=event.at,
                    hearing=when,
                    text=f"Mise en demeure de produire un mémoire avant le {due.isoformat()}. Audience envisagée le {when.isoformat()}. En cas de dépassement de plus d’un mois, clôture possible dès émission de l’ordonnance ou de l’avis d’audience. Cette information ne vaut pas convocation.",
                )
            )
            self._warned[key] = due
        else:
            _check(not event.reproduced)
            self._warned.pop(key, None)
        if self._brief_requests[key] is True:
            self._notices[key] = due
        if event.force_majeure:
            self._extended.add(key)

    def _schedule(self, event: Event) -> None:
        hearing = event.hearing
        if hearing is None or hearing <= event.at:
            raise ValueError("Missing intended hearing")
        if event.kind == Kind.FORECAST:
            _check(
                self._closed is None
                and event.possible_at is not None
                and event.at < event.possible_at < hearing
            )
        else:
            _check(event.possible_at is None)
            previous = self._hearing or self._forecast
            _check(previous is not None and hearing > previous)
            self._hearing = None
            self._urgent = False
            if self._closed is None and not self._ordered:
                self._close = None
        self._forecast = hearing
        self._possible = event.possible_at

    def _check_immediate(self, at: datetime) -> None:
        # CE 494744, points 3 and 4. Filing ahead of time does not shorten a window.
        _check(all(at > due for due in self._windows.values()))
        elapsed = self._possible is not None and at >= self._possible
        overdue = any(at > _month_later(due) for due in self._warned.values())
        _check(elapsed or (overdue and not self._renewal_required))

    def _set_closure(self, event: Event) -> None:
        _check(not self._review_required)
        if event.kind == Kind.HEARING:
            hearing = event.hearing
            minimum = 2 if event.urgent_decision else 7
            if hearing is None or hearing - event.at < timedelta(days=minimum):
                raise ValueError("Insufficient hearing notice")
            if event.urgent_decision:
                _check(event.due is None)
                if not self._ordered:
                    _check(self._closed is None)
                    self._close = None
            elif event.due is not None:
                _check(
                    event.due == event.at
                    and self._closed is None
                    and not self._ordered
                )
                self._check_immediate(event.at)
                self._close = event.at
            elif self._closed is None and not self._ordered:
                self._close = hearing.replace(
                    hour=0, minute=0, second=0, microsecond=0
                ) - timedelta(days=3)
            self._urgent = event.urgent_decision
            self._hearing_complete = bool(
                event.rapporteur_access
                and event.rapporteur_access.strip()
                and sorted(event.reproduced) == ["R731-3", "R732-1-1"]
            )
            self._hearing = hearing
            return
        _check(self._closed is None and not self._ordered)
        if event.due is None or event.due == event.at:
            self._check_immediate(event.at)
            self._close = event.at
        else:
            _check(event.due - event.at >= timedelta(days=15))
            self._close = event.due
        self._ordered = True
