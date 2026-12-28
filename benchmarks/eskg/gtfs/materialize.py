"""Small closed projection of the pinned Madrid CSV RML vocabulary."""

import json
import re
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from eskg.gtfs.seed import Value

type Bindings = Mapping[str, Value]
type Data = Mapping[str, Sequence[Bindings]]


@dataclass(frozen=True, slots=True)
class Rule:
    """One Madrid predicate/object map with an optional equality join."""

    table: str
    subject: str
    predicate: str
    reference: str = ""
    iri: bool = False
    datatype: str = ""
    constant: str = ""
    template: str = ""
    target: str = ""
    child: str = ""
    parent: str = ""
    map_id: str = ""

    def __post_init__(self) -> None:
        if (
            sum(
                bool(x)
                for x in (
                    self.reference,
                    self.constant,
                    self.template,
                    self.target,
                )
            )
            != 1
        ):
            raise ValueError("Unrecognized Madrid object map")
        if bool(self.target) != bool(self.child and self.parent):
            raise ValueError("Invalid reference join")


def _template(pattern: str, row: Bindings) -> str | None:
    result = pattern
    for match in re.finditer(r"\{(\w+)\}", pattern):
        field = match.group(1)
        value = row[field]
        if value is None:
            return None
        result = result.replace("{" + field + "}", quote(value, safe=""))
    return f"<{result}>"


def _object(rule: Rule, row: Bindings) -> str | None:
    if rule.constant:
        return rule.constant
    if rule.template:
        return _template(rule.template, row)
    value = row[rule.reference]
    if value is None:
        return None
    if rule.iri:
        if not urlsplit(value).scheme or re.search(
            r'[<>"{}|\\^\x00-\x20]', value
        ):
            raise ValueError("Invalid absolute object IRI")
        return f"<{value}>"
    literal = json.dumps(value, ensure_ascii=False)
    return literal + ("^^" + rule.datatype if rule.datatype else "")


def triples(
    data: Data, maps: tuple[Rule, ...], *, only: Rule | None = None
) -> Iterator[str]:
    """Build triples with indexed joins and set-valued parent subjects."""
    subjects = {m.map_id or m.table: (m.table, m.subject) for m in maps}
    indexes: dict[tuple[str, str], dict[str, set[str]]] = {}
    for rule in maps:
        if only is not None and rule is not only:
            continue
        lookup = (rule.target, rule.parent)
        if rule.target and lookup not in indexes:
            table, pattern = subjects[rule.target]
            index: dict[str, set[str]] = defaultdict(set)
            for parent in data[table]:
                key = parent[rule.parent]
                target = _template(pattern, parent)
                if key is not None and target is not None:
                    index[key].add(target)
            indexes[lookup] = index

        joined: set[tuple[str, str]] = set()
        for row in data[rule.table]:
            subject = _template(rule.subject, row)
            if subject is None:
                continue
            if rule.target:
                key = row[rule.child]
                if key is not None and (subject, key) not in joined:
                    joined.add((subject, key))
                    for obj in sorted(indexes[lookup].get(key, set())):
                        yield f"{subject} {rule.predicate} {obj} ."
            else:
                value = _object(rule, row)
                if value is not None:
                    yield f"{subject} {rule.predicate} {value} ."
