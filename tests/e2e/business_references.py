"""Expand trial-local citations without allowing the writer to change retrieval."""

import re
from typing import TypeIs

_REFERENCE = re.compile(r"(?<!\w)[MD][0-9]{2,3}(?!\w)", re.IGNORECASE)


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

            value = re.sub(r"\[a([1-9][0-9]?)\]", anchor, body)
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


def evidence_locators(body: str, filed: dict[str, str]) -> str:
    """Bind local document ordinals to actual ordered exhibit numbers."""
    if "[piece:" in body or "||" in body:
        raise ValueError("Reserved print control")
    numbers = {key: n for n, key in enumerate(filed, 1)}

    def place(match: re.Match[str]) -> str:
        alias = f"D{int(match.group(1)):02}"
        if alias not in numbers:
            raise ValueError("Unfiled citation")
        return f"[piece:{numbers[alias]}{match.group(2) or ''}]"

    projected = re.sub(
        r"\[p([1-9][0-9]{0,2})(:[1-9][0-9]{0,3})?\]", place, body
    )
    if re.search(r"\[p(?![a-z])", projected):
        raise ValueError("Invalid exhibit locator")
    return projected


def verify_pages(body: str, pages: list[set[int]]) -> None:
    """Reject page claims not present in the selected original's extraction."""
    for match in re.finditer(r"\[piece:(\d+):(\d+)\]", body):
        exhibit, page = map(int, match.groups())
        if not 1 <= exhibit <= len(pages) or page not in pages[exhibit - 1]:
            raise ValueError("Unsupported page reference")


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
    if not act.startswith(("du ", "de ", "des ", "d’", "d'")):
        raise ValueError("Invalid contested act")
    result["title"] = "Annulation " + act
    result["contested"] = act
    discussion = _discussion(result, labels)
    result["relief"] = _conclusions(result.get("relief"))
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


def resolve(
    value: object,
    mail: tuple[str, ...],
    documents: tuple[str, ...],
    *,
    additional: tuple[str, ...] = (),
    owner: dict[str, str] | None = None,
    titles: dict[str, str] | None = None,
    labels: dict[str, str] | None = None,
) -> dict[str, object]:
    """Bind short citations to ordered, pre-generation lexical results."""
    if not _record(value) or "ranking" in value or not 1 <= len(mail) <= 50:
        raise ValueError("Invalid live draft")
    if (owner is None) != (titles is None):
        raise ValueError("Incomplete filing context")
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
                sources = row.get("sources")
                if not _array(sources):
                    raise ValueError("Missing evidence")
                keys: list[str] = []
                for item in sources:
                    if not isinstance(item, str) or item not in citations:
                        raise ValueError("Unselected citation")
                    keys.append(citations[item])
                expanded.append({**row, "sources": keys})
        result[name] = expanded
    return result
