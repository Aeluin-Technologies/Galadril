"""Read verified Madrid CSVs and exercise all frozen row revisions."""

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.gtfs.generated import (
    IMAGE,
    generate,
    inspect_csv,
    verify_counts,
    verify_identity,
)
from eskg.gtfs.journal_adapter import run_case
from eskg.gtfs.scenarios import RATES, Feed, Operation, edits
from eskg.gtfs.seed import Tables, fixture


def main(program: Path, scale: int) -> None:
    """Read each publisher scale once and replay three independent input contracts."""
    with TemporaryDirectory(dir="/tmp") as work:
        source = Path(work) / "generation.tar"
        generate(source, scale)
        scan = inspect_csv(source, retain=True, shape_sink=lambda _row: None)
        verify_identity(scale, scan.identities)
        verify_counts(scale, scan.counts)
    tables: Tables = {
        name: scan.tables[name] for name in ("ROUTES", "CALENDAR", "TRIPS")
    }
    print(
        json.dumps(
            {
                "scale": scale,
                "image": IMAGE,
                "inputs": scan.identities,
                "projection": list(tables),
            }
        ),
        flush=True,
    )
    del scan
    base = fixture(tables)
    base.validate()
    for op in Operation:
        for rate in RATES:
            change = edits(base, op, rate)
            digests: set[int | str] = set()
            for feed in Feed:
                result = run_case(program, tables, base, change, feed)
                digests.add(result["export_sha256"])
                print(
                    json.dumps(
                        {
                            "stage": "row_journal",
                            "scale": scale,
                            "operation": op.value,
                            "rate": rate,
                            "selected": change.selected,
                            "degenerate": change.degenerate,
                            **result,
                        },
                        sort_keys=True,
                    ),
                    flush=True,
                )
            if len(digests) != 1:
                raise ValueError("Feed modes disagree on row history")


if __name__ == "__main__":
    main(Path(sys.argv[1]).absolute(), int(sys.argv[2]))
