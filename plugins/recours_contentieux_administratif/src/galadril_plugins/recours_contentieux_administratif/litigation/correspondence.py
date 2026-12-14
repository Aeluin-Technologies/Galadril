"""Prepare the owner-only registry letter without disclosing identity to a model."""

from collections.abc import Awaitable
from dataclasses import dataclass, field
from datetime import date
from typing import Protocol

from galadril_plugin_sdk.instances import (
    DefinitionPin,
    Instance,
    InstanceContext,
    InstanceSearch,
)


class CaseRecords(Protocol):
    """The authenticated SDK store supplies fresh, bounded owner projections."""

    def search(
        self, query: InstanceSearch
    ) -> Awaitable[tuple[Instance, ...]]: ...

    def context(self, instance_id: str) -> Awaitable[InstanceContext]: ...


@dataclass(frozen=True, slots=True)
class Source:
    """Immutable evidence for the values and the links used by the draft."""

    instance_id: str
    revision: int
    definition: DefinitionPin
    documents: tuple[str, ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class RegistryLetter:
    """Only these ordinary variables go to dossier.json alongside vault handles."""

    case_id: str = field(repr=False)
    proceeding_id: str = field(repr=False)
    filing_id: str = field(repr=False)
    signed_on: date
    workspace_id: str = field(repr=False)
    installation_id: str = field(repr=False)
    tenant_id: str = field(repr=False)
    actor_id: str = field(repr=False)
    variables: dict[str, str] = field(repr=False)
    sources: tuple[Source, ...] = field(repr=False)


def _one(records: tuple[Instance, ...]) -> Instance:
    if len(records) != 1 or records[0].state != "active":
        raise ValueError("Missing or ambiguous letter source")
    return records[0]


def _entity(context: InstanceContext, symbol: str, identifier: str) -> Instance:
    return _one(
        tuple(
            row
            for row in context.instances
            if row.instance_id == identifier
            and row.definition.ontology_id == "law.socle"
            and row.definition.kind == "entity"
            and row.definition.symbol == symbol
        )
    )


def _link(
    context: InstanceContext,
    symbol: str,
    source: str,
    target: str | None = None,
) -> Instance:
    return _one(
        tuple(
            row
            for row in context.instances
            if row.definition.ontology_id == "law.socle"
            and row.definition.symbol == symbol
            and row.definition.kind == "relation"
            and row.body.roles.get("source") == (source,)
            and (target is None or target in row.body.roles.get("target", ()))
        )
    )


def _text(row: Instance, key: str) -> str:
    value = row.body.fields.get(key)
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.encode()) > 32768
    ):
        raise ValueError("Invalid letter field")
    return value


async def prepare_letter(
    store: CaseRecords,
    *,
    case_id: str,
    proceeding_id: str,
    filing_id: str,
    signed_on: date,
) -> RegistryLetter:
    """Resolve the selected correspondence, proceeding and court through current grants.

    The caller supplies a trusted owner store, never a model projection. A
    partial neighborhood cannot substitute an unrelated filing or jurisdiction.
    The returned draft requires human review and separate compilation authority.
    """
    context = await store.context(case_id)
    case = _entity(context, "Case", case_id)
    proceeding = _entity(context, "Proceeding", proceeding_id)
    filing = _entity(context, "Filing", filing_id)
    membership = _link(context, "CaseProceedings", case_id, proceeding_id)
    attachment = _link(context, "CaseFilings", case_id, filing_id)
    if (
        attachment.body.roles.get("proceeding") != (proceeding_id,)
        or _text(filing, "kind") != "courrier"
    ):
        raise ValueError("Select a registry letter from this proceeding")

    venue = await store.context(proceeding_id)
    if _entity(venue, "Proceeding", proceeding_id) != proceeding:
        raise ValueError("Proceeding changed during review")
    jurisdiction = _link(venue, "ProceedingCourt", proceeding_id)
    # Context can omit whole edges. Search exhausts authorized matches or
    # fails closed on its scan budget. A second result disproves uniqueness.
    venues = await store.search(
        InstanceSearch(
            symbol="ProceedingCourt", related_to=proceeding_id, limit=2
        )
    )
    if _one(venues) != jurisdiction:
        raise ValueError("Jurisdiction changed during review")
    courts = jurisdiction.body.roles.get("target", ())
    if len(courts) != 1:
        raise ValueError("Select a unique registry")
    court = _entity(venue, "Court", courts[0])
    rows = (
        case,
        membership,
        proceeding,
        attachment,
        filing,
        jurisdiction,
        court,
    )
    current = await store.context(case_id)
    if not all(
        row in current.instances
        for row in (case, membership, proceeding, attachment, filing)
    ):
        raise ValueError("Filing changed during review")
    return RegistryLetter(
        case_id=case_id,
        proceeding_id=proceeding_id,
        filing_id=filing_id,
        signed_on=signed_on,
        workspace_id=case.workspace_id,
        installation_id=case.installation_id,
        tenant_id=case.tenant_id,
        actor_id=case.actor_id,
        variables={
            "court": _text(court, "name"),
            "registry_address": _text(court, "postal_address"),
            "number": _text(proceeding, "number"),
            "subject": _text(filing, "title"),
            "body": _text(filing, "body"),
            "document_date": signed_on.strftime("%d/%m/%Y"),
        },
        sources=tuple(
            Source(
                row.instance_id,
                row.revision,
                row.definition,
                row.body.documents,
            )
            for row in rows
        ),
    )
