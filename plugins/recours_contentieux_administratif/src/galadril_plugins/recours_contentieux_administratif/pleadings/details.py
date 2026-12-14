"""Translate one procedural record into ordinary text for recoursadmin."""

import re
from datetime import date

from galadril_plugin_sdk.instances import Instance
from galadril_plugins.recours_contentieux_administratif.litigation.dossier import (
    PartyKind,
)
from galadril_plugins.recours_contentieux_administratif.pleadings.graph import (
    Evidence,
    one,
    role,
    text,
)

_PROCEDURES = {
    "fond": "fond",
    "exces_pouvoir": "rep",
    "exces_de_pouvoir": "rep",
    "plein_contentieux": "plein-contentieux",
    "refere_suspension": "suspension",
    "refere_liberte": "liberte",
    "refere_mesures_utiles": "mesures-utiles",
    "refere_modification": "modification",
    "appel": "appel",
    "cassation": "cassation",
    "autre": "autre",
}

_BRIEFS = {
    "defense",
    "duplique",
    "replique",
    "recapitulatif",
    "observations",
    "complementaire",
}


def document_type(
    proceeding: Instance, filing: Instance, defendant: bool
) -> dict[str, str]:
    """Restrict values interpreted by the class to its finite vocabulary."""
    procedure = _PROCEDURES.get(text(proceeding, "procedure"))
    kind = text(filing, "kind")
    if procedure is None or kind not in _BRIEFS | {"requete"}:
        raise ValueError("Unsupported proceeding or filing")
    if (defendant and kind in {"requete", "replique"}) or (
        not defendant and kind in {"defense", "duplique"}
    ):
        raise ValueError("Incompatible filing and procedural capacity")
    return {
        "procedure": procedure,
        "nature": "requete" if kind == "requete" else "memoire",
        "brief": "" if kind == "requete" else kind,
        "position": "defendeur" if defendant else "requerant",
    }


async def _representation(
    evidence: Evidence, appearance: Instance, mode: str, kind: PartyKind | None
) -> str:
    """Never infer personal appearance from the absence of an agent."""
    linked = appearance.body.roles.get("representative")
    if mode == "self_represented":
        if linked:
            raise ValueError("Conflicting personal representation")
        return (
            "agissant en son nom propre, sans avocat"
            if kind is PartyKind.NATURAL
            else ""
        )
    if not linked and mode in {"", "other"}:
        return ""
    representative = await evidence.entity(
        role(appearance, "representative"), "Party"
    )
    name = text(representative, "name")
    match mode:
        case "counsel":
            return "ayant pour avocat " + name
        case "agent":
            return "ayant pour mandataire " + name
        case "statutory_representative":
            if kind is PartyKind.LEGAL:
                return "représentée par " + name
            return "ayant pour représentant légal " + name
        case "" | "other":
            return "représentation par " + name
        case _:
            raise ValueError("Invalid representation")


async def _capacity(
    evidence: Evidence,
    appearance: Instance,
    *,
    opponent: bool,
    address: str,
    kind: PartyKind | None,
) -> str:
    capacity = await evidence.entity(
        role(appearance, "capacity"), "Participation"
    )
    quality = text(capacity, "quality")
    if opponent and quality.casefold() in {
        "partie défenderesse",
        "défenderesse",
        "défendeur",
    }:
        quality = ""
    mode = text(capacity, "representation", optional=True)
    representation = await _representation(evidence, appearance, mode, kind)
    intro = kind.address_intro if kind else ""
    location = " ".join(filter(None, (intro, address))) if address else ""
    return ", ".join(filter(None, (quality, location, representation)))


