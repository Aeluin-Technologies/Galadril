"""Persist only authenticated Pengolo proposals, using host-selected identities."""

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from business_library import Library
from business_submission import Draft, Ground, Owner, bind_placements
from galadril_plugin_sdk.instances import Assertion, Instance, InstanceBody
from galadril_plugins.contentieux_administratif.litigation.research_graph import (
    WorkingRecord,
)
from galadril_plugins.contentieux_administratif.pleadings import (
    Selection,
    prepare_pleading,
)
from official_applications import ApplicationSession
from pydantic import JsonValue, TypeAdapter


@dataclass(frozen=True)
class Saved:
    case: Instance
    selection: Selection
    records: tuple[Instance, ...]
    projected_body: str = field(repr=False)
    position_ids: tuple[str, ...]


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

    async def attributed(
        self,
        symbol: str,
        assertions: tuple[Assertion, ...],
        **fields: JsonValue,
    ) -> Instance:
        """Attach each Library original to the field it informs, including rebuttals."""
        body = InstanceBody(
            fields=fields,
            documents=tuple(a.document for a in assertions),
            assertions=assertions,
        )
        result = await self.app.create(symbol, body)
        self.saved.append(result)
        return result

    async def record_selection(
        self,
        case: Instance,
        proceeding: Instance,
        author: Instance,
        available: frozenset[str],
        retained: tuple[tuple[str, str], ...],
        omitted: tuple[tuple[str, str], ...],
    ) -> None:
        """Save decisions on reauthorized originals outside the public filing.

        Validate the entire partition before writing. Never use a receipt or
        an alias as a Library identifier. Link only to the owner's proceeding.
        """
        decisions = retained + omitted
        if (
            len(decisions) != len(available)
            or frozenset(document for document, _ in decisions) != available
            or any(
                not document.strip() or not reason.strip() or len(reason) > 2048
                for document, reason in decisions
            )
        ):
            raise ValueError("Missing or duplicate exhibit decision")
        for index, (document, reason) in enumerate(decisions):
            decision = await self.attributed(
                "Position",
                (Assertion(field="argument", document=document),),
                relief="Choix de production",
                grounds="retenue" if index < len(retained) else "écartée",
                argument=reason,
            )
            await self.link(
                "CasePositions",
                source=case,
                proceeding=proceeding,
                party=author,
                target=decision,
            )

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


def _assessment(ground: Ground) -> str:
    """Preserve reasoning in the neutral Position and typed fields in the sealed draft."""
    return "\n".join(
        filter(
            None,
            (
                ground.argument,
                f"Conditions — {ground.conditions}",
                f"Opérance — {ground.operance}",
                f"Incidence — {ground.incidence}",
                f"Lacune — {ground.gap}" if ground.gap else "",
                f"Appréciation — {ground.status}",
                f"Arbitrage — {ground.disposition} {ground.point}".rstrip(),
            ),
        )
    )


def _requests(review: dict[str, object]) -> str:
    rows = TypeAdapter(list[dict[str, str]]).validate_python(
        review["decisions"]
    )
    return "\n".join(
        f"{r['kind']} — {r['objective']} — {r['outcome']} {r['request']} — {r['reason']}"
        for r in rows
    )


