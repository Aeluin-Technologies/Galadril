"""Persist only authenticated Pengolo proposals, using host-selected identities."""

from dataclasses import dataclass
from datetime import date

from business_library import Library
from business_submission import Draft
from galadril_plugin_sdk.instances import Instance, InstanceBody
from galadril_plugins.recours_contentieux_administratif.pleadings import (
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


async def persist(
    app: ApplicationSession, answer: Draft, library: Library, signed_on: date
) -> Saved:
    """Resolve each exhibit against the current actor's approved original bytes."""
    by_key = {
        key: file for file, key in library.mail.items() if key in answer.ranking
    }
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
                    answer.ranking
                )
            )
        ):
            raise ValueError("Unbound document")
        by_key[key] = library.files[key]
    saved: list[Instance] = []

    async def entity(
        symbol: str, *, documents: tuple[str, ...] = (), **fields: JsonValue
    ) -> Instance:
        result = await app.create(
            symbol, InstanceBody(fields=fields, documents=documents)
        )
        saved.append(result)
        return result

    async def link(
        symbol: str, **roles: Instance | tuple[Instance, ...]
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
        saved.append(await app.create(symbol, body))

    case = await entity("Case", title=answer.title)
    proceeding = await entity("Proceeding", procedure="exces_pouvoir")
    await link("CaseProceedings", source=case, target=proceeding)
    court = await entity(
        "Court", name=answer.court, postal_address=answer.court_address
    )
    await link("ProceedingCourt", source=proceeding, target=court)
    claimant = await entity("Party", name=answer.claimant)
    respondent = await entity("Party", name=answer.respondent)
    for symbol, who, capacity in (
        ("ProceedingClaimants", claimant, "requérante"),
        ("ProceedingDefendants", respondent, "défenderesse"),
    ):
        await link(symbol, source=proceeding, target=who)
        role = await entity("Participation", quality=capacity)
        await link(
            "Appearance", participant=who, capacity=role, proceeding=proceeding
        )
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
    for event in answer.events:
        sources = tuple(by_key[key] for key in event.sources)
        fact = await entity(
            "FactAssessment",
            statement=event.statement,
            status="alleged",
            rationale=" ".join(event.sources),
            documents=sources,
        )
        await link("CaseFacts", source=case, proceeding=proceeding, target=fact)
        entry = await entity(
            "TimelineEntry",
            occurred_on=event.date,
            description=event.statement,
            kind="other",
            documents=sources,
        )
        await link(
            "CaseTimeline", source=case, proceeding=proceeding, target=entry
        )
    selection = Selection(
        case_id=case.instance_id,
        proceeding_id=proceeding.instance_id,
        filing_id=filing.instance_id,
        author_id=claimant.instance_id,
        signed_on=signed_on,
    )
    draft = await prepare_pleading(app.store, selection)
    if (
        draft.variables["number"]
        or draft.variables["body"] != answer.discussion
    ):
        raise ValueError("Unexpected pleading projection")
    return Saved(case, selection, tuple(saved))
