"""Produce redacted measurements with explicit denominators and missing counters."""

import json
from pathlib import Path

from eskg.incrml.materialize import Result
from eskg.incrml.measure import Measurement


def _total(values: tuple[int | None, ...]) -> int | None:
    if any(v is None for v in values):
        return None
    return sum(v for v in values if v is not None)


def _cost(samples: tuple[Measurement, ...]) -> dict[str, int | None]:
    return {
        "logical_bytes": sum(item.written for item in samples),
        "wall_ns": sum(item.wall_ns for item in samples),
        "cpu_ns": sum(item.cpu_ns for item in samples),
        "process_write_bytes": _total(
            tuple(item.process_write_bytes for item in samples)
        ),
        "process_writes": _total(
            tuple(item.process_writes for item in samples)
        ),
        "process_peak_rss_kib": max(
            item.process_peak_rss_kib for item in samples
        ),
    }


def _phase(rows: tuple[Result, ...]) -> dict[str, object]:
    return {
        "count": len(rows),
        "fixed_restore": {
            key: _cost(tuple(row.restoration[key] for row in rows))
            for key in ("full", "implicit", "explicit")
        },
        "adaptive_images": sum(row.adaptive.image for row in rows),
        "adaptive_select_wall_ns": sum(
            row.adaptive.select_wall_ns for row in rows
        ),
        "adaptive_select_cpu_ns": sum(
            row.adaptive.select_cpu_ns for row in rows
        ),
        "adaptive": _cost(tuple(row.adaptive.publish for row in rows)),
        "adaptive_restore": _cost(tuple(row.adaptive.restore for row in rows)),
        "created": sum(row.changes[0] for row in rows),
        "updated": sum(row.changes[1] for row in rows),
        "deleted": sum(row.changes[2] for row in rows),
        "full": _cost(tuple(row.full for row in rows)),
        "implicit": _cost(tuple(row.implicit for row in rows)),
        "explicit_oracle": _cost(tuple(row.explicit for row in rows)),
        "oracle_generation": _cost(
            tuple(row.oracle_generation for row in rows)
        ),
        "explicit_including_generation": _cost(
            tuple(
                item
                for row in rows
                for item in (row.oracle_generation, row.explicit)
            )
        ),
    }


def record(
    path: Path,
    label: str,
    rows: tuple[Result, ...],
    *,
    preparation: Measurement | None = None,
    admission: Measurement | None = None,
) -> None:
    """Retain every prefix, initial load and updates separately in JSONL."""
    if len(rows) < 2:
        raise ValueError("No updates to compare")
    with path.open("x", encoding="utf-8") as output:
        prior = 0
        for row in rows:
            changed = sum(row.changes)
            current = prior + row.changes[0] - row.changes[2]
            entry = {
                "prior_records": prior,
                "changed_records": changed,
                "current_records": current,
                "changes_per_prior_record": changed / prior if prior else None,
                "position": row.version,
                "publication_order": row.publication_order,
                "snapshot_sha256": row.snapshot,
                **_phase((row,)),
            }
            output.write(json.dumps(entry, sort_keys=True) + "\n")
            prior = current
        summary: dict[str, object] = {
            "control": label,
            "initial": _phase(rows[:1]),
            "updates": _phase(rows[1:]),
            "combined": _phase(rows),
        }
        if preparation is not None:
            summary["project_and_publish"] = inclusive(rows, preparation)
        if admission is not None:
            summary["acquire_verify_and_publish"] = inclusive(rows, admission)
        output.write(json.dumps(summary, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True), flush=True)


def inclusive(
    rows: tuple[Result, ...], shared: Measurement
) -> dict[str, dict[str, int | None]]:
    """Charge a measured shared stage once to each alternative history."""
    return {
        "full": _cost((shared, *(row.full for row in rows))),
        "adaptive": _cost((shared, *(row.adaptive.publish for row in rows))),
        "implicit": _cost((shared, *(row.implicit for row in rows))),
        "explicit_including_generation": _cost(
            (
                shared,
                *(
                    item
                    for row in rows
                    for item in (row.oracle_generation, row.explicit)
                ),
            )
        ),
    }
