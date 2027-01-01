"""Expand trial-local citations without allowing the writer to change retrieval."""

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Literal, TypedDict, TypeIs

_AUTHORITY_ANCHOR = re.compile(r"\[a([1-9][0-9]?)\]")
_REFERENCE = re.compile(r"(?<!\w)[MD][0-9]{2,3}(?!\w)", re.IGNORECASE)


class LateConsultation(TypedDict):
    """One append after handoff, with the last observed digest for that version."""

    identifier: str
    fingerprint: str
    source: str
    seen_in_analysis: bool
    changed_source: bool


def consultation_delta(
    initial: tuple[tuple[str, str], ...],
    final: tuple[tuple[str, str], ...],
    before: dict[str, str],
    after: dict[str, str],
) -> list[LateConsultation]:
    """Audit the append-only catalog without granting new citation rights.

    Docker logs are bounded. Prior receipts may have rolled off, but a new
    append requires a matching final receipt. Repeated reads of one version
    share the last observed source digest, not a per-call content attestation.
    """
    if (
        final[: len(initial)] != initial
        or {digest for _, digest in initial} != before.keys()
        or {digest for _, digest in final} != before.keys() | after.keys()
    ):
        raise ValueError("Inconsistent official catalog history")
    result: list[LateConsultation] = []
    for key, digest in final[len(initial) :]:
        source = after.get(digest)
        if source is None or not re.fullmatch("[0-9a-f]{64}", source):
            raise ValueError("Missing final consultation receipt")
        result.append(
            LateConsultation(
                identifier=key,
                fingerprint=digest,
                source=source,
                seen_in_analysis=digest in before,
                changed_source=digest in before and before[digest] != source,
            )
        )
    return result


def research_gap(
    delivered: set[str], links: dict[str, list[str]]
) -> Literal["evidence_not_delivered", "unbound_source"] | None:
    """Distinguish no received passage from no verified link to the matter."""
    if not delivered:
        return "evidence_not_delivered"
    if not links or any(
        not aliases or not delivered.issuperset(aliases)
        for aliases in links.values()
    ):
        return "unbound_source"
    return None


def writing_contract(template: str, eligible: dict[str, str]) -> str:
    """Constrain large directories without copying them into every argument.

    Presentation narrows the format only. Both scoring and persistence still
    reject any key absent from the authorized, evidence-bound directory.
    """
    if not eligible or not all(
        re.fullmatch(r"(?:LEGIARTI|CETATEXT|JURITEXT)[0-9]{12}", key)
        for key in eligible
    ):
        raise ValueError("Invalid writing directory")
    choice = "enum:" + "|".join(sorted(eligible))
    shape = template.replace('"official"', json.dumps(choice))
    if len(eligible) > 32 or len(shape.partition("\n")[2]) > 2000:
        prefixes = "|".join(sorted({key[:-12] for key in eligible}))
        shape = template.replace(
            '"official"', json.dumps(f"serial:{prefixes}:12")
        )
    if shape == template or len(shape.partition("\n")[2]) > 2000:
        raise ValueError("Invalid writing contract")
    return shape


def supplemental_keys(
    before: dict[str, str], current: dict[str, str]
) -> set[str]:
    """Project only new local document keys from the reauthorized, append-only scope."""
    if (
        not before.items() <= current.items()
        or len(set(current.values())) != len(current)
        or any(not re.fullmatch(r"[MD][0-9]{2,3}", key) for key in current)
    ):
        raise ValueError("Changed evidence directory")
    return {
        key for key in current.keys() - before.keys() if key.startswith("D")
    }


def attachment_prompt(links: dict[str, list[str]]) -> str:
    """Expose the opaque lookup keys only. A pointer never substantiates a claim."""
    if not links:
        return ""
    if sum(map(len, links.values())) > 512 or any(
        not re.fullmatch(r"M[0-9]{2,3}", parent)
        or not documents
        or len(set(documents)) != len(documents)
        or any(not re.fullmatch(r"D[0-9]{2,3}", key) for key in documents)
        for parent, documents in links.items()
    ):
        raise ValueError("Invalid attachment leads")
    return (
        "\nPièces jointes à retrouver par document_search, sans présumer leur lecture : "
        + json.dumps(links, sort_keys=True, separators=(",", ":"))
        + ". Vérifie le passage et la page de l’original. Si le courriel seul étaye un fait, réserve-le à la revue privée ou explicite la limite probatoire."
    )