async def _positions(
    writer: Writer,
    initial: OpenCase,
    filing: Instance,
    answer: Draft,
    research: WorkingRecord,
    by_key: dict[str, str],
    bindings: dict[str, tuple[str, ...]],
    requests: str,
) -> tuple[str, ...]:
    """Associate each internal argument with exactly its writer-anchored authorities.

    law.core 0.8.0 requires a relief on each Position. Keep the unfiled
    deliberations outside the rendering scope. The one filing-level position
    carries the ordered requests and an index for the compiler across the whole
    brief. Only the issue-level relations express proposition-specific support.
    """
    scope = {"source": initial.case, "proceeding": initial.proceeding}
    positions: list[Instance] = []
    for ground in answer.grounds:
        position = await writer.attributed(
            "Position",
            tuple(
                Assertion(
                    field="counterargument"
                    if key in ground.against
                    else "argument",
                    document=by_key[key],
                )
                for key in ground.sources
            ),
            relief="Analyse avant dépôt",
            grounds=ground.topic,
            argument=_assessment(ground),
            counterargument=ground.objection,
        )
        positions.append(position)
        if ground.point:
            await writer.link(
                "CaseResearch",
                **scope,
                position=position,
                target=tuple(
                    research.notes[key] for key in bindings[ground.point]
                ),
            )
    await writer.link(
        "CasePositions",
        **scope,
        party=initial.claimant,
        target=tuple(positions),
    )
    brief = await writer.entity(
        "Position",
        relief=answer.relief,
        grounds="relief",
        argument=requests,
    )
    await writer.link(
        "CasePositions",
        **scope,
        filing=filing,
        party=initial.claimant,
        target=brief,
    )
    referenced = dict.fromkeys(
        key for keys in bindings.values() for key in keys
    )
    await writer.link(
        "CaseResearch",
        **scope,
        position=brief,
        target=tuple(research.notes[key] for key in referenced),
    )
    return tuple(p.instance_id for p in positions)


async def persist(
    app: ApplicationSession,
    answer: Draft,
    library: Library,
    signed_on: date,
    *,
    opened: OpenCase | None = None,
    research: WorkingRecord,
    review: dict[str, object],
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
    bindings = bind_placements(
        answer.grounds, review["placements"], set(research.notes)
    )
    printed = {
        k
        for k, label in research.labels.items()
        if f"({label})" in answer.discussion
    }
    if printed != {k for keys in bindings.values() for k in keys} or any(
        research.notes[k].body.fields.get("source_id") != k for k in printed
    ):
        raise ValueError("Mismatched filing references")
    requests = _requests(review)
    initial = opened or await open_case(app, answer, answer.title)
    if initial.owner.fields() != answer.fields():
        raise ValueError("Altered owner fields")
    for record in initial.records:
        if await app.store.get(record.instance_id) != record:
            raise ValueError("Changed case during drafting")
    case, proceeding = initial.case, initial.proceeding
    saved = list(initial.records)
    if research.anchors != (case, proceeding, initial.claimant) or any(
        research.notes[key] not in research.records for key in printed
    ):
        raise ValueError("Unbound working record")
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
    position_ids = await _positions(
        writer, initial, filing, answer, research, by_key, bindings, requests
    )
    facts: list[Instance] = []
    entries: list[Instance] = []
    for event in answer.events:
        sources = tuple(by_key[key] for key in event.sources)
        facts.append(
            await writer.attributed(
                "FactAssessment",
                tuple(
                    Assertion(field="statement", document=doc)
                    for doc in sources
                ),
                statement=event.statement,
                status=event.status,
                rationale=event.rationale,
            )
        )
        entries.append(
            await writer.attributed(
                "TimelineEntry",
                tuple(
                    Assertion(field="description", document=doc)
                    for doc in sources
                ),
                occurred_on=event.date,
                description=event.statement,
                kind=event.kind,
                **{
                    key: value
                    for key, value in (
                        ("channel", event.channel),
                        ("receipt_on", event.receipt_on),
                    )
                    if value
                },
            )
        )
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
        author_id=initial.claimant.instance_id,
        signed_on=signed_on,
        signature_city=signature_city,
    )
    draft = await prepare_pleading(app.store, selection)
    if (
        draft.variables["number"]
        or draft.literal_body != answer.discussion
        or draft.variables["relief"] != answer.relief
        or not draft.variables["body"]
    ):
        raise ValueError("Unexpected pleading projection")
    return Saved(
        case, selection, tuple(saved), draft.variables["body"], position_ids
    )
