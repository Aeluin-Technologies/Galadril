"""Persist only authenticated Pengolo proposals, using host-selected identities."""

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from business_library import Library
from business_submission import Draft, Owner
from galadril_plugin_sdk.instances import Instance, InstanceBody
from galadril_plugins.contentieux_administratif.litigation.research_graph import (
    WorkingRecord,
)
from galadril_plugins.contentieux_administratif.pleadings import (
    Selection,
    prepare_pleading,
)
from official_applications import ApplicationSession
from pydantic import JsonValue


@dataclass(frozen=True)
class Saved:
    case: Instance
    selection: Selection
    records: tuple[Instance, ...]
    projected_body: str = field(repr=False)


@dataclass
class Writer:
    """Track only revisions returned by the current authenticated case session."""

    app: ApplicationSession
    saved: list[Instance]

    async def entity(
        self,
        symbol: str,
        *,
        documents: tuple[str, ...] = (),
        **fields: JsonValue,
    ) -> Instance:
        result = await self.app.create(
            symbol, InstanceBody(fields=fields, documents=documents)
        )
        self.saved.append(result)
        return result

    async def link(
        self, symbol: str, **roles: Instance | tuple[Instance, ...]
    ) -> None:
        body = InstanceBody(
            roles={
                key: tuple(
                    row.instance_id
                    for row in (value if isinstance(value, tuple) else (value,))
                )
                for key, value in roles.items()
            }
        )
        self.saved.append(await self.app.create(symbol, body))


@dataclass(frozen=True)
class OpenCase:
    case: Instance
    proceeding: Instance
    claimant: Instance
    owner: Owner
    records: tuple[Instance, ...]


type PartyKind = Literal["natural_person", "legal_person", "other"]


async def open_case(
    app: ApplicationSession,
    owner: Owner,
    title: str,
    *,
    claimant_kind: PartyKind | None = None,
    respondent_kind: PartyKind | None = None,
) -> OpenCase:
    """Persist the owner's case independently before any research or generation."""
    writer = Writer(app, [])
    entity, link = writer.entity, writer.link
    case = await entity("Case", title=title)
    proceeding = await entity("Proceeding", procedure="exces_pouvoir")
    await link("CaseProceedings", source=case, target=proceeding)
    court = await entity(
        "Court", name=owner.court, postal_address=owner.court_address
    )
    await link("ProceedingCourt", source=proceeding, target=court)
    claimant = await entity(
        "Party", name=owner.claimant, party_kind=claimant_kind
    )
    respondent = (
        await entity(
            "Party",
            name=owner.respondent,
            party_kind=respondent_kind,
            public_postal_address=owner.seat,
        )
        if owner.seat
        else await entity(
            "Party", name=owner.respondent, party_kind=respondent_kind
        )
    )
    for symbol, who, capacity in (
        ("ProceedingClaimants", claimant, "requérante"),
        ("ProceedingDefendants", respondent, "défenderesse"),
    ):
        await link(symbol, source=proceeding, target=who)
        agent = (
            owner.claimant_representative
            if who == claimant
            else owner.respondent_representative
        )
        roles: dict[str, Instance] = {}
        if agent:
            roles["representative"] = await entity("Party", name=agent)
            role = await entity(
                "Participation",
                quality=capacity,
                representation="statutory_representative",
            )
        else:
            role = await entity("Participation", quality=capacity)
        await link(
            "Appearance",
            participant=who,
            capacity=role,
            proceeding=proceeding,
            **roles,
        )
    return OpenCase(
        case, proceeding, claimant, Owner(**owner.fields()), tuple(writer.saved)
    )