def writing_directory(
    source_sets: dict[str, set[str]],
    aliases: dict[str, str],
    delivered: set[str],
) -> dict[str, list[str]]:
    """Project verified authority links using only delivered, local aliases.

    The caller must reauthorize the working graph immediately before use.
    A lead or a supplemental match cannot grant a link to a research note.
    """
    if len(set(aliases.values())) != len(aliases) or any(
        not re.fullmatch(r"[MD][0-9]{2,3}", key) for key in aliases
    ):
        raise ValueError("Invalid local evidence directory")
    visible = {
        file: alias for alias, file in aliases.items() if alias in delivered
    }
    directory: dict[str, list[str]] = {}
    for authority, files in source_sets.items():
        matches = sorted(visible[file] for file in files if file in visible)
        if matches:
            directory[authority] = matches
    return directory


def _record(value: object) -> TypeIs[dict[str, object]]:
    return isinstance(value, dict)


def _array(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _review_text(value: object) -> str:
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 512
        or not any(c.isalnum() for c in value)
        or not " ".join(value.split()).isprintable()
    ):
        raise ValueError("Invalid review text")
    return value


@dataclass(frozen=True, slots=True)
class MandateItem:
    """An owner-authorized objective, independent of the writer's disposition."""

    key: str
    kind: str
    objective: str = field(repr=False)

    def __post_init__(self) -> None:
        if not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9._-]{0,63}", self.key
        ) or self.kind not in ("principal", "subsidiary", "accessory"):
            raise ValueError("Invalid mandate item")
        _review_text(self.objective)


def dump_mandate(mandate: tuple[MandateItem, ...]) -> list[dict[str, str]]:
    """Freeze the ordered scope provided by the owner before drafting."""
    if not 1 <= len(mandate) <= 12 or len(
        {item.key for item in mandate}
    ) != len(mandate):
        raise ValueError("Invalid mandate")
    return [
        {"key": item.key, "kind": item.kind, "objective": item.objective}
        for item in mandate
    ]


def mandate_context(
    mission: str, phase: str, mandate: tuple[MandateItem, ...]
) -> str:
    """Supply the same validated objectives before research and after the source freeze."""
    encoded = json.dumps(
        dump_mandate(mandate), ensure_ascii=False, separators=(",", ":")
    )
    return f"{mission}\n\n{phase}\nMandat autorisé\n{encoded}"


def parse_mandate(value: object) -> tuple[MandateItem, ...]:
    """Recover only a sealed owner scope in the standard-library-only judge."""
    if not _array(value) or not 1 <= len(value) <= 12:
        raise ValueError("Invalid mandate")
    result: list[MandateItem] = []
    for row in value:
        if not _record(row) or set(row) != {"key", "kind", "objective"}:
            raise ValueError("Invalid mandate item")
        result.append(
            MandateItem(
                _review_text(row["key"]),
                _review_text(row["kind"]),
                _review_text(row["objective"]),
            )
        )
    mandate = tuple(result)
    dump_mandate(mandate)
    return mandate


def _dispositions(
    proposal: dict[str, object],
    mandate: tuple[MandateItem, ...],
) -> list[dict[str, str]]:
    items = dump_mandate(mandate)
    rows = proposal.get("decisions")
    requests = proposal.get("relief")
    if not _array(rows) or len(rows) != len(items) or not _array(requests):
        raise ValueError("Incomplete review")
    decisions: list[dict[str, str]] = []
    retained = 0
    for item, row in zip(items, rows, strict=True):
        if not _record(row) or set(row) != {
            "key",
            "outcome",
            "request",
            "reason",
        }:
            raise ValueError("Invalid disposition")
        outcome = row["outcome"]
        if (
            row["key"] != item["key"]
            or not isinstance(outcome, str)
            or outcome not in ("retain", "dismiss", "defer")
        ):
            raise ValueError("Unbound disposition")
        if outcome == "retain":
            retained += 1
        request = str(retained) if outcome == "retain" else ""
        if row["request"] != request:
            raise ValueError("Mismatched request")
        reason = _review_text(row["reason"])
        if _REFERENCE.search(reason) or re.search(r"(?i)[a-f0-9]{64}", reason):
            raise ValueError("Reference cannot justify a decision")
        decisions.append(
            {
                **item,
                "outcome": outcome,
                "request": request,
                "reason": reason,
            }
        )
    if retained != len(requests):
        raise ValueError("Inconsistent request inventory")
    return decisions


