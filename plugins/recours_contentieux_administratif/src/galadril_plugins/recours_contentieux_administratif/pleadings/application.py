"""Resolve, review and refresh a single authorized pleading."""

from dataclasses import dataclass
from datetime import date

from galadril_plugin_sdk.instances import InstanceId
from galadril_plugins.recours_contentieux_administratif.litigation.correspondence import (
    Source,
)
from galadril_plugins.recours_contentieux_administratif.litigation.letter_request import (
    LetterBindings,
    document_request,
)
from galadril_plugins.recours_contentieux_administratif.pleadings.details import (
    challenged,
    check_pleading_text,
    chronology,
    inventory,
    parties,
    references,
    subject_line,
)
from galadril_plugins.recours_contentieux_administratif.pleadings.graph import (
    Evidence,
    PleadingRecords,
    one,
    role,
    text,
)
from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Selection(BaseModel):
    """The signer confirms the place independently of the court and private address."""

    model_config = ConfigDict(
        frozen=True, strict=True, extra="forbid", hide_input_in_errors=True
    )
    case_id: InstanceId
    proceeding_id: InstanceId
    filing_id: InstanceId
    author_id: InstanceId
    signed_on: date
    signature_city: str | None = Field(
        default=None,
        max_length=128,
        pattern=r"^\p{L}(?:[\p{L}\p{M}0-9 .’'()-]*[\p{L}\p{M}0-9.)])?$",
    )


@dataclass(frozen=True, slots=True, repr=False)
class Pleading:
    """Confidential review material for the signing user only."""

    selection: Selection
    workspace_id: str
    installation_id: str
    tenant_id: str
    actor_id: str
    variables: dict[str, str]
    sources: tuple[Source, ...]


async def prepare_pleading(
    store: PleadingRecords, selection: Selection
) -> Pleading:
    """Resolve the selected filing, parties, relief, authorities and exhibits.

    Uses an authenticated owner session. The filing body contains only
    reviewed plain text. The template supplies structure and signature.
    """
    evidence = Evidence(store)
    case = await evidence.entity(selection.case_id, "Case")
    proceeding_id = selection.proceeding_id
    filing_id = selection.filing_id
    one(
        await evidence.links(
            "CaseProceedings", target=proceeding_id, source=case.instance_id
        )
    )
    one(
        await evidence.links(
            "CaseFilings",
            target=filing_id,
            source=case.instance_id,
            proceeding=proceeding_id,
        )
    )
    proceeding = await evidence.entity(proceeding_id, "Proceeding")
    filing = await evidence.entity(filing_id, "Filing")
    venue = one(await evidence.links("ProceedingCourt", source=proceeding_id))
    court = await evidence.entity(role(venue, "target"), "Court")
    details = await parties(
        evidence, proceeding_id, selection.author_id, filing
    )
    acts = await evidence.targets(
        "ProceedingContestedActs", "ContestedAct", source=proceeding_id
    )
    scope = {
        "filing": filing_id,
        "source": case.instance_id,
        "proceeding": proceeding_id,
    }
    exhibits = await evidence.targets("CaseExhibits", "Exhibit", **scope)
    positions = await evidence.targets(
        "CasePositions", "Position", **scope, party=selection.author_id
    )
    if not positions:
        raise ValueError("Missing author relief")
    relief = dict.fromkeys(text(position, "relief") for position in positions)
    contested = challenged(acts, details["procedure"])
    subject = subject_line(text(filing, "title"), acts, details["procedure"])
    variables = {
        **details,
        "court": text(court, "name"),
        "number": text(proceeding, "number", optional=True),
        "signature_city": selection.signature_city or "",
        "document_date": selection.signed_on.strftime("%d/%m/%Y"),
        "contested": contested,
        "subject": subject,
        "body": text(filing, "body"),
        "facts": chronology(
            await evidence.targets("CaseTimeline", "TimelineEntry", **scope),
            exhibits,
        ),
        "exhibits": inventory(exhibits, initial=details["nature"] == "requete"),
        "references": await references(
            evidence,
            positions,
            case.instance_id,
            proceeding_id,
            selection.signed_on,
        ),
        "relief": "\n\n".join(relief),
    }
    check_pleading_text(variables)
    return Pleading(
        selection,
        case.workspace_id,
        case.installation_id,
        case.tenant_id,
        case.actor_id,
        variables,
        evidence.sources(),
    )


async def reviewed_pleading(
    store: PleadingRecords, reviewed: Pleading, bindings: LetterBindings
) -> dict[str, JsonValue]:
    """Re-authorize every selected source before submitting to the owner vault endpoint.

    Bindings refer to the installed pleadings.json template and case-scoped
    signatory handles. Neither this request nor its preview is model input.
    """
    fresh = await prepare_pleading(store, reviewed.selection)
    if reviewed != fresh:
        raise ValueError("Review updated pleading sources before compilation")
    return await document_request(
        fresh.selection.case_id,
        fresh.sources,
        fresh.workspace_id,
        fresh.variables,
        bindings,
    )