async def persist(
    app: ApplicationSession,
    answer: Draft,
    library: Library,
    signed_on: date,
    *,
    opened: OpenCase | None = None,
    research: WorkingRecord | None = None,
    signature_city: str | None = None,
) -> Saved:
    """Resolve each exhibit against the current actor's approved original bytes."""
    by_key = {key: file for file, key in library.mail.items()}
    cited = {
        key for row in (*answer.events, *answer.grounds) for key in row.sources
    }
    exhibit_keys = {part.digest for part in answer.exhibits}
    if not exhibit_keys.issubset(library.selected_documents):
        raise ValueError("Unselected exhibit")
    for key in exhibit_keys | (cited - by_key.keys()):
        if (
            key not in library.selected_documents
            or key not in library.files
            or (
                library.files[key] not in library.input_files
                and not library.permitted.get(key, set()).intersection(
                    library.mail.values()
                )
            )
        ):
            raise ValueError("Unbound document")
        by_key[key] = library.files[key]
    initial = opened or await open_case(app, answer, answer.title)
    if initial.owner.fields() != answer.fields():
        raise ValueError("Altered owner fields")
    for record in initial.records:
        if await app.store.get(record.instance_id) != record:
            raise ValueError("Changed case during drafting")
    case, proceeding, claimant = (
        initial.case,
        initial.proceeding,
        initial.claimant,
    )
    saved = list(initial.records)
    if research is not None:
        await research.recheck(app.store)
        saved.extend(research.records)
    writer = Writer(app, saved)
    entity, link = writer.entity, writer.link
    act = await entity(
        "ContestedAct",
        title=answer.contested,
        date=answer.decision_date.isoformat(),
    )
    await link("ProceedingContestedActs", source=proceeding, target=act)
    filing = await entity(
        "Filing",
        title=answer.title,
        kind="requete",
        revision_number="1",
        body=answer.discussion,
    )
    await link("CaseFilings", source=case, proceeding=proceeding, target=filing)
    exhibits: list[Instance] = []
    for number, item in enumerate(answer.exhibits, 1):
        exhibits.append(
            await entity(
                "Exhibit",
                title=item.title,
                number=str(number),
                fingerprint=item.digest,
                documents=(library.files[item.digest],),
            )
        )
    await link(
        "CaseExhibits",
        source=case,
        proceeding=proceeding,
        filing=filing,
        target=tuple(exhibits),
    )
    positions: list[Instance] = []
    for ground in answer.grounds:
        positions.append(
            await entity(
                "Position",
                relief=answer.relief,
                grounds=ground.status,
                argument=ground.argument,
                documents=tuple(by_key[key] for key in ground.sources),
                counterargument=ground.objection,
            )
        )
    await link(
        "CasePositions",
        source=case,
        proceeding=proceeding,
        filing=filing,
        party=claimant,
        target=tuple(positions),
    )
    if research is not None:
        cited_notes: set[str] = set()
        for position in positions:
            links: list[Instance] = []
            for key, note in research.notes.items():
                if research.labels[
                    key
                ] in answer.discussion and research.source_sets[
                    key
                ].intersection(position.body.documents):
                    links.append(note)
                    cited_notes.add(key)
            if links:
                await link(
                    "CaseResearch",
                    source=case,
                    proceeding=proceeding,
                    position=position,
                    target=tuple(links),
                )
        if not cited_notes or any(
            label in answer.discussion and key not in cited_notes
            for key, label in research.labels.items()
        ):
            raise ValueError("Missing linked authority for final brief")
    facts: list[Instance] = []
    entries: list[Instance] = []
    for event in answer.events:
        sources = tuple(by_key[key] for key in event.sources)
        fact = await entity(
            "FactAssessment",
            statement=event.statement,
            status="alleged",
            rationale=" ".join(event.sources),
            documents=sources,
        )
        facts.append(fact)
        entry = await entity(
            "TimelineEntry",
            occurred_on=event.date,
            description=event.statement,
            kind="other",
            documents=sources,
        )
        entries.append(entry)
    for offset in range(0, len(entries), 32):
        await link(
            "CaseFacts",
            source=case,
            proceeding=proceeding,
            target=tuple(facts[offset : offset + 32]),
        )
        await link(
            "CaseTimeline",
            source=case,
            proceeding=proceeding,
            filing=filing,
            target=tuple(entries[offset : offset + 32]),
        )
    selection = Selection(
        case_id=case.instance_id,
        proceeding_id=proceeding.instance_id,
        filing_id=filing.instance_id,
        author_id=claimant.instance_id,
        signed_on=signed_on,
        signature_city=signature_city,
    )
    draft = await prepare_pleading(app.store, selection)
    if (
        draft.variables["number"]
        or draft.literal_body != answer.discussion
        or not draft.variables["body"]
    ):
        raise ValueError("Unexpected pleading projection")
    return Saved(case, selection, tuple(saved), draft.variables["body"])
