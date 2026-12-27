"""Audit Madrid row cuts via eskg_core::Journal and a separate Python oracle."""

import json
import subprocess
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from eskg.gtfs.scenarios import (
    TABLES,
    Change,
    Feed,
    Fixture,
    apply_delivery,
    delivery,
    verify_delivery,
)
from eskg.gtfs.seed import Record, Tables, required
from eskg.gtfs.successor import expand_state

_FIELDS: dict[str, tuple[str, ...]] = {
    "ROUTES": ("route_id",),
    "CALENDAR": ("service_id", "monday"),
    "TRIPS": ("trip_id", "route_id", "service_id"),
}
type Payloads = dict[str, bytes]


def _encode(row: Record) -> bytes:
    return json.dumps(
        row, ensure_ascii=True, separators=(",", ":"), sort_keys=True
    ).encode()


def _project(tables: Tables) -> Payloads:
    rows: Payloads = {}
    for table, fields in _FIELDS.items():
        for row in tables[table]:
            key = table + "/" + required(row, fields[0])
            if key in rows:
                raise ValueError("Duplicate Madrid address")
            rows[key] = _encode(row)
    return rows


def _oracle(tables: Tables, state: Fixture) -> Payloads:
    originals = {
        (table, required(row, fields[0])): row
        for table, fields in _FIELDS.items()
        for row in tables[table]
    }
    result: Payloads = {}
    for table, key, *rest in state.rows():
        source = originals[table, key.removeprefix("eskg-copy:")]
        values = dict(zip(_FIELDS[table], (key, *rest), strict=True))
        result[table + "/" + key] = _encode({**source, **values})
    return result


def expected(before: Payloads, after: Payloads) -> bytes:
    """Reconstruct exact audit and selection results without using journal output."""
    output = bytearray()
    for phase in ("pending", "past", "current"):
        keys = (
            before.keys() | after.keys()
            if phase == "current"
            else before.keys()
        )
        for key in sorted(keys):
            changed = phase == "current" and before.get(key) != after.get(key)
            version = "v2" if changed else "v1"
            previous = "v1" if changed and key in before else "-"
            tick = 20 if changed else 10
            body = after.get(key, b"-") if changed else before[key]
            output.extend(
                f"{phase}\tfixture\tmadrid\t{key}\t{version}\t{previous}\t{tick - 1}\t{tick}\t".encode()
            )
            output.extend(body + b"\n")
    return bytes(output)


def check(actual: bytes, before: Payloads, after: Payloads) -> None:
    """Fail on any missing or unexpected revision, address, predecessor or byte."""
    if actual != expected(before, after):
        raise ValueError(
            "Journal row export differs from independent Madrid oracle"
        )


def run_case(
    program: Path, tables: Tables, base: Fixture, change: Change, feed: Feed
) -> dict[str, int | str]:
    """Independently replay one input contract from an unmodified starting point."""
    data = delivery(change, feed)
    start = perf_counter_ns()
    observed = apply_delivery(base, data)
    source: Tables = {
        table: tables[table] if table in _FIELDS else [] for table in TABLES
    }
    updated = expand_state(source, observed.final)
    before = _project(source)
    after = _project(updated)
    preparation = perf_counter_ns() - start
    verify_delivery(base, change, feed, observed)
    request = b"".join(
        f"{phase}\t{key}\t".encode() + body + b"\n"
        for phase, rows in enumerate((before, after))
        for key, body in rows.items()
    )
    start = perf_counter_ns()
    response = subprocess.run(
        [str(program)],
        input=request,
        stdout=subprocess.PIPE,
        check=True,
        timeout=180,
    ).stdout
    process_ns = perf_counter_ns() - start
    export, marker, timing = response.rpartition(b"timing\t")
    if not marker or not timing.endswith(b"\n"):
        raise ValueError("Missing Journal timing envelope")
    fields = timing[:-1].split(b"\t")
    if len(fields) != 4 or not all(item.isdigit() for item in fields):
        raise ValueError("Invalid Journal timing envelope")
    initial_ns, record_ns, publish_ns, batches = map(int, fields)
    start = perf_counter_ns()
    reference = _oracle(tables, base)
    successor = _oracle(tables, change.after)
    check(export, reference, successor)
    inserts = len(successor.keys() - reference.keys())
    retires = len(reference.keys() - successor.keys())
    corrections = sum(
        reference[k] != successor[k]
        for k in reference.keys() & successor.keys()
    )
    if batches != (inserts + retires + corrections + 4095) // 4096:
        raise ValueError("Journal recorded incorrect batch count")
    return {
        "feed": feed.value,
        "replay_check": "separate-two-cut",
        "before": len(reference),
        "after": len(successor),
        "insert": inserts,
        "retire": retires,
        "correct": corrections,
        "batches": batches,
        "projection_ns": preparation,
        "journal_initial_ns": initial_ns,
        "journal_record_ns": record_ns,
        "journal_publish_ns": publish_ns,
        "subprocess_ns": process_ns,
        "oracle_ns": perf_counter_ns() - start,
        "export_sha256": sha256(export).hexdigest(),
    }
