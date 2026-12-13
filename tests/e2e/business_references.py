"""Expand trial-local citations without allowing the writer to change retrieval."""

from typing import TypeIs


def _record(value: object) -> TypeIs[dict[str, object]]:
    return isinstance(value, dict)


def _array(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def resolve(
    value: object, mail: tuple[str, ...], documents: tuple[str, ...]
) -> dict[str, object]:
    """Bind short citations to ordered, pre-generation lexical results."""
    if not _record(value) or "ranking" in value or not 1 <= len(mail) <= 50:
        raise ValueError("Invalid live draft")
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
