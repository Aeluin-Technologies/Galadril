"""Independent SQL equality joins for a table-grained RDF repair control."""

import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from typing import BinaryIO
from urllib.parse import quote

from eskg.gtfs.materialize import Bindings, Data, Rule, triples


@dataclass(frozen=True, slots=True)
class Commitment:
    """Canonical commitment to distinct blank-node-free N-Triples for one rule."""

    count: int
    sha256: str


def _commit(lines: Iterator[str], output: BinaryIO | None = None) -> Commitment:
    digest = sha256()
    distinct = sorted(set(lines))
    for line in distinct:
        raw = (line + "\n").encode()
        digest.update(raw)
        if output is not None:
            output.write(raw)
    return Commitment(len(distinct), digest.hexdigest())


def rebuild(
    data: Data, maps: tuple[Rule, ...], output: BinaryIO | None = None
) -> tuple[Commitment, ...]:
    """Fully rematerialize each map without reusing any input row or output index."""
    return tuple(
        _commit(triples(data, maps, only=rule), output) for rule in maps
    )


def _iri(pattern: str, row: Bindings) -> str | None:
    arguments: dict[str, str] = {}
    for match in re.finditer(r"{([^}]+)}", pattern):
        key = match.group(1)
        raw = row[key]
        if raw is None:
            return None
        arguments[key] = quote(raw, safe="")
    return "<" + pattern.format_map(arguments) + ">"


def _single(rule: Rule, row: Bindings) -> str | None:
    if rule.constant:
        return rule.constant
    if rule.template:
        return _iri(rule.template, row)
    raw = row[rule.reference]
    if raw is None:
        return None
    if rule.iri:
        return f"<{raw}>"
    return json.dumps(raw, ensure_ascii=False) + (
        "^^" + rule.datatype if rule.datatype else ""
    )


def _join(data: Data, rule: Rule, parent: Rule) -> Iterator[str]:
    with closing(sqlite3.connect(":memory:")) as database:
        database.executescript("""
            CREATE TABLE children(k TEXT, s TEXT, PRIMARY KEY(k,s)) WITHOUT ROWID;
            CREATE TABLE parents(k TEXT, o TEXT, PRIMARY KEY(k,o)) WITHOUT ROWID;
        """)
        children = (
            (key, subject)
            for row in data[rule.table]
            if (key := row[rule.child]) is not None
            and (subject := _iri(rule.subject, row)) is not None
        )
        parents = (
            (key, obj)
            for row in data[parent.table]
            if (key := row[rule.parent]) is not None
            and (obj := _iri(parent.subject, row)) is not None
        )
        database.executemany(
            "INSERT OR IGNORE INTO children VALUES (?,?)", children
        )
        database.executemany(
            "INSERT OR IGNORE INTO parents VALUES (?,?)", parents
        )
        cursor = database.execute(
            "SELECT c.s, p.o FROM children c JOIN parents p ON c.k=p.k"
        )
        yield from _join_lines(cursor, rule.predicate)


def _join_lines(
    cursor: Iterator[tuple[object, ...]], predicate: str
) -> Iterator[str]:
    for record in cursor:
        if (
            len(record) != 2
            or not isinstance(record[0], str)
            or not isinstance(record[1], str)
        ):
            raise ValueError("Invalid SQLite bindings")
        yield f"{record[0]} {predicate} {record[1]} ."


def _alternate(data: Data, rule: Rule, parent: Rule | None) -> Iterator[str]:
    if parent is not None:
        yield from _join(data, rule, parent)
        return
    for row in data[rule.table]:
        subject = _iri(rule.subject, row)
        value = _single(rule, row)
        if subject is not None and value is not None:
            yield f"{subject} {rule.predicate} {value} ."


def repair(
    base: Data,
    after: Data,
    maps: tuple[Rule, ...],
    prior: tuple[Commitment, ...],
) -> tuple[tuple[Commitment, ...], int]:
    """Reuse unchanged rules, recomputing both changed child and parent inputs."""
    if base.keys() != after.keys():
        raise ValueError("Incomplete source universe")
    dirty = {name for name, rows in base.items() if rows != after[name]}
    targets = {m.map_id or m.table: m for m in maps}
    result: list[Commitment] = []
    count = 0
    for rule, previous in zip(maps, prior, strict=True):
        parent = targets[rule.target] if rule.target else None
        if rule.table in dirty or (
            parent is not None and parent.table in dirty
        ):
            result.append(_commit(_alternate(after, rule, parent)))
            count += 1
        else:
            result.append(previous)
    return tuple(result), count


def checked_rule(
    data: Data, maps: tuple[Rule, ...], rule: Rule, output: BinaryIO
) -> Commitment:
    """Reject any difference between indexed and SQLite renderings of one rule."""
    targets = {m.map_id or m.table: m for m in maps}
    parent = targets[rule.target] if rule.target else None
    full = _commit(triples(data, maps, only=rule), output)
    if full != _commit(_alternate(data, rule, parent)):
        raise ValueError(
            "Independent materialization failed for " + rule.map_id
        )
    return full


def render_rule(
    data: Data, maps: tuple[Rule, ...], rule: Rule, output: BinaryIO
) -> Commitment:
    """Write one complete sorted distinct RDF segment for the paired trial."""
    return _commit(triples(data, maps, only=rule), output)