async def parties(
    evidence: Evidence, proceeding: str, author: str, filing: Instance
) -> dict[str, str]:
    """Resolve the signing side and keep the signatory's identity out of plain variables."""
    claimants = await evidence.targets(
        "ProceedingClaimants", "Party", source=proceeding
    )
    defendants = await evidence.targets(
        "ProceedingDefendants", "Party", source=proceeding
    )
    claimant_ids = {row.instance_id for row in claimants}
    defendant_ids = {row.instance_id for row in defendants}
    if (
        not claimants
        or not defendants
        or claimant_ids & defendant_ids
        or author not in claimant_ids | defendant_ids
    ):
        raise ValueError("Incomplete or conflicting party roles")
    appearances = await evidence.links("Appearance", proceeding=proceeding)
    defendant = author in defendant_ids
    details = document_type(
        await evidence.entity(proceeding, "Proceeding"), filing, defendant
    )
    for side, members in (
        ("coparties", defendants if defendant else claimants),
        ("opponents", claimants if defendant else defendants),
    ):
        descriptions: list[str] = []
        for party in members:
            appearance = one(
                tuple(
                    item
                    for item in appearances
                    if role(item, "participant") == party.instance_id
                )
            )
            if author in appearance.body.roles.get("representative", ()):
                raise ValueError("Cannot publish signatory as representative")
            value = text(party, "party_kind", optional=True)
            kind = PartyKind(value) if value else None
            quality = await _capacity(
                evidence,
                appearance,
                opponent=side == "opponents",
                kind=kind,
                address=""
                if party.instance_id == author
                else text(party, "public_postal_address", optional=True),
            )
            if party.instance_id == author:
                details["quality"] = quality
                details["address_intro"] = kind.address_intro if kind else ""
            else:
                descriptions.append(
                    ", ".join(filter(None, (text(party, "name"), quality)))
                )
        details[side] = ". ".join(descriptions)
    return details


