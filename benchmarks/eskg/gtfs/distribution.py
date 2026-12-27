"""Decode the publisher's converted tables and verify the source projection."""

import csv
import hashlib
import io
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from tarfile import TarFile
from xml.etree import ElementTree

from pydantic import TypeAdapter

from eskg.gtfs.generated import layout, verify_counts, verify_identity
from eskg.gtfs.seed import Record, Tables

_JSON = TypeAdapter(list[dict[str, str | None]])


def _xml(raw: bytes) -> Iterator[Record]:
    if b"<!" in raw or b"\x00" in raw:
        raise ValueError("Unexpected XML declarations")
    root = ElementTree.fromstring(raw)
    if root.tag != "Category":
        raise ValueError("Unexpected XML root")
    for row in root:
        if row.tag != "Record":
            raise ValueError("Unexpected XML record")
        record: Record = {}
        for element in row:
            if len(element) or element.tag in record:
                raise ValueError("Duplicate or nested XML field")
            record[element.tag] = element.text
        yield record


def _sql(raw: bytes) -> Iterator[Record]:
    with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8", newline="") as stream:
        headers = next(stream).removesuffix("\n").split("\t")
        if len(set(headers)) != len(headers):
            raise ValueError("Duplicate SQL column")
        escapes = {"0": "\x00", "n": "\n", "t": "\t", "\\": "\\"}
        for line in stream:
            fields = line.removesuffix("\n").split("\t")
            yield {
                name: None if value == "NULL" else re.sub(r"\\(.)", lambda m: escapes[m[1]], value)
                for name, value in zip(headers, fields, strict=True)
            }


def _csv(raw: bytes, headers: tuple[str, ...]) -> Iterator[Record]:
    with io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if tuple(next(reader)) != headers or len(set(headers)) != len(headers):
            raise ValueError("Unexpected CSV header")
        for fields in reader:
            yield dict(zip(headers, fields, strict=True))


def decode(fmt: str, raw: bytes, headers: tuple[str, ...]) -> Iterator[Record]:
    """Decode bounded parts using frozen column names and the empty-field policy."""
    rows: Iterator[Record]
    match fmt:
        case "xml":
            rows = _xml(raw)
        case "json":
            rows = iter(_JSON.validate_json(raw, strict=True))
        case "sql":
            rows = _sql(raw)
        case "csv":
            rows = _csv(raw, headers)
        case _:
            raise ValueError("Unexpected transport")
    for row in rows:
        if fmt == "xml":
            for key in headers:
                row.setdefault(key, None)
        if len(row) != len(headers) or not all(k in row for k in headers):
            raise ValueError(f"{fmt} columns differ from CSV {sorted(set(headers) ^ set(row))}")
        yield {column: row[column] or None for column in headers}


def _read(archive: TarFile, name: str) -> bytes:
    stream = archive.extractfile(name)
    if stream is None:
        raise ValueError("Missing distribution member")
    with stream:
        return stream.read()


def distribution(path: Path, scale: int, profile: str) -> tuple[Tables, dict[str, str]]:
    """Compare file formats row by row. Preserve actual typed MySQL output."""
    tables: Tables = {}
    digests: dict[str, str] = {}
    assignment = layout(profile)
    with TarFile.open(path, "r:") as archive:
        names: set[str] = set()
        for member in archive:
            if (member.name in names or not member.isfile() or member.issparse()
                    or not 0 < member.size <= 128 << 20 or len(names) >= 100):
                raise ValueError("Unexpected distribution member")
            names.add(member.name)
        for table, fmt in assignment.items():
            source = table + ".csv"
            names.remove(source)
            raw = _read(archive, source)
            digests[source] = hashlib.sha256(raw).hexdigest()
            headers = tuple(next(csv.reader([raw.partition(b"\n")[0].decode("utf-8-sig")])))
            reference = decode("csv", raw, headers)
            if fmt == "csv":
                tables[table] = list(reference)
                continue
            records: list[Record] = []
            for part in range(100):
                name = f"artifacts/{table}-{part:02}.{fmt}"
                if name not in names:
                    break
                names.remove(name)
                content = _read(archive, name)
                digests[name] = hashlib.sha256(content).hexdigest()
                for row in decode(fmt, content, headers):
                    if fmt != "sql":
                        original = next(reference, None)
                        if original is None:
                            raise ValueError(f"{table} {fmt} has extra rows")
                        if row != original:
                            changed = [key for key in headers if row[key] != original[key]]
                            raise ValueError(f"{table} {fmt} differs at row {len(records) + 1} fields {changed}")
                    records.append(row)
            if fmt != "sql" and next(reference, None) is not None:
                raise ValueError("Truncated conversion")
            tables[table] = records
        if names:
            raise ValueError("Unexpected distribution files")
    verify_identity(scale, {table: digests[table + ".csv"] for table in assignment})
    verify_counts(scale, {table: len(rows) for table, rows in tables.items()})
    return tables, digests


def differences(before: list[Record], after: list[Record]) -> dict[str, int]:
    """Report multiset deficits per column without assuming SELECT row order."""
    if len(before) != len(after) or not before:
        raise ValueError("Mismatched or empty tables")
    result: dict[str, int] = {}
    for key in before[0]:
        left = Counter(row[key] for row in before)
        right = Counter(row[key] for row in after)
        if left != right:
            result[key] = (left - right).total()
    return result


def csv_reference(path: Path) -> Tables:
    """Re-read the verified source CSVs for the small SQL diagnostic."""
    reference: Tables = {}
    with TarFile.open(path, "r:") as archive:
        for name in layout("csv"):
            raw = _read(archive, name + ".csv")
            headers = tuple(next(csv.reader([raw.partition(b"\n")[0].decode("utf-8-sig")])))
            reference[name] = list(decode("csv", raw, headers))
    return reference
