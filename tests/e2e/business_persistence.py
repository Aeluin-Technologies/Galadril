"""Persist only authenticated Pengolo proposals, using host-selected identities."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from business_library import Library
from business_references import authored_parts
from business_submission import (
    Assessment,
    Draft,
    Exhibit,
    Ground,
    Owner,
    bind_placements,
)
from galadril_plugin_sdk.instances import Assertion, Instance, InstanceBody
from galadril_plugins.contentieux_administratif.litigation.reads import (
    ordered_map,
    revisions_match,
)
from galadril_plugins.contentieux_administratif.litigation.research_graph import (
    WorkingRecord,
)
from galadril_plugins.contentieux_administratif.pleadings import (
    Selection,
    prepare_pleading,
)
from galadril_plugins.contentieux_administratif.pleadings.application import (
    Pleading,
)
from galadril_plugins.contentieux_administratif.pleadings.prose import (
    ExhibitCheck,
)
from galadril_plugins.law.composition import Binder
from galadril_plugins.law.writing import FilingText, Page, Record
from official_applications import ApplicationSession
from pydantic import JsonValue, TypeAdapter


@dataclass(frozen=True)
class Saved:
    case: Instance
    selection: Selection
    records: tuple[Instance, ...]
    projected_body: str = field(repr=False)
    position_ids: tuple[str, ...]
    literal_body: str = field(repr=False)
    document_review: dict[str, dict[str, list[str]]] = field(repr=False)


def compare_sources(
    projection: Pleading,
    points: tuple[str, ...],
    entries: dict[str, tuple[str, ...]],
    aliases: dict[str, str],
) -> dict[str, dict[str, list[str]]]:
    """Route private leads to review without promoting them to public exhibits.

    The validated placements give the order of the public grounds. The private
    assessment order can differ and includes abandoned alternatives. The two
    lists are joined only by the retained point, never by a shared citation.
    """
    lookup = {value: key for key, value in aliases.items()}
    if (
        len(lookup) != len(aliases)
        or len(set(points)) != len(points)
        or set(points) != set(entries)
        or {target.ground for target in projection.proofs if target.ground}
        != set(range(1, len(points) + 1))
    ):
        raise ValueError("Invalid documentary assessment scope")
    result: dict[str, dict[str, list[str]]] = {}
    for number, point in enumerate(points, 1):
        reviewed = frozenset(entries[point])
        if not reviewed or not reviewed.issubset(lookup):
            raise ValueError("Unknown assessment source")
        gap = projection.compare_documents(number, reviewed)
        result[point] = {
            "outside_inventory": sorted(
                lookup[doc] for doc in gap.outside_inventory
            ),
            "elsewhere": sorted(lookup[doc] for doc in gap.elsewhere),
        }
    return result


@dataclass
class Writer:
    """Track only revisions returned by the current authenticated case session."""

    app: ApplicationSession
    saved: list[Instance]

    def branch(self) -> "Writer":
        """Keep independent receipts scoped to this authenticated application."""
        return Writer(self.app, [])

    async def ordered[K, T](
        self,
        items: tuple[K, ...],
        operation: Callable[["Writer", K], Coroutine[object, object, T]],
    ) -> tuple[T, ...]:
        """Join independent writes in input order and retain partial commit receipts."""
        branches = tuple(self.branch() for _ in items)

        async def submit(index: int) -> T:
            return await operation(branches[index], items[index])

        try:
            return await ordered_map(tuple(range(len(items))), submit)
        finally:
            for branch in branches:
                self.saved.extend(branch.saved)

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

        async def save(
            branch: Writer, item: tuple[int, tuple[str, str]]
        ) -> None:
            index, (document, reason) = item
            decision = await branch.attributed(
                "Position",
                (Assertion(field="argument", document=document),),
                relief="Choix de production",
                grounds="retenue" if index < len(retained) else "écartée",
                argument=reason,
            )
            await branch.link(
                "CasePositions",
                source=case,
                proceeding=proceeding,
                party=author,
                target=decision,
            )

        await self.ordered(tuple(enumerate(decisions)), save)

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

    law.core 0.10.0 requires a relief on each Position. Keep the unfiled
    deliberations outside the rendering scope. The one filing-level position
    carries the ordered requests and an index for the compiler across the whole
    brief. Only the issue-level relations express proposition-specific support.
    """
    scope = {"source": initial.case, "proceeding": initial.proceeding}

    async def save_ground(branch: Writer, ground: Ground) -> Instance:
        position = await branch.attributed(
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
        if ground.point:
            await branch.link(
                "CaseResearch",
                **scope,
                position=position,
                target=tuple(
                    research.notes[key] for key in bindings[ground.point]
                ),
            )
        return position

    positions = await writer.ordered(tuple(answer.grounds), save_ground)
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


class _Point(Record):
    heading: str
    body: str
    basis: tuple[str, ...]


class _Choice(Record):
    source: str
    production: Literal["file", "internal"]
    title: str
    reason: str


class _Writing(Record):
    narrative: str
    arguments: tuple[_Point, ...]
    choices: tuple[_Choice, ...]


async def _compose(
    writer: Writer,
    initial: OpenCase,
    answer: Draft,
    library: Library,
    proposal: dict[str, object],
    exhibits: list[Instance],
    entries: list[Instance],
    page_counts: dict[str, int],
    observed: set[str],
) -> tuple[str, tuple[ExhibitCheck, ...], frozenset[Page]]:
    """Bind the unmodified final response to separately witnessed pages, not titles."""
    import json

    writing = _Writing.model_validate_json(json.dumps(authored_parts(proposal)))
    if writing.narrative != answer.narrative.strip():
        raise ValueError("Changed factual section")
    aliases = {
        key: f"D{i:02}" for i, key in enumerate(library.selected_documents, 1)
    }
    by_key = {
        item.digest: row.instance_id
        for item, row in zip(answer.exhibits, exhibits, strict=True)
    }
    pages = {
        (aliases[key], page): Page(exhibit=by_key[key], page=page)
        for marker, (key, page) in library.page_receipts.items()
        if marker in observed
        and key in by_key
        and 1 <= page <= page_counts[key]
    }
    provenance = {
        exhibit: tuple(
            row.instance_id
            for row in entries
            if library.files[key] in row.body.documents
        )
        for key, exhibit in by_key.items()
    }
    binder = Binder(pages, provenance)
    prose = FilingText(
        narrative=binder.narrate(writing.narrative),
        grounds=tuple(
            binder.ground(row.heading, row.body, row.basis)
            for row in writing.arguments
        ),
    )
    checked = tuple(
        ExhibitCheck(exhibit=exhibit, fingerprint=key, pages=page_counts[key])
        for key, exhibit in by_key.items()
    )
    approved = library.aliases()
    retained = tuple(
        (approved[c.source], c.reason)
        for c in writing.choices
        if c.production == "file"
    )
    omitted = tuple(
        (approved[c.source], c.reason)
        for c in writing.choices
        if c.production == "internal"
    )
    if set(doc for doc, _ in retained) != {
        library.files[key] for key in by_key
    }:
        raise ValueError("Inconsistent inventory")
    await writer.record_selection(
        initial.case,
        initial.proceeding,
        initial.claimant,
        frozenset(approved[c.source] for c in writing.choices),
        retained,
        omitted,
    )
    return prose.encode(), checked, frozenset(pages.values())


async def persist(
    app: ApplicationSession,
    answer: Draft,
    library: Library,
    signed_on: date,
    *,
    opened: OpenCase | None = None,
    research: WorkingRecord,
    review: dict[str, object],
    proposal: dict[str, object],
    page_counts: dict[str, int],
    observed: set[str],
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
    if not await revisions_match(app.store, initial.records):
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

    async def save_exhibit(
        branch: Writer, pair: tuple[int, Exhibit]
    ) -> Instance:
        number, item = pair
        return await branch.entity(
            "Exhibit",
            title=item.title,
            number=str(number),
            fingerprint=item.digest,
            documents=(library.files[item.digest],),
        )

    async def save_event(
        branch: Writer, event: Assessment
    ) -> tuple[Instance, Instance]:
        sources = tuple(by_key[key] for key in event.sources)
        fact = await branch.attributed(
            "FactAssessment",
            tuple(
                Assertion(field="statement", document=doc) for doc in sources
            ),
            statement=event.statement,
            status=event.status,
            rationale=event.rationale,
        )
        entry = await branch.attributed(
            "TimelineEntry",
            tuple(
                Assertion(field="description", document=doc) for doc in sources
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
        return fact, entry

    exhibits = list(
        await writer.ordered(tuple(enumerate(answer.exhibits, 1)), save_exhibit)
    )
    assessments = await writer.ordered(tuple(answer.events), save_event)
    facts = [fact for fact, _ in assessments]
    entries = [entry for _, entry in assessments]
    literal_body, pins, pages = await _compose(
        writer,
        initial,
        answer,
        library,
        proposal,
        exhibits,
        entries,
        page_counts,
        observed,
    )
    filing = await entity(
        "Filing",
        title=answer.title,
        kind="requete",
        revision_number="1",
        body=literal_body,
    )
    await link("CaseFilings", source=case, proceeding=proceeding, target=filing)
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
        exhibit_checks=pins,
        consulted_pages=pages,
    )
    draft = await prepare_pleading(app.store, selection)
    if (
        draft.variables["number"]
        or draft.literal_body != literal_body
        or draft.variables["relief"] != answer.relief
        or not draft.variables["body"]
    ):
        raise ValueError("Unexpected pleading projection")
    assessed = {
        row.instance_id: row.body.documents
        for row in saved
        if row.instance_id in position_ids
    }
    gaps = compare_sources(
        draft,
        tuple(bindings),
        {
            ground.point: assessed[key]
            for ground, key in zip(answer.grounds, position_ids, strict=True)
            if ground.point
        },
        library.aliases(),
    )
    return Saved(
        case,
        selection,
        tuple(saved),
        draft.variables["body"],
        position_ids,
        literal_body,
        gaps,
    )
