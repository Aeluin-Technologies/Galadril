"""Expand trial-local citations without allowing the writer to change retrieval."""

import re
from typing import TypeIs

_REFERENCE = re.compile(r"(?<!\w)[MD][0-9]{2}(?!\w)")


def _record(value: object) -> TypeIs[dict[str, object]]:
    return isinstance(value, dict)


def _array(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _prose(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or _REFERENCE.search(value)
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


def _discussion(result: dict[str, object]) -> str:
    paragraphs = ["[recevabilite]", _prose(result.pop("admissibility", None))]
    for key, label in (("external", "externe"), ("internal", "interne")):
        grounds = result.pop(key, None)
        if not _array(grounds):
            raise ValueError("Invalid grounds")
        if grounds:
            paragraphs.append(f"[{label}]")
        for point in grounds:
            if not _record(point) or set(point) != {"heading", "body"}:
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
            paragraphs.extend(("[moyen]" + heading, _prose(point["body"])))
    if len(paragraphs) == 2:
        raise ValueError("Missing supported ground")
    ancillary = result.pop("ancillary", None)
    result["review_note"] = None
    if isinstance(ancillary, str) and _REFERENCE.search(ancillary):
        result["review_note"] = ancillary
    elif ancillary != "":
        paragraphs.extend(("[accessoires]", _prose(ancillary)))
    return "\n\n".join(paragraphs)


def _conclusions(value: object) -> str:
    if not _array(value) or not value:
        raise ValueError("Missing requests")
    requests = [_prose(item).rstrip(" ;.") for item in value]
    if len(set(requests)) != len(requests) or any(
        not item or "\n" in item for item in requests
    ):
        raise ValueError("Invalid requests")
    return " ;\n\n".join(requests) + "."


def _filing(
    proposal: dict[str, object],
    owner: dict[str, str],
    titles: dict[str, str],
    documents: tuple[str, ...],
) -> dict[str, object]:
    """Freeze the supplied parties and derive the plan and inventory from cited sources."""
    if set(owner) != {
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
        owner.keys() | {"discussion", "exhibits", "title", "review_note"}
    ) & proposal.keys():
        raise ValueError("Writer cannot change filing metadata")
    result = {**proposal, **owner}
    act = _prose(result.get("contested")).rstrip(".")
    if not act.startswith(("du ", "de ", "des ", "d’", "d'")):
        raise ValueError("Invalid contested act")
    result["title"] = "Annulation " + act
    result["contested"] = act
    result["discussion"] = _discussion(result)
    result["relief"] = _conclusions(result.get("relief"))
    aliases = {f"D{i:02}": key for i, key in enumerate(documents, 1)}
    used: dict[str, str] = {}
    for group in ("events", "grounds"):
        rows = proposal.get(group)
        if not _array(rows):
            raise ValueError("Missing evidence")
        for row in rows:
            sources = row.get("sources") if _record(row) else None
            if not _array(sources):
                raise ValueError("Missing references")
            for ref in sources:
                if isinstance(ref, str) and ref in aliases:
                    used[ref] = titles[aliases[ref]]
    result["exhibits"] = [
        {"digest": key, "title": title} for key, title in used.items()
    ]
    return result


def resolve(
    value: object,
    mail: tuple[str, ...],
    documents: tuple[str, ...],
    *,
    owner: dict[str, str] | None = None,
    titles: dict[str, str] | None = None,
) -> dict[str, object]:
    """Bind short citations to ordered, pre-generation lexical results."""
    if not _record(value) or "ranking" in value or not 1 <= len(mail) <= 50:
        raise ValueError("Invalid live draft")
    if (owner is None) != (titles is None):
        raise ValueError("Incomplete filing context")
    if owner is not None and titles is not None:
        value = _filing(value, owner, titles, documents)
    result = dict(value)
    result["ranking"] = list(mail)
    messages = {f"M{i:02}": key for i, key in enumerate(mail, 1)}
    exhibits = {f"D{i:02}": key for i, key in enumerate(documents, 1)}
    if (
        len(documents) > 12
        or len(set(mail)) != len(mail)
        or len(set(documents)) != len(documents)
        or set(mail).intersection(documents)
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
