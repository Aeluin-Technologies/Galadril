"""Append-only projections of one party's court notices into law.core 0.8.

Only the trusted controller may advance a journal from a freshly scoped View.
Exported mutation plans are for inspection. Gateway never imports these plans.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable
from datetime import datetime
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import BaseModel, ConfigDict, JsonValue
from valdorne_court import Act, Kind, Side, View

if TYPE_CHECKING:
    from business_persistence import OpenCase
    from galadril_plugin_sdk.instances import Instance
    from official_applications import ApplicationSession


class _Frozen(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )


class TimelineEntry(_Frozen):
    """Fields for a TimelineEntry received or submitted by this party."""

    kind: Literal["filing", "decision", "notification"]
    occurred_on: str
    description: str
    receipt_on: str | None


class DeadlineReview(_Frozen):
    """Instruction-specific review. The version pins the notice, not a statute."""

    trigger_date: str
    rule_id: str
    rule_version: str
    assumptions: str
    candidate_date: str | None


class Change(_Frozen):
    """Before and after values for a single visible procedural attribute."""

    key: str
    before: str | None
    after: str | None


class Delta(_Frozen):
    """One visible revision. A deadline targets the timeline entry of this revision."""

    side: Side
    revision: int
    act: Act
    timeline: TimelineEntry
    deadlines: tuple[DeadlineReview, ...] = ()
    changes: tuple[Change, ...] = ()


class Snapshot(_Frozen):
    """Uncommitted mutation plan. No fake instance IDs, grants or definition pins."""

    side: Side
    revision: int
    entries: tuple[Delta, ...]
    status: Literal["projection"] = "projection"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _attributes(view: View | None) -> dict[str, str | None]:
    if view is None:
        return {}
    return {
        "forecast": _iso(view.forecast),
        "hearing": _iso(view.hearing),
        "possible_at": _iso(view.possible_at),
        "close_at": _iso(view.close_at),
        "closed_at": _iso(view.closed_at),
        **{f"deadline/{k}": _iso(v) for k, v in view.deadlines.items()},
        **{f"document/{k}": v for k, v in view.documents.items()},
    }


def _changes(previous: View | None, view: View) -> tuple[Change, ...]:
    old, new = _attributes(previous), _attributes(view)
    if previous and not previous.documents.items() <= view.documents.items():
        raise ValueError("A communicated production was removed or replaced")
    return tuple(
        Change(key=key, before=old.get(key), after=new.get(key))
        for key in sorted(old.keys() | new.keys())
        if old.get(key) != new.get(key)
    )


def _review(change: Change, act: Act, revision: int) -> DeadlineReview:
    name = change.key.removeprefix("deadline/")
    if name != act.name or change.after != _iso(act.due):
        raise ValueError("Deadline not traceable to this act")
    if change.after is None:
        if act.kind != Kind.FILE:
            raise ValueError("Missing completion act")
        reason = "Production enregistrée. Échéance antérieure"
    elif change.before is not None:
        reason = f"Échéance du {change.after} remplaçant celle du"
    else:
        reason = "Échéance communiquée"
    return DeadlineReview(
        trigger_date=act.at.date().isoformat(),
        rule_id=name,
        rule_version=str(revision),
        assumptions=f"{reason} {change.before or change.after}. {act.text}",
        candidate_date=change.after[:10] if change.after else None,
    )


def _delta(
    side: Side, revision: int, act: Act, changes: tuple[Change, ...]
) -> Delta:
    if act.kind in (Kind.DEMAND, Kind.REMINDER, Kind.FILE) and act.side != side:
        raise ValueError("This act was not addressed to this party")
    for change in changes:
        if change.key.startswith("document/") and (
            act.kind not in (Kind.COMMUNICATE, Kind.FILE)
            or change.key != f"document/{act.name}"
            or not re.fullmatch("[0-9a-f]{64}", change.after or "")
        ):
            raise ValueError("Uncommunicated production")
        if change.key.startswith("deadline/") and act.kind not in (
            Kind.DEMAND,
            Kind.REMINDER,
            Kind.ISSUE,
            Kind.FILE,
        ):
            raise ValueError("Unjustified deadline")
    day = act.at.date().isoformat()
    entry = TimelineEntry(
        kind="filing"
        if act.kind == Kind.FILE
        else "decision"
        if act.kind in (Kind.CLOSE, Kind.ORDER, Kind.REOPEN)
        else "notification",
        occurred_on=day,
        description=f"{act.at.isoformat()} — {act.text}",
        receipt_on=None if act.kind in (Kind.FILE, Kind.CLOSE) else day,
    )
    return Delta(
        side=side,
        revision=revision,
        act=act,
        timeline=entry,
        changes=changes,
        deadlines=tuple(
            _review(c, act, revision)
            for c in changes
            if c.key.startswith("deadline/")
        ),
    )


class History:
    """Track one immutable visible prefix, optionally bound to a live case at opening."""

    def __init__(self, side: Side, *, opened: OpenCase | None = None) -> None:
        self._side = side
        self._view: View | None = None
        self._entries: list[Delta] = []
        self._opened = opened
        self._saved: list[Instance] = []
        self._committed = 0
        self._writing = False

    def snapshot(self) -> Snapshot:
        """Return a cumulative projection, without implying a Gateway commit."""
        if self._writing:
            raise ValueError(
                "History unavailable during or after an interrupted write"
            )
        return Snapshot(
            side=self._side,
            revision=len(self._entries),
            entries=tuple(self._entries),
        )

    def advance(self, view: View) -> Snapshot:
        """Consume one tick, including any timed closure. Reject gaps before mutation."""
        if (
            self._writing
            or view.side != self._side
            or view.revision != len(view.acts)
        ):
            raise ValueError("Invalid history scope or cursor")
        previous = self._view
        offset = len(self._entries)
        if previous and (
            view.now < previous.now or view.acts[:offset] != previous.acts
        ):
            raise ValueError("Court history must be append-only")
        changes = _changes(previous, view)
        acts = view.acts[offset:]
        if (
            (not acts and changes)
            or sum(a.kind != Kind.CLOSE for a in acts) > 1
            or sum(a.kind == Kind.CLOSE for a in acts) > 1
        ):
            raise ValueError("Observe the court after each transition")
        entries: list[Delta] = []
        last = previous.now if previous else None
        for revision, act in enumerate(acts, offset + 1):
            if act.at > view.now or (last and act.at < last):
                raise ValueError("Act outside the observed interval")
            # Automatic closure and a scheduled notice can occur on one tick.
            own = tuple(
                c
                for c in changes
                if len(acts) == 1
                or (c.key == "closed_at") == (act.kind == Kind.CLOSE)
            )
            entries.append(_delta(view.side, revision, act, own))
            last = act.at
        self._view = view.model_copy(deep=True)
        self._entries.extend(entries)
        return Snapshot(
            side=view.side, revision=view.revision, entries=tuple(entries)
        )

    async def write(
        self, opened: OpenCase, reader: _Reader, writer: _Writer
    ) -> tuple[Instance, ...]:
        """Flush once per revision. Fence partial writes until host reconciliation."""
        if self._writing or opened is not self._opened or writer.saved:
            raise ValueError("Unbound or blocked history")
        self._writing = True
        recipient = _participant(opened, self._side)
        await _recheck(reader, opened, self._saved)
        for entry in self._entries[self._committed :]:
            await _append(writer, opened, recipient, entry)
        if writer.saved:
            await _recheck(reader, opened, self._saved + writer.saved)
        self._saved.extend(writer.saved)
        self._committed = len(self._entries)
        self._writing = False
        return tuple(self._saved)


class _Reader(Protocol):
    def get(self, instance_id: str) -> Awaitable[Instance]: ...


class _Writer(Protocol):
    saved: list[Instance]

    def entity(
        self,
        symbol: str,
        *,
        documents: tuple[str, ...] = (),
        **fields: JsonValue,
    ) -> Awaitable[Instance]: ...

    def link(
        self, symbol: str, **roles: Instance | tuple[Instance, ...]
    ) -> Awaitable[None]: ...


def _scope(row: Instance) -> tuple[str, ...]:
    pin = row.definition
    return (
        row.tenant_id,
        row.actor_id,
        row.workspace_id,
        row.installation_id,
        pin.ontology_id,
        pin.module_version,
        pin.source_revision,
        pin.generation,
        pin.sha256,
    )


async def _recheck(
    reader: _Reader, opened: OpenCase, saved: list[Instance]
) -> None:
    # The public incident simulator runs without the cabinet or its SDK.
    from galadril_plugins.contentieux_administratif.litigation.reads import (
        revisions_match,
    )

    if (
        opened.case not in opened.records
        or opened.proceeding not in opened.records
    ):
        raise ValueError("Unknown procedural root")
    expected = _scope(opened.case)
    pins = (*opened.records, *saved)
    if any(
        row.state != "active" or _scope(row) != expected for row in pins
    ) or not await revisions_match(reader, pins):
        raise ValueError("Changed or unreadable procedural history")


def _participant(opened: OpenCase, side: Side) -> Instance:
    proceeding = opened.proceeding.instance_id
    role = (
        "ProceedingClaimants"
        if side == Side.CLAIMANT
        else "ProceedingDefendants"
    )
    targets = [
        target
        for row in opened.records
        if row.definition.symbol == role
        and row.body.roles.get("source") == (proceeding,)
        for target in row.body.roles.get("target", ())
    ]
    if len(targets) != 1:
        raise ValueError("Ambiguous recipient")
    for row in opened.records:
        if row.definition.symbol == "Party" and row.instance_id == targets[0]:
            return row
    raise ValueError("Missing recipient")


async def apply_history(
    app: ApplicationSession, opened: OpenCase, history: History
) -> tuple[Instance, ...]:
    """Append pending revisions through the authenticated Gateway and reread all pins.

    A failed or interrupted write fences this journal. The instance API commits
    one row at a time, so partial rows need reconciliation before resuming.
    """
    from business_persistence import Writer

    root = opened.case
    if (
        root.workspace_id != app.workspace
        or root.installation_id != app.installation
        or root.definition.generation != app.generation
        or root.definition.ontology_id != "law.core"
    ):
        raise ValueError("Wrong case session")
    return await history.write(opened, app.store, Writer(app, []))


async def _append(
    writer: _Writer, opened: OpenCase, recipient: Instance, entry: Delta
) -> None:
    notice = entry.timeline
    receipt: dict[str, str] = (
        {"receipt_on": notice.receipt_on} if notice.receipt_on else {}
    )
    timeline = await writer.entity(
        "TimelineEntry",
        kind=notice.kind,
        occurred_on=notice.occurred_on,
        description=notice.description,
        documents=(),
        **receipt,
    )
    recipient_role = {"recipient": recipient} if notice.receipt_on else {}
    await writer.link(
        "CaseTimeline",
        source=opened.case,
        proceeding=opened.proceeding,
        target=timeline,
        **recipient_role,
    )
    for review in entry.deadlines:
        candidate: dict[str, str] = (
            {"candidate_date": review.candidate_date}
            if review.candidate_date
            else {}
        )
        due = await writer.entity(
            "DeadlineReview",
            trigger_date=review.trigger_date,
            rule_id=review.rule_id,
            rule_version=review.rule_version,
            assumptions=review.assumptions,
            documents=(),
            **candidate,
        )
        await writer.link(
            "CaseDeadlines",
            source=opened.case,
            proceeding=opened.proceeding,
            triggering_event=timeline,
            target=due,
        )
