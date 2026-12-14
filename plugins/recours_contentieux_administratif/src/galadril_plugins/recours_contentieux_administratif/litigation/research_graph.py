"""Attach authorized legal assessments to the installed Law ontology."""

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass
from datetime import date
from typing import Protocol

from galadril_plugin_sdk.instances import Instance, InstanceContext
from galadril_plugins.recours_contentieux_administratif.litigation.inquiry import (
    Inquiry,
    Issue,
    PreparationRejected,
)
from pydantic import JsonValue


class ReadingPort(Protocol):
    """Use a fresh authorization check for every participant of the working record."""

    def get(self, identifier: str, /) -> Awaitable[Instance]: ...


class ResearchWriter(Protocol):
    """The host binds the authenticated installation, workspace and actor."""

    saved: list[Instance]

    async def entity(
        self,
        symbol: str,
        *,
        documents: tuple[str, ...] = (),
        **fields: JsonValue,
    ) -> Instance: ...
    async def link(
        self, symbol: str, **roles: Instance | tuple[Instance, ...]
    ) -> None: ...


@dataclass(frozen=True, repr=False)
class QuestionSnapshot:
    """Hold only an assistant proposal and pins into its persisted GOL subgraph."""

    key: str
    topic: str
    payload: str
    participants: tuple[Instance, ...]


@dataclass(frozen=True, repr=False)
class WorkingRecord:
    """Pin the legal working graph without putting the conversation in GOL."""

    records: tuple[Instance, ...]
    notes: dict[str, Instance]
    labels: dict[str, str]
    source_sets: dict[str, set[str]]
    anchors: tuple[Instance, Instance, Instance]
    questions: tuple[QuestionSnapshot, ...] = ()

    async def recall(
        self, store: ReadingPort, key: str
    ) -> dict[str, JsonValue]:
        """Resolve exactly one finding without copying actor, tenant or private record fields."""
        for question in self.questions:
            if key == question.key:
                await self._validate(store, question.participants)
                issue = Issue.model_validate_json(question.payload)
                return {
                    "question": question.key,
                    "topic": issue.topic,
                    "on": issue.on.isoformat(),
                    "rule": issue.rule,
                    "conditions": issue.conditions,
                    "support": [*issue.support, *issue.both],
                    "against": [*issue.against, *issue.both],
                    "objection": issue.objection,
                    "gap": issue.gap,
                    "authorities": list(issue.authorities),
                }
        raise ValueError("Unknown question")

    async def recheck(self, store: ReadingPort) -> None:
        """Recheck each participant under the active principal before reuse."""
        await self._validate(store, self.records)

    async def _validate(
        self, store: ReadingPort, rows: tuple[Instance, ...]
    ) -> None:
        pinned = self.anchors + rows
        for start in range(0, len(pinned), 4):
            group = pinned[start : start + 4]
            current = await asyncio.gather(
                *(store.get(row.instance_id) for row in group)
            )
            if tuple(current) != group:
                raise ValueError("Changed or withdrawn research")


async def record_inquiry(
    writer: ResearchWriter,
    *,
    case: Instance,
    proceeding: Instance,
    claimant: Instance,
    aliases: dict[str, str],
    inquiry: Inquiry,
    observed: set[str],
    consulted: dict[str, str],
    day: date,
) -> WorkingRecord:
    """Bind conditions and competing evidence to separate, non-filed positions."""
    inquiry.validate_record(observed, consulted, day)
    if not inquiry.evidence() <= aliases.keys():
        raise PreparationRejected("missing_original")
    if len(set(aliases.values())) != len(aliases):
        raise PreparationRejected("ambiguous_original")
    InstanceContext(version=1, instances=(case, proceeding, claimant))
    if writer.saved or any(
        row.state != "active"
        or row.definition.ontology_id != "law.socle"
        or row.definition.module_version != "0.7.0"
        or row.definition.symbol != symbol
        for row, symbol in (
            (case, "Case"),
            (proceeding, "Proceeding"),
            (claimant, "Party"),
        )
    ):
        raise PreparationRejected("stale_scope")
    scope = {"source": case, "proceeding": proceeding}
    versions = {v.identifier: v for v in inquiry.versions}
    notes: dict[str, Instance] = {}
    labels: dict[str, str] = {}
    source_sets: dict[str, set[str]] = {}
    questions: list[QuestionSnapshot] = []
    for number, issue in enumerate(inquiry.issues, 1):
        offset = len(writer.saved)
        positive = tuple(aliases[key] for key in (*issue.support, *issue.both))
        contrary = tuple(aliases[key] for key in (*issue.against, *issue.both))
        position = await writer.entity(
            "Position",
            relief="Analyse préparatoire",
            grounds=issue.topic,
            argument=issue.rule,
            counterargument=issue.objection,
            documents=tuple(dict.fromkeys(positive + contrary)),
        )
        await writer.link(
            "CasePositions", **scope, party=claimant, target=position
        )
        predicates = [
            await writer.entity(
                "FactAssessment",
                statement=issue.conditions,
                status="alleged",
                rationale=issue.on.isoformat(),
                documents=positive,
            )
        ]
        if contrary:
            predicates.append(
                await writer.entity(
                    "FactAssessment",
                    statement=issue.objection,
                    status="contested",
                    rationale=issue.on.isoformat(),
                    documents=contrary,
                )
            )
        if issue.gap:
            predicates.append(
                await writer.entity(
                    "FactAssessment",
                    statement=issue.gap,
                    status="alleged",
                    rationale="Question ouverte",
                )
            )
        await writer.link(
            "CaseFacts", **scope, position=position, target=tuple(predicates)
        )
        linked: list[Instance] = []
        for key in issue.authorities:
            version = versions[key]
            if key not in notes:
                notes[key] = await writer.entity(
                    "ResearchNote",
                    question=issue.conditions,
                    analysis=issue.rule,
                    hypothesis="sha256=" + consulted[version.fingerprint()],
                    source_kind="legislation"
                    if key.startswith("LEGIARTI")
                    else "case_law",
                    source_id=key,
                    source_version=version.start.isoformat(),
                    applicable_on=issue.on.isoformat(),
                    verified_on=day.isoformat(),
                )
                labels[key] = version.label
            source_sets.setdefault(key, set()).update(positive + contrary)
            linked.append(notes[key])
        if linked:
            await writer.link(
                "CaseResearch", **scope, position=position, target=tuple(linked)
            )
        participants = {
            row.instance_id: row for row in (*writer.saved[offset:], *linked)
        }
        questions.append(
            QuestionSnapshot(
                f"q{number}",
                issue.topic,
                issue.model_dump_json(),
                tuple(participants.values()),
            )
        )
    for start in range(0, len(writer.saved), 63):
        InstanceContext(
            version=1, instances=(case, *writer.saved[start : start + 63])
        )
    return WorkingRecord(
        tuple(writer.saved),
        notes,
        labels,
        source_sets,
        (case, proceeding, claimant),
        tuple(questions),
    )