def _date(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        raise ValueError("Invalid source date") from None
    if parsed.isoformat() != value:
        raise ValueError("Noncanonical source date")
    return parsed


def challenged(acts: tuple[Instance, ...], procedure: str) -> str:
    """Require the challenged act for annulment and suspension requests."""
    if not acts and procedure in {"rep", "suspension"}:
        raise ValueError("Missing contested act")
    labels: list[str] = []
    for act in acts:
        title = text(act, "title")
        on = text(act, "date", optional=True)
        if on:
            day = _date(on)
            if not _has_date(title, day):
                title += day.strftime(" du %d/%m/%Y")
        labels.append(title)
    return ". ".join(labels)


def subject_line(title: str, acts: tuple[Instance, ...], procedure: str) -> str:
    """Complete an existing subject without appending another copy of a dated act."""
    missing: list[str] = []
    for act in acts:
        name = text(act, "title")
        on = text(act, "date", optional=True)
        if name.casefold() not in title.casefold():
            missing.append(challenged((act,), procedure))
        elif on and not _has_date(title, _date(on)):
            title += f" (acte du {_written_date(_date(on))})"
    return " — ".join((title, *missing))


_WORK_REFERENCE = re.compile(r"(?<!\w)[MD][0-9]{2}(?!\w)", re.IGNORECASE)
_FILE_LABEL = re.compile(
    r"(?i)(?:\.(?:docx?|png|pdf|jpe?g|eml|odt)$|^pièce\s+(?:n[°ºo]?\s*)?\d+\b|^(?:scan|img|dsc)[ _-]*\d)"
)
_VAGUE_AMOUNT = re.compile(
    r"(?i)\bune somme (?:au titre|à déterminer|non (?:chiffrée|précisée))\b"
)


def check_pleading_text(variables: dict[str, str]) -> None:
    """Fail before review and compilation. Never rewrite a signed request silently."""
    for name in ("subject", "contested", "facts", "body", "relief", "exhibits"):
        if _WORK_REFERENCE.search(variables[name]):
            raise ValueError(f"Unresolved working reference in {name}")
    if _VAGUE_AMOUNT.search(" ".join(variables["relief"].split())):
        raise ValueError("Unspecified monetary request")


def inventory(exhibits: tuple[Instance, ...], *, initial: bool) -> str:
    """Accept only a continuous inventory, retaining numbering in later submissions."""
    labels: dict[int, str] = {}
    for exhibit in exhibits:
        if not exhibit.body.documents:
            raise ValueError("Exhibit requires a live Library attachment")
        raw = text(exhibit, "number")
        if not re.fullmatch(r"[1-9][0-9]{0,3}", raw) or int(raw) in labels:
            raise ValueError("Invalid exhibit number")
        title = text(exhibit, "title")
        if _FILE_LABEL.search(title.strip()):
            raise ValueError("Expected a descriptive exhibit title")
        labels[int(raw)] = title
    start = 1 if initial else min(labels, default=1)
    if sorted(labels) != list(range(start, start + len(labels))):
        raise ValueError("Discontinuous inventory")
    return "\n\n".join(
        f"{number}. {labels[number]}" for number in sorted(labels)
    )


_MONTHS = (
    "janvier",
    "février",
    "mars",
    "avril",
    "mai",
    "juin",
    "juillet",
    "août",
    "septembre",
    "octobre",
    "novembre",
    "décembre",
)


def _written_date(day: date) -> str:
    return f"{day.day} {_MONTHS[day.month - 1]} {day.year}"


def _has_date(value: str, day: date) -> bool:
    return any(
        re.search(r"(?<!\d)" + re.escape(label) + r"(?!\d)", value.casefold())
        for label in (
            _written_date(day),
            day.strftime("%d/%m/%Y"),
            day.isoformat(),
        )
    )


def _sentence(description: str, day: date) -> str:
    if _has_date(description, day):
        return description
    article = re.match(
        "^(?:Les?|La|Une?|Des|Ce|Cette|Ces|Au|Du|En|Il|Elle)\\b|^[LD][’']",
        description,
    )
    if article:
        description = description[0].lower() + description[1:]
    return f"Le {_written_date(day)}, {description}"


def chronology(
    entries: tuple[Instance, ...], exhibits: tuple[Instance, ...]
) -> str:
    """Bind the first cited filed original to each dated paragraph, without inferring facts."""
    numbers: dict[str, str] = {}
    for exhibit in exhibits:
        for document in exhibit.body.documents:
            number = text(exhibit, "number")
            if numbers.setdefault(document, number) != number:
                raise ValueError("Ambiguous filed original")
    paragraphs: list[str] = []
    for entry in sorted(
        entries,
        key=lambda row: (
            text(row, "occurred_on"),
            text(row, "description"),
            row.instance_id,
        ),
    ):
        day = _date(text(entry, "occurred_on"))
        description = text(entry, "description")
        if not entry.body.documents:
            raise ValueError("Missing timeline evidence")
        source = next(
            (numbers[key] for key in entry.body.documents if key in numbers),
            "0",
        )
        paragraphs.append(f"{source}|{_sentence(description, day)}")
    return "\n\n".join(paragraphs)


async def _citations(
    evidence: Evidence, note: Instance, signed_on: date
) -> set[str]:
    verified = _date(text(note, "verified_on"))
    applicable = _date(text(note, "applicable_on"))
    if verified > signed_on:
        raise ValueError("Unchecked authority on signature date")
    source = f"{text(note, 'source_id')} (version {text(note, 'source_version')}, au {applicable:%d/%m/%Y})"
    citations: set[str] = set()
    for link in await evidence.links(
        "AuthorityTreatment", research=note.instance_id
    ):
        citation = await evidence.entity(
            role(link, "citation"), "AuthorityCitation"
        )
        await evidence.entity(role(link, "jurisdiction"), "LegalOrder")
        if _date(text(citation, "assessed_on")) > signed_on:
            raise ValueError("Unreviewed citation on signature date")
        citations.add(
            f"{text(citation, 'citation')}, {text(citation, 'locator')} — {source}"
        )
    return citations or {source}


async def references(
    evidence: Evidence,
    positions: tuple[Instance, ...],
    case: str,
    proceeding: str,
    signed_on: date,
) -> str:
    """Print verified source identifiers for the selected positions, never the analyst's notes."""
    citations: set[str] = set()
    for position in positions:
        notes = await evidence.targets(
            "CaseResearch",
            "ResearchNote",
            position=position.instance_id,
            source=case,
            proceeding=proceeding,
        )
        for note in notes:
            citations.update(await _citations(evidence, note, signed_on))
    return "\n\n".join(sorted(citations))
