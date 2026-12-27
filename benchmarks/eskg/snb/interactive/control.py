"""Remote-only Interactive v1 short PostgreSQL control, never an audited score."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from eskg.snb.interactive.database import (
    cluster,
    inserted_rows,
    reload_database,
)
from eskg.snb.interactive.dataset import materialize
from eskg.snb.interactive.inputs import failure_summary, phase_budget, workload
from eskg.snb.interactive.provision import install
from eskg.snb.manifest import scratch


class Profile(StrEnum):
    """Only the requested measured operation count varies between development runs."""

    DEVELOPMENT = "development"
    COVERAGE = "coverage"

    @property
    def operations(self) -> int:
        """Return the minimum requested measurement window in operations."""
        return 20000 if self == Profile.COVERAGE else 250


def run_driver(
    root: Path,
    jdk: Path,
    scale: int,
    phase: str,
    password: str,
    profile: Profile,
) -> None:
    """Invoke the pinned client using the implementation's own workload properties."""
    postgres = root / "impls-src/postgres"
    properties = (postgres / "driver" / (phase + ".properties")).read_text()
    properties += f"""
endpoint=jdbc:postgresql://127.0.0.1:5432/ldbcsnb
password={password}
ldbc.snb.interactive.scale_factor={scale}
ldbc.snb.interactive.parameters_dir={root}/parameters/
ldbc.snb.interactive.updates_dir={root}/updates/
results_dir={root}/results
"""
    if phase == "benchmark":
        properties += f"operation_count={profile.operations}\n"
    config = root / "control.properties"
    config.touch(mode=0o600, exist_ok=False)
    config.write_text(properties)
    started = monotonic()
    log = root / "driver.log"
    budget = phase_budget(scale, phase, profile == Profile.COVERAGE)
    try:
        with log.open("wb") as stream:
            completed = subprocess.run(
                [
                    jdk / "bin/java",
                    "-Xmx2g",
                    "-Duser.timezone=UTC",
                    "-cp",
                    f"{root}/classes:{root}/jars/*",
                    "org.ldbcouncil.snb.driver.Client",
                    "-P",
                    config,
                ],
                cwd=postgres,
                env={"HOME": str(root), "PATH": os.defpath},
                timeout=budget,
                stdout=stream,
                stderr=subprocess.STDOUT,
            )
        returncode = completed.returncode
    except subprocess.TimeoutExpired:
        returncode = None
    finally:
        config.unlink()
    with log.open("rb") as stream:
        stream.seek(max(log.stat().st_size - 65536, 0))
        output = (
            stream.read()
            .decode(errors="replace")
            .replace(password, "[redacted]")
        )
    print(
        json.dumps(
            {
                "phase": phase,
                "sf": scale,
                "returncode": returncode,
                "timeout_s": budget,
                "timed_out": returncode is None,
                "free": shutil.disk_usage(root).free,
                "elapsed_s": round(monotonic() - started, 2),
            }
        ),
        flush=True,
    )
    if returncode != 0 or (
        phase == "validate" and "Validation Result: PASS" not in output
    ):
        category, operations = failure_summary(output)
        print(
            json.dumps(
                {
                    "recent_operation_names": operations,
                    "category": "timeout" if returncode is None else category,
                }
            ),
            flush=True,
        )
        if returncode is None:
            raise TimeoutError(f"{phase} timed out after {budget}s")
        raise ValueError(f"{phase} failed or missing positive validation")
    if phase == "create-validation-parameters":
        payload = (postgres / "validation_params.csv").read_bytes()
        if not payload.strip():
            raise ValueError("Driver produced no validation cases")
        print(
            json.dumps(
                {
                    "validation_sha256": hashlib.sha256(payload).hexdigest(),
                    "bytes": len(payload),
                }
            ),
            flush=True,
        )
    elif phase == "validate":
        for side in ("expected", "actual"):
            failed = postgres / f"validation_params-failed-{side}.json"
            if re.sub(r"\s", "", failed.read_text()) != "[]":
                raise ValueError("Database validation mismatch")


def exercise(
    root: Path, jdk: Path, scale: int, password: str, profile: Profile
) -> None:
    """Run each upstream phase on a fresh database and require observed inserts."""
    materialize(root, scale, "parameters")
    materialize(root, scale, "updates")
    (root / "updates.tar.zst").unlink()
    for phase in ("create-validation-parameters", "validate", "benchmark"):
        reload_database(root, scale, password)
        before = inserted_rows(password)
        run_driver(root, jdk, scale, phase, password, profile)
    delta = inserted_rows(password) - before
    results = root / "results/LDBC-SNB-results_log.csv"
    counts = workload(results.read_text().splitlines(), profile.operations)
    if delta <= 0:
        raise ValueError("No inserted PostgreSQL rows")
    print(
        json.dumps(
            {
                "sf": scale,
                "control": f"interactive-v1-{profile}",
                "requested": profile.operations,
                "inserted_rows_with_warmup": delta,
                "measured": asdict(counts),
            }
        ),
        flush=True,
    )

    if profile == Profile.COVERAGE and counts.missing_types:
        raise ValueError(f"Unobserved operation types: {counts.missing_types}")


def main(scale: int, profile: Profile) -> None:
    """Scale zero checks compilation and database startup without network datasets."""
    capacities = {
        base: shutil.disk_usage(base).free
        for base in (os.environ["TEST_TMPDIR"], "/tmp")
    }
    with TemporaryDirectory(
        dir=scratch(capacities, {0: 1, 1: 5, 10: 26}[scale] * 10**9)
    ) as folder:
        root = Path(folder)
        jdk = install(root)
        with cluster(root, scale) as password:
            if scale:
                exercise(root, jdk, scale, password, profile)


if __name__ == "__main__":
    main(int(sys.argv[1]), Profile(sys.argv[2]))