def _prose(value: object, *, inline: bool = False) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or _REFERENCE.search(value)
        or "||" in value
        or "[piece:" in value
        or (not inline and re.search(r"\[[ap](?![a-z])", value))
        or any(
            tag in value
            for tag in (
                "[moyen]",
                "[recevabilite]",
                "[interne]",
                "[externe]",
                "[accessoires]",
            )
        )
    ):
        raise ValueError("Invalid discussion paragraph")
    return value.strip()


def cite(value: object, labels: dict[str, str] | None) -> str:
    """Replace only explicit, verified version keys and reject unbound citations."""
    if _record(value):
        basis = value.get("basis")
        if (
            labels is None
            or set(value) != {"body", "basis"}
            or not _array(basis)
            or not 1 <= len(basis) <= 3
        ):
            raise ValueError("Missing legal reference")
        keys: list[str] = []
        for key in basis:
            if not isinstance(key, str) or key not in labels or key in keys:
                raise ValueError("Unbound legal reference")
            keys.append(key)
        body = _prose(value["body"], inline=True)
        if "[[" in body or "]]" in body:
            raise ValueError("Mixed citation formats")
        if re.search(r"\[a\d", body):
            placed: set[int] = set()

            def anchor(match: re.Match[str]) -> str:
                index = int(match.group(1))
                if not 1 <= index <= len(keys):
                    raise ValueError("Invalid authority offset")
                placed.add(index)
                return "[[" + keys[index - 1] + "]]"

            value = _AUTHORITY_ANCHOR.sub(anchor, body)
            if len(placed) != len(keys) or re.search(r"\[a\d", value):
                raise ValueError("Incomplete authority placement")
        else:
            value = (
                body.removesuffix(".")
                + " "
                + " ".join("[[" + key + "]]" for key in keys)
                + "."
            )
    text = _prose(value, inline=True)
    if re.search(r"\[a(?![a-z])", text):
        raise ValueError("Invalid authority offset")
    if labels is None:
        return text

    def expand(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in labels:
            raise ValueError("Unknown official reference")
        return "(" + labels[key] + ")"

    printed, count = re.subn(
        r"\[\[((?:LEGIARTI|CETATEXT|JURITEXT)\d{12})\]\]", expand, text
    )
    if not count or any(
        tag in printed
        for tag in ("[[", "]]", "LEGIARTI", "CETATEXT", "JURITEXT")
    ):
        raise ValueError("Incomplete legal basis")
    return printed


def _placements(
    section: str, paragraph: int, point: object, labels: dict[str, str]
) -> list[dict[str, object]]:
    if not _record(point):
        raise ValueError("Missing supported proposition")
    body, basis = point.get("body"), point.get("basis")
    if not isinstance(body, str) or not _array(basis):
        raise ValueError("Invalid proposition")
    cite({"body": body, "basis": basis}, labels)
    anchors = list(_AUTHORITY_ANCHOR.finditer(body))
    if not anchors or not any(c.isalpha() for c in body[: anchors[0].start()]):
        raise ValueError("Missing proposition anchor")
    return [
        {
            "section": section,
            "paragraph": paragraph,
            "authority": basis[int(match.group(1)) - 1],
            "offset": match.start(),
        }
        for match in anchors
    ]


def review_decisions(
    proposal: object,
    mandate: tuple[MandateItem, ...],
    labels: dict[str, str],
) -> dict[str, object]:
    """Bind all objectives and explicit authority occurrences to the original answer.

    Paragraphs and retained requests are one-based ordinals. Offsets count
    Unicode code points in the unmodified body, before expansion. The ledger
    records what the author asserted. Legal fit still requires independent review.
    """
    if not _record(proposal) or "mandate" in proposal:
        raise ValueError("Invalid review proposal")
    decisions = _dispositions(proposal, mandate)
    placements = _placements(
        "admissibility", 1, proposal.get("admissibility"), labels
    )
    for section in ("external", "internal", "ancillary"):
        rows = proposal.get(section)
        if not _array(rows):
            raise ValueError("Missing discussion section")
        for index, row in enumerate(rows, 1):
            placements.extend(_placements(section, index, row, labels))
    return {
        "decisions": decisions,
        "placements": placements,
        "unresolved_objectives": [
            item["key"] for item in decisions if item["outcome"] != "retain"
        ],
    }


def _discussion(
    result: dict[str, object], labels: dict[str, str] | None
) -> str:
    paragraphs = [
        "[recevabilite]",
        cite(result.pop("admissibility", None), labels),
    ]
    for key, label in (("external", "externe"), ("internal", "interne")):
        grounds = result.pop(key, None)
        if not _array(grounds):
            raise ValueError("Invalid grounds")
        if grounds:
            paragraphs.append(f"[{label}]")
        for point in grounds:
            if not _record(point) or set(point) not in (
                {"heading", "body"},
                {"heading", "body", "basis"},
            ):
                raise ValueError("Missing supported ground")
            heading = _prose(point["heading"])
            if (
                not heading.startswith("Sur ")
                or not heading.replace("\u00a0", " ")
                .replace("\u202f", " ")
                .isprintable()
                or len(heading) > 180
            ):
                raise ValueError("Invalid ground heading")
            paragraphs.extend(
                (
                    "[moyen]" + heading,
                    cite(
                        {"body": point["body"], "basis": point["basis"]}
                        if "basis" in point
                        else point["body"],
                        labels,
                    ),
                )
            )
    if len(paragraphs) == 2:
        raise ValueError("Missing supported ground")
    ancillary = result.pop("ancillary", None)
    if _array(ancillary):
        if len(ancillary) > 1:
            raise ValueError("Unexpected ancillary submissions")
        ancillary = ancillary[0] if ancillary else ""
    result["review_note"] = None
    if isinstance(ancillary, str) and _REFERENCE.search(ancillary):
        result["review_note"] = ancillary
    elif ancillary != "":
        paragraphs.extend(("[accessoires]", cite(ancillary, labels)))
    return "\n\n".join(paragraphs)


def _conclusions(value: object) -> str:
    if not _array(value) or not value:
        raise ValueError("Missing requests")
    requests = [_prose(item).rstrip(" ;.") for item in value]
    if (
        len({item.casefold() for item in requests}) != len(requests)
        or not requests[0].casefold().startswith(("d’annuler ", "d'annuler "))
        or any(
            not item.casefold().startswith(("de ", "d’", "d'"))
            or "\n" in item
            or re.search(r"(?i)\bune somme au titre\b", item)
            for item in requests
        )
    ):
        raise ValueError("Invalid requests")
    return " ;\n\n".join(requests) + "."


def review_annulment_requests(
    proposal: object, mandate: tuple[MandateItem, ...]
) -> tuple[str, list[dict[str, str]]]:
    """Bind a follow-up annulment brief to the client's original instructions.

    Keep the ordered requests separate from all explanations and deferrals.
    Reopening a prior brief is never a substitute for rechecking the mandate.
    """
    if not _record(proposal) or "mandate" in proposal:
        raise ValueError("Invalid review proposal")
    decisions = _dispositions(proposal, mandate)
    return _conclusions(proposal.get("relief")), decisions


def _captioned(captions: object, used: dict[str, str]) -> dict[str, str]:
    """Accept descriptive titles only for cited originals, in first-citation order."""
    if not _array(captions) or len(captions) != len(used):
        raise ValueError("Missing or surplus exhibit titles")
    result: dict[str, str] = {}
    seen: set[str] = set()
    internal: set[str] = set()
    explicit: bool | None = None
    for row in captions:
        if not _record(row) or set(row) not in (
            {"source", "title"},
            {"source", "title", "production", "reason"},
        ):
            raise ValueError("Invalid caption")
        source = row["source"]
        title = _prose(row["title"])
        normalized = " ".join(title.split())
        if (
            not isinstance(source, str)
            or source not in used
            or source in result
            or normalized.casefold() in seen
            or len(normalized.split()) < 3
            or not 1 <= len(title) <= 180
            or not normalized.isprintable()
            or any(c in title for c in "\r\n_")
            or re.search(
                r"(?i)^pièce\s+(?:n[°ºo]?\s*)?\d+|\.(pdf|docx?|jpe?g|png|eml|odt)$",
                title,
            )
        ):
            raise ValueError("Invalid exhibit description")
        if explicit is None:
            explicit = "production" in row
        if explicit != ("production" in row):
            raise ValueError("Mixed inventory policies")
        if explicit:
            reason = _prose(row["reason"])
            if (
                row["production"] not in ("file", "internal")
                or not 1 <= len(reason) <= 512
            ):
                raise ValueError("Invalid production rationale")
            if row["production"] == "internal":
                internal.add(source)
        result[source] = title
        seen.add(normalized.casefold())
    filed = {
        source: result[source] for source in used if source not in internal
    }
    if not filed:
        raise ValueError("No exhibit selected for production")
    return filed


@dataclass(frozen=True, slots=True, repr=False)
class SubmissionPoint:
    """One position and its intended use, independent of evidentiary strength."""

    use: str
    heading: str
    body: str
    basis: tuple[str, ...]


@dataclass(frozen=True, slots=True, repr=False)
class PublicDiscussion:
    """Text and ordered legal sources for the author’s public filing only."""

    body: str
    authorities: tuple[str, ...]


def public_discussion(
    points: tuple[SubmissionPoint, ...], labels: dict[str, str]
) -> PublicDiscussion:
    """Keep the internal review and its research out of the court-facing scope.

    A concession can be part of a reply. Neither a concession nor an internal
    risk review implies that a client has withdrawn a claim. Use the independent
    mandate check for the disposition. Never trim prose to a page quota.
    """
    paragraphs: list[str] = []
    authorities: dict[str, None] = {}
    seen: set[str] = set()
    for point in points:
        if point.use not in ("answer", "support", "internal"):
            raise ValueError("Unknown use of a position")
        key = " ".join(point.body.casefold().split())
        if not key or key in seen or any(k not in labels for k in point.basis):
            raise ValueError("Unbound or duplicate position")
        seen.add(key)
        if point.use == "internal":
            continue
        heading = _prose(point.heading)
        if "\n" in heading or "\r" in heading:
            raise ValueError("Multiline heading")
        if any(
            tag in text
            for text in (heading, point.body)
            for tag in ("[[", "]]", "LEGIARTI", "CETATEXT", "JURITEXT")
        ):
            raise ValueError("Reserved reference syntax")
        if point.basis and not _AUTHORITY_ANCHOR.search(point.body):
            raise ValueError("Unplaced authority in public submission")
        # A writer's line break is a paragraph, never an invitation to rewrite it.
        prose = "\n\n".join(
            line.strip() for line in point.body.splitlines() if line.strip()
        )
        prose = re.sub(
            r"(?<=\w)\.[ \t]*(\[a[1-9]\d*\])(?=\n|$)", r" \1.", prose
        )
        prose = re.sub(r"(?<=\w)(?=\[a[1-9]\d*\])", " ", prose)
        body = (
            cite({"body": prose, "basis": list(point.basis)}, labels)
            if point.basis
            else cite(prose, None)
        )
        paragraphs.extend(("[moyen]" + heading, body))
        for authority in point.basis:
            authorities[authority] = None
    if not authorities:
        raise ValueError("Missing legal support for public submissions")
    return PublicDiscussion("\n\n".join(paragraphs), tuple(authorities))


def _exhibit_numbers(first_number: int, count: int) -> range:
    if type(first_number) is not int or not 1 <= first_number <= 9999:
        raise ValueError("Invalid first exhibit number")
    stop = first_number + count
    if stop > 10000:
        raise ValueError("Exhibit numbering exceeds the inventory limit")
    return range(first_number, stop)


def evidence_locators(
    body: str, filed: dict[str, str], *, first_number: int = 1
) -> str:
    """Bind aliases to the current filing, continuing the party's exhibit numbers."""
    if "[piece:" in body or "||" in body:
        raise ValueError("Reserved print control")
    sequence = _exhibit_numbers(first_number, len(filed))
    numbers = dict(zip(filed, sequence, strict=True))

    def place(match: re.Match[str]) -> str:
        alias = f"D{int(match.group(1)):02}"
        if match[3] and not match[2]:
            raise ValueError("Missing page for named exhibit")
        if alias not in numbers:
            raise ValueError("Unfiled citation")
        return f"[piece:{numbers[alias]}{match.group(2) or ''}]"

    projected = re.sub(
        r"\[p([1-9][0-9]{0,2})(:[1-9][0-9]{0,3})?(!?)\]", place, body
    )
    if re.search(r"\[p(?![a-z])", projected):
        raise ValueError("Invalid exhibit locator")
    return projected


def verify_pages(
    body: str, pages: list[set[int]], *, first_number: int = 1
) -> None:
    """Check page claims against this filing's originals in inventory order."""
    numbers = _exhibit_numbers(first_number, len(pages))
    for match in re.finditer(r"\[piece:(\d+):(\d+)\]", body):
        exhibit, page = map(int, match.groups())
        if exhibit not in numbers or page not in pages[exhibit - first_number]:
            raise ValueError("Unsupported page reference")


def _filing_subject(value: object, act: str, relief: str) -> str:
    """Keep the filing purpose independent of the full act and requests."""
    title = _prose(value).rstrip(".")
    normalized = " ".join(title.casefold().split())
    excluded = {
        "annulation",
        "requête",
        "requête introductive d’instance",
        "requête introductive d'instance",
        "recours pour excès de pouvoir",
        act.casefold(),
        "annulation " + act.casefold(),
        *(line.strip(" ;.").casefold() for line in relief.splitlines()),
    }
    if (
        not normalized
        or normalized in excluded
        or len(title.splitlines()) != 1
        or not re.match(
            r"^(?:(?:demande|recours) (?:d['’]|en ))?annulation\b", normalized
        )
    ):
        raise ValueError("Missing distinct filing purpose")
    return title


def _filing(
    proposal: dict[str, object],
    owner: dict[str, str],
    titles: dict[str, str],
    documents: tuple[str, ...],
    labels: dict[str, str] | None,
) -> dict[str, object]:
    """Freeze the supplied parties and derive the plan and inventory from cited sources."""
    if set(owner) | {"seat"} != {
        "claimant",
        "respondent",
        "court",
        "court_address",
        "seat",
        "claimant_representative",
        "respondent_representative",
    } or set(titles) != set(documents):
        raise ValueError("Unexpected owner metadata")
    if (
        owner.keys()
        | {"seat", "discussion", "exhibits", "title", "review_note"}
    ) & proposal.keys():
        raise ValueError("Writer cannot change filing metadata")
    # Owner.fields omits an unknown public address. Draft serializes it as
    # null. Reconstruct that exact value without accepting a writer override.
    result: dict[str, object] = {**proposal, **owner, "seat": owner.get("seat")}
    act = _prose(result.get("contested")).rstrip(".")
    # Only legacy proposals concatenate the act to form the filing title.
    if (
        not any(c.isalpha() for c in act)
        or not act.replace("\u00a0", " ").replace("\u202f", " ").isprintable()
        or len(act) > 512
        or (
            "subject" not in result
            and not act.startswith(("du ", "de ", "des ", "d’", "d'"))
        )
    ):
        raise ValueError("Invalid contested act")
    result["contested"] = act
    discussion = _discussion(result, labels)
    requests = _conclusions(result.get("relief"))
    result["relief"] = requests
    # Historical responses predate the separate subject in the live schema.
    result["title"] = (
        _filing_subject(result.pop("subject"), act, requests)
        if "subject" in result
        else "Annulation " + act
    )
    aliases = {f"D{i:02}": key for i, key in enumerate(documents, 1)}
    used: dict[str, str] = {}
    for group in ("events", "grounds"):
        rows = proposal.get(group)
        if not _array(rows):
            raise ValueError("Missing evidence")
        for row in rows:
            if group == "events" and _record(row) and "statement" in row:
                _prose(row["statement"])
            sources = row.get("sources") if _record(row) else None
            if not _array(sources):
                raise ValueError("Missing references")
            for ref in sources:
                if isinstance(ref, str) and ref in aliases:
                    used[ref] = titles[aliases[ref]]
    used = _captioned(result.pop("captions", None), used)
    result["discussion"] = evidence_locators(discussion, used)
    result["exhibits"] = [
        {"digest": key, "title": title} for key, title in used.items()
    ]
    return result


def _expanded_sources(
    value: object, directory: dict[str, str]
) -> dict[str, str]:
    if not _array(value):
        raise ValueError("Missing evidence")
    sources: dict[str, str] = {}
    for item in value:
        if (
            not isinstance(item, str)
            or item not in directory
            or item in sources
        ):
            raise ValueError("Invalid source or opposing evidence")
        sources[item] = directory[item]
    return sources


def _event_day(entry: dict[str, object]) -> date:
    """Order whole evidence records by occurrence, independently of receipt and prose."""
    day = entry.get("date")
    if not isinstance(day, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day
    ):
        raise ValueError("Invalid event date")
    try:
        return date.fromisoformat(day)
    except ValueError:
        raise ValueError("Invalid event date") from None


def resolve(
    value: object,
    mail: tuple[str, ...],
    documents: tuple[str, ...],
    *,
    additional: tuple[str, ...] = (),
    owner: dict[str, str] | None = None,
    titles: dict[str, str] | None = None,
    labels: dict[str, str] | None = None,
    mandate: tuple[MandateItem, ...] | None = None,
) -> dict[str, object]:
    """Bind short citations to ordered, pre-generation lexical results."""
    if not _record(value) or "ranking" in value or not 1 <= len(mail) <= 50:
        raise ValueError("Invalid live draft")
    if (owner is None) != (titles is None):
        raise ValueError("Incomplete filing context")
    if mandate is not None:
        if labels is None or owner is None:
            raise ValueError("Incomplete mandate context")
        review_decisions(value, mandate, labels)
        value = {key: item for key, item in value.items() if key != "decisions"}
    elif "decisions" in value or "mandate" in value:
        raise ValueError("Missing owner mandate")
    if owner is not None and titles is not None:
        value = _filing(value, owner, titles, documents, labels)
    result = dict(value)
    result["ranking"] = list(mail)
    consulted = mail + additional
    messages = {f"M{i:02}": key for i, key in enumerate(consulted, 1)}
    exhibits = {f"D{i:02}": key for i, key in enumerate(documents, 1)}
    if (
        len(documents) > 120
        or len(consulted) > 120
        or len(set(consulted)) != len(consulted)
        or len(set(documents)) != len(documents)
        or set(consulted).intersection(documents)
    ):
        raise ValueError("Ambiguous evidence scope")
    citations = {**messages, **exhibits}
    for name in ("events", "grounds", "exhibits"):
        values = value.get(name)
        if not _array(values):
            raise ValueError("Expected evidence array")
        expanded: list[dict[str, object]] = []
        for row in values:
            if not _record(row):
                raise ValueError("Invalid proposal")
            if name == "exhibits":
                key = row.get("digest")
                if not isinstance(key, str) or key not in exhibits:
                    raise ValueError("Unselected exhibit")
                expanded.append({**row, "digest": exhibits[key]})
            else:
                sources = _expanded_sources(row.get("sources"), citations)
                entry = {**row, "sources": list(sources.values())}
                if name == "grounds" and "against" in row:
                    opposing = _expanded_sources(row["against"], sources)
                    entry["against"] = list(opposing.values())
                expanded.append(entry)
        # Sort the bound copy only. Preserve same-day order and the original
        # model receipt. Source-only lookups have no chronology to resolve.
        if name == "events" and any("date" in item for item in expanded):
            expanded.sort(key=_event_day)
        result[name] = expanded
    return result


class AuthoredParts(TypedDict):
    """Unexpanded author text for the public projection and private decisions."""

    narrative: str
    arguments: list[dict[str, object]]
    choices: list[dict[str, object]]


def authored_parts(proposal: dict[str, object]) -> AuthoredParts:
    """Preserve logical paragraphs before expanding display labels or renumbering exhibits."""
    narrative = _prose(proposal.get("narrative"), inline=True)
    if any(
        not re.search(r"\[p[1-9]\d{0,2}:[1-9]\d{0,3}!?\]", line)
        for line in narrative.splitlines()
        if line.strip()
    ):
        raise ValueError("Unlocated factual paragraph")
    arguments: list[dict[str, object]] = []
    for section in ("admissibility", "external", "internal", "ancillary"):
        raw = proposal.get(section)
        rows = [raw] if section == "admissibility" else raw
        if not _array(rows):
            raise ValueError("Missing discussion")
        for point in rows:
            if not _record(point):
                raise ValueError("Invalid point")
            heading = {
                "admissibility": "Sur la recevabilité",
                "ancillary": "Sur les conclusions accessoires",
            }.get(section)
            arguments.append(
                {**point, "heading": heading or point.get("heading")}
            )
    captions = proposal.get("captions")
    if not _array(captions):
        raise ValueError("Missing selection")
    choices: list[dict[str, object]] = []
    for row in captions:
        if not _record(row) or row.get("production") not in (
            "file",
            "internal",
        ):
            raise ValueError("Missing decision")
        choices.append(row)
    return {"narrative": narrative, "arguments": arguments, "choices": choices}
