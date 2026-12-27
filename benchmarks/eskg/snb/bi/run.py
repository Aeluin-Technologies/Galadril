"""BuildBuddy Linux worker for generated BI sources."""

import json
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
from eskg.snb.bi.archive import kit, layout, stage
from eskg.snb.bi.load import (
    adapt,
    deletions,
    initialize,
    precompute,
    projection,
    schema,
    update,
)
from eskg.snb.bi.parameters import connect, days, generate
from eskg.snb.bi.queries import explain, reads


def main(scale: int, mode: str) -> None:
    """Keep the entire archive and database under disposable scratch."""
    schedule = {
        "prepare": (0, 0),
        "projection": (0, 0),
        "sample": (2, 1),
        "power": (1, 30),
        "throughput": (len(days()), 30),
    }
    batches, repetitions = schedule[mode]
    output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
    print(
        json.dumps(
            {"sf": scale, "control": mode, "duckdb": duckdb.__version__}
        ),
        flush=True,
    )
    with TemporaryDirectory(dir="/tmp") as scratch:
        root = Path(scratch)
        scripts = kit(root)
        batch = stage(root, scale, "batch")
        print(json.dumps(layout(batch)), flush=True)
        if mode == "projection":
            with connect(root, "probe.db") as db:
                schema(db, scripts)
                for day in days()[:2]:
                    projection(db, batch, day)
            return
        stage(root, scale, "factors")
        generate(root, scripts)
        if batches == 0:
            with connect(root, "probe.db") as db:
                schema(db, scripts)
                db.execute(adapt(scripts["umbra/dml/maintain-views.sql"]))
                db.execute(deletions(scripts["umbra/dml/apply-deletes.sql"]))
                precompute(db, scripts)
                explain(db, scripts, root)
            return
        failures = 0
        with connect(root, "bi.db") as db:
            initialize(db, scripts, batch)
            phase_start: int | None = None
            for index, day in enumerate(days()[:batches]):
                start = time.monotonic_ns()
                if index == 1:
                    phase_start = start
                update(db, scripts, batch, day)
                failures += reads(
                    db,
                    scripts,
                    root,
                    index,
                    repetitions,
                    output / f"{day}.jsonl",
                )
                print(
                    json.dumps(
                        {
                            "day": day,
                            "elapsed_ns": time.monotonic_ns() - start,
                            "database_bytes": (root / "bi.db").stat().st_size,
                            "failures_to_date": failures,
                        }
                    ),
                    flush=True,
                )
                if mode == "throughput" and phase_start is not None:
                    elapsed = time.monotonic_ns() - phase_start
                    print(
                        json.dumps(
                            {
                                "completed_throughput_days": index
                                if not failures
                                else None,
                                "phase_ns": elapsed,
                            }
                        ),
                        flush=True,
                    )
                    if failures or elapsed > 3_605_000_000_000:
                        break
            else:
                if mode == "throughput":
                    raise ValueError(
                        "Generator horizon shorter than required run"
                    )
        if failures:
            raise ValueError("Incomplete BI read sequence")


if __name__ == "__main__":
    main(int(sys.argv[1]), sys.argv[2])
