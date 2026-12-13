"""Expand trial-local citations without allowing the writer to change retrieval."""

from typing import TypeIs


def _record(value: object) -> TypeIs[dict[str, object]]:
    return isinstance(value, dict)


def _array(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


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
    } or set(titles) != set(documents):
        raise ValueError("Unexpected owner metadata")
    if (owner.keys() | {"discussion", "exhibits"}) & proposal.keys():
        raise ValueError("Writer cannot change filing metadata")
    result = {**proposal, **owner}
    paragraphs: list[str] = []
    for key, label in (
        ("admissibility", "recevabilite"),
        ("external", "externe"),
        ("internal", "interne"),
        ("ancillary", "accessoires"),
    ):
        body = result.pop(key, None)
        if not isinstance(body, str) or (
            key == "admissibility" and not body.strip()
        ):
            raise ValueError("Missing discussion section")
        if body.strip():
            if any(
                line.strip()
                in {"[recevabilite]", "[externe]", "[interne]", "[accessoires]"}
                for line in body.splitlines()
            ):
                raise ValueError("Unexpected heading in prose")
            paragraphs.extend((f"[{label}]", body.strip()))
    if not {"[externe]", "[interne]"}.intersection(paragraphs):
        raise ValueError("Missing supported ground")
    result["discussion"] = "\n\n".join(paragraphs)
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
