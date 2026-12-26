"""Private macOS causRCA runner for the native Amarth evidence protocol."""

import hashlib
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from statistics import fmean
from tempfile import TemporaryDirectory

from science.amarth_eval.diagnosis import (
    Ranking,
    Scored,
    calibrate,
    metrics,
    projection,
    train,
)
from science.causrca import (
    Recording,
    diagnostic_window,
    observations,
    recordings,
)
from science.causrca_eval import truth
from science.metrics import ranking


def _profile(root: Path, archive: Path) -> list[str]:
    science = Path(__file__).resolve().parents[1]
    command = [
        "/usr/bin/sandbox-exec",
        "-D",
        f"INPUTS={root}",
        "-D",
        "BENCHMARKS=/Users",
        "-f",
        str(science / "causrca_eval" / "inference.sb"),
    ]
    for protected in (
        archive,
        science / "causrca_eval" / "reference.py",
        Path(__file__).resolve(),
    ):
        if not protected.is_file():
            raise ValueError("Missing negative control")
        probe = subprocess.run(
            [*command, "/usr/bin/head", "-c", "1", str(protected)],
            capture_output=True,
            env={},
            timeout=10,
            cwd=root,
            check=False,
        )
        if (
            probe.returncode != 1
            or probe.stdout
            or b"Operation not permitted" not in probe.stderr
        ):
            raise ValueError("Inconclusive sandbox negative control")
    return command


def _predict(command: list[str], root: Path, payload: bytes) -> Ranking:
    result = subprocess.run(
        [*command, str(root / "diagnose")],
        input=payload,
        capture_output=True,
        env={},
        timeout=10,
        cwd=root,
        check=True,
    )
    ids = tuple(int(s) for s in result.stdout.splitlines())
    available = {int(row.split()[0]) for row in payload.splitlines()}
    if not set(ids) <= available or len(ids) != len(set(ids)):
        raise ValueError("Invalid worker ranking")
    return tuple(f"x{x - 1}" for x in ids)


def freeze(
    archive: Path, worker: Path
) -> tuple[tuple[Recording, Ranking], ...]:
    """Start an empty worker for every case and verify exact cold replay."""
    if (
        not archive.is_relative_to("/private/tmp")
        or archive.resolve() != archive
    ):
        raise ValueError("Require a private physical archive path")
    ledger = recordings(archive)
    ordinary = tuple(r for r in ledger if not r.run and r.split == "train")
    faults = tuple(r for r in ledger if r.run)
    if (
        len(ordinary) != 145
        or len(faults) != 100
        or len({r.selection for r in ledger}) != 270
    ):
        raise ValueError("Unexpected source cohort")
    output: list[tuple[Recording, Ranking]] = []
    with TemporaryDirectory(dir="/private/tmp") as directory:
        root = Path(directory)
        shutil.copyfile(worker, root / "diagnose")
        (root / "diagnose").chmod(0o500)
        command = _profile(root, archive)
        reference = train(
            (r, observations(archive, r.selection)) for r in ordinary
        )
        for case in faults:
            cutoff, rows = diagnostic_window(archive, case.selection)
            payload = projection(reference, rows, cutoff)
            prediction = _predict(command, root, payload)
            if prediction != _predict(command, root, payload):
                raise ValueError("Inconsistent cold replay")
            output.append((case, prediction))
    return tuple(output)


def open_labels(
    frozen: tuple[tuple[Recording, Ranking], ...],
    read: Callable[[str], Ranking],
) -> tuple[float, tuple[Scored, ...]]:
    """Freeze the validation-only probability before opening any test key."""
    validation = tuple(
        (r, read(r.selection), pred)
        for r, pred in frozen
        if r.split == "validation"
    )
    probability = calibrate(validation)
    labels = {r.selection: target for r, target, _ in validation}
    for r, _ in frozen:
        if r.split != "validation":
            labels[r.selection] = read(r.selection)
    return probability, tuple(
        (r, labels[r.selection], pred) for r, pred in frozen
    )


def report(archive: Path, worker: Path) -> None:
    """Open references only after sealing all decisions and disposing workers."""
    frozen = freeze(archive, worker)
    seal = hashlib.sha256(
        json.dumps([p for _, p in frozen], separators=(",", ":")).encode()
    ).hexdigest()
    probability, labeled = open_labels(
        frozen, lambda selection: truth(archive, selection)
    )
    for system in ("coolant", "hydraulics", "probe"):
        for split in ("all", "test"):
            selected = tuple(
                (target, pred)
                for r, target, pred in labeled
                if r.system == system and (split == "all" or r.split == split)
            )
            print(
                json.dumps(
                    {"system": system, "split": split, **metrics(selected)},
                    allow_nan=False,
                )
            )
    validation = tuple(row for row in labeled if row[0].split == "validation")
    test = tuple(row for row in labeled if row[0].split == "test")
    observed = [
        ranking(target, pred, 1).hit for _, target, pred in test if pred
    ]
    print(
        json.dumps(
            {
                "sealed_sha256": seal,
                "validation": len(validation),
                "calibration_answers": sum(bool(p) for _, _, p in validation),
                "test": len(test),
                "test_answers": len(observed),
                "probability": probability,
                "observed": fmean(observed) if observed else None,
                "brier": fmean((y - probability) ** 2 for y in observed)
                if observed
                else None,
            },
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    report(Path(sys.argv[1]), Path(sys.argv[2]))
