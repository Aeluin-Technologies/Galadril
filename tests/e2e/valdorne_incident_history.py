"""Per-party semantic changes and actual packet visibility in the 3.1 dry run."""

from datetime import datetime
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict
from valdorne_court import Kind, Side, View
from valdorne_exchange import Bundle, Exchange
from valdorne_history import Change, Delta, History, Snapshot
from valdorne_incidents import IncidentStatus


class PublicFile(BaseModel):
    """Fingerprint of a served attachment. No private mandate or bundle marker."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    path: str
    sha256: str


class IncidentProjection(Snapshot):
    """Read-only plan with explicit gaps for any unexecuted lawyer activity."""

    incident: IncidentStatus
    notice_terms: dict[str, datetime]
    public_files: tuple[PublicFile, ...]
    assessments: Literal["pending"] = "pending"
    grounds: Literal["pending"] = "pending"
    adverse_responses: Literal["pending"] = "pending"
    shared_findings: Literal["pending"] = "pending"
    writing: Literal["pending"] = "pending"


def _access(view: View, channel: Exchange) -> tuple[PublicFile, ...]:
    packet = channel.issue(view.side, view)
    files: list[PublicFile] = []
    for name, pin in sorted(view.documents.items()):
        prefix = name + "/"
        public = {
            path.removeprefix(prefix): data
            for path, data in packet.items()
            if path.startswith(prefix)
        }
        if Bundle.freeze(public).digest() != pin:
            raise ValueError("Changed served packet")
        for path, data in sorted(public.items()):
            if path != "simulation.txt":
                files.append(
                    PublicFile(
                        path=prefix + path, sha256=sha256(data).hexdigest()
                    )
                )
    return tuple(files)


def _attributes(status: IncidentStatus | None) -> dict[str, str | None]:
    return {
        "scope": status.scope if status else "open",
        "limited_to": status.limited_to if status else None,
        "reply_until": status.reply_until.isoformat()
        if status and status.reply_until
        else None,
        "renewed_notice": "true"
        if status and status.renewed_notice
        else "false",
        "authority_receipt": "true"
        if status and status.authority_receipt
        else "false",
    }


def _incident_changes(
    before: IncidentStatus | None, after: IncidentStatus
) -> tuple[Change, ...]:
    old, new = _attributes(before), _attributes(after)
    return tuple(
        Change(key="incident/" + key, before=old[key], after=value)
        for key, value in new.items()
        if value != old[key]
    )


class IncidentHistory:
    """Retain the base law.core plan and annotate only visible changes by act."""

    def __init__(self, side: Side) -> None:
        self._side = side
        self._base = History(side)
        self._incident: IncidentStatus | None = None
        self._entries: list[Delta] = []
        self._files: tuple[PublicFile, ...] = ()

    def _terms(self) -> dict[str, datetime]:
        # A receipt removes the work item, never the court-notified reply window.
        return {
            entry.act.name: entry.act.due
            for entry in self._entries
            if entry.act.kind in (Kind.DEMAND, Kind.REMINDER, Kind.ISSUE)
            and entry.act.due is not None
        }

    def snapshot(self) -> IncidentProjection:
        """Return the full prefix, restricted to this party and without mock drafting."""
        if self._incident is None:
            raise ValueError("No visible court state")
        return IncidentProjection(
            side=self._side,
            revision=len(self._entries),
            entries=tuple(self._entries),
            incident=self._incident,
            notice_terms=self._terms(),
            public_files=self._files,
        )

    def advance(
        self, view: View, incident: IncidentStatus, channel: Exchange
    ) -> IncidentProjection:
        """Validate one recipient prefix, including all actual transmission bytes."""
        if (
            view.side is not self._side
            or incident.side is not self._side
            or view.revision != incident.revision
            or (incident.scope == "open") != (view.closed_at is None)
            or (incident.scope == "limited") != bool(incident.limited_to)
            or (
                incident.reply_until is not None
                and incident.reply_until not in view.deadlines.values()
            )
        ):
            raise ValueError("Inconsistent incident state or recipient")
        changes = _incident_changes(self._incident, incident)
        if changes and view.revision == len(self._entries):
            raise ValueError("An incident requires an observable act")
        files = _access(view, channel)
        new_files = tuple(f for f in files if f not in self._files)
        if not set(self._files).issubset(files):
            raise ValueError("Evidence was silently changed")
        delta = self._base.advance(view)
        entries: list[Delta] = []
        for entry in delta.entries:
            # Immediate closure follows an order on the same simulated clock tick.
            scoped = tuple(
                c
                for c in changes
                if len(delta.entries) == 1
                or (
                    (c.key == "incident/scope" and c.after == "closed")
                    == (entry.act.kind == Kind.CLOSE)
                )
            )
            access = tuple(
                Change(key="access/" + f.path, before=None, after=f.sha256)
                for f in new_files
                if f.path.startswith(entry.act.name + "/")
            )
            entries.append(
                entry.model_copy(
                    update={"changes": (*entry.changes, *scoped, *access)}
                )
            )
        self._entries.extend(entries)
        self._incident = incident
        self._files = files
        return IncidentProjection(
            side=self._side,
            revision=view.revision,
            entries=tuple(entries),
            incident=incident,
            notice_terms=self._terms(),
            public_files=new_files,
        )
