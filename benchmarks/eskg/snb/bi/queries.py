"""Bind and execute pinned read templates with generated substitution values."""

import csv
import hashlib
import json
import re
import time
from datetime import date, datetime
from pathlib import Path
from threading import Timer

import duckdb
from eskg.snb.bi.parameters import VARIANTS

_OPTION = re.compile(r"(?<!:):([a-zA-Z][a-zA-Z0-9_]*)")


def _parse(kind: str, value: str) -> list[object]:
    if not value:
        raise ValueError("Missing query parameter")
    if kind in {"ID", "INT", "INT32", "INT64"}:
        return [int(value)]
    if kind == "DATE":
        return [date.fromisoformat(value)]
    if kind == "DATETIME":
        return [datetime.fromisoformat(value)]
    if kind == "STRING[]":
        return list(value.split(";"))
    if kind == "STRING":
        return [value]
    raise ValueError("Unknown BI parameter type")


def bind(template: str, row: dict[str, str]) -> tuple[str, list[object]]:
    """Replace only typed placeholders, passing all data separately to DuckDB."""
    data: dict[str, tuple[str, list[object]]] = {}
    for key, value in row.items():
        name, kind = key.split(":")
        if name in data:
            raise ValueError("Duplicate BI parameter")
        data[name] = kind, _parse(kind, value)
    values: list[object] = []
    used: set[str] = set()

    def parameter(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in data:
            raise ValueError("Missing BI substitution")
        used.add(key)
        kind, items = data[key]
        values.extend(items)
        if kind in {"ID", "INT64"}:
            return "CAST(? AS BIGINT)"
        if kind == "STRING[]":
            return "(" + ",".join("?" for _ in items) + ")"
        return "?"

    template = re.sub(r"/\*.*?\*/|--[^\n]*", "", template, flags=re.DOTALL)
    template = template.replace(
        "':delta hour'::interval", "(:delta * INTERVAL '1 hour')"
    )
    # Match the reference result formatter directly in SQL, avoiding the
    # optional Python timezone converter for Q3 and Q4 output timestamps.
    for field in ("Forum.creationDate", "au.creationDate"):
        template = re.sub(
            rf"(?m)^(\s*(?:,|SELECT)\s+){re.escape(field)}(?=\s+(?:AS |,))",
            rf"\1strftime({field} AT TIME ZONE 'UTC', '%Y-%m-%dT%H:%M:%S.%g+00:00')",
            template,
            count=1,
        )
    sql = _OPTION.sub(parameter, template)
    for extra in data.keys() - used:
        if data[extra][1] != [
            {"minPathDistance": 3, "maxPathDistance": 4}.get(extra)
        ]:
            raise ValueError("Unexpected BI parameter")
    return sql, values


def _result(
    db: duckdb.DuckDBPyConnection, template: str, row: dict[str, str]
) -> dict[str, object]:
    sql, params = bind(template, row)
    alarm = Timer(90, db.interrupt)
    alarm.start()
    start = time.monotonic_ns()
    cpu = time.process_time_ns()
    try:
        records: list[tuple[object, ...]] = db.execute(sql, params).fetchmany(
            10_001
        )
        duration = time.monotonic_ns() - start
        consumed = time.process_time_ns() - cpu
        if len(records) > 10_000:
            raise ValueError("BI response exceeds cardinality budget")
    finally:
        alarm.cancel()
        alarm.join()
    answer = json.dumps(
        records, default=str, allow_nan=False, separators=(",", ":")
    ).encode()
    return {
        "rows": len(records),
        "result_sha256": hashlib.sha256(answer).hexdigest(),
        "wall_ns": duration,
        "cpu_ns": consumed,
    }


def explain(
    db: duckdb.DuckDBPyConnection, scripts: dict[str, str], root: Path
) -> None:
    """Bind all templates against the empty schema in the preparation action."""
    failures = 0
    for variant in VARIANTS:
        with (root / f"bi-{variant}.csv").open(
            encoding="utf-8", newline=""
        ) as file:
            row = next(csv.DictReader(file, delimiter="|"))
        sql, params = bind(
            scripts[f"umbra/queries/bi-{variant.rstrip('ab')}.sql"], row
        )
        try:
            db.execute("EXPLAIN " + sql, params)
        except duckdb.Error as error:
            print(
                json.dumps(
                    {
                        "variant": variant,
                        "error": str(error).splitlines()[0][:200],
                    }
                ),
                flush=True,
            )
            failures += 1
    if failures:
        raise ValueError("Incompatible read templates")


def reads(
    db: duckdb.DuckDBPyConnection,
    scripts: dict[str, str],
    root: Path,
    day: int,
    repetitions: int,
    output: Path,
) -> int:
    """Capture each attempt in variant order, retaining failed attempts."""
    failures = 0
    with output.open("x", encoding="utf-8") as results:
        for variant in VARIANTS:
            with (root / f"bi-{variant}.csv").open(
                encoding="utf-8", newline=""
            ) as file:
                rows = list(csv.DictReader(file, delimiter="|"))
            number = variant.rstrip("ab")
            template = scripts[f"umbra/queries/bi-{number}.sql"]
            wall = 0
            for index in range(repetitions):
                ordinal = (day * repetitions + index) % len(rows)
                row = rows[ordinal]
                event: dict[str, object] = {
                    "variant": variant,
                    "parameter_row": ordinal,
                    "execution": index,
                }
                try:
                    start = time.monotonic_ns()
                    event.update(_result(db, template, row))
                    wall += time.monotonic_ns() - start
                except duckdb.Error as error:
                    event["failed"] = type(error).__name__
                    event["diagnostic"] = str(error).splitlines()[0][:200]
                    print(json.dumps(event), flush=True)
                    failures += 1
                results.write(json.dumps(event, sort_keys=True) + "\n")
                if "failed" in event:
                    break
            print(
                json.dumps(
                    {"read": variant, "wall_including_capture_ns": wall}
                ),
                flush=True,
            )
    return failures
