"""Accept one phase-specific input in a networkless benchmark action."""

from collections.abc import Iterator, Mapping
from hashlib import file_digest
from pathlib import Path

from science.cooperation.isolation import MAX_BYTES

# The historical register modules include the fixed development-training
# generator. The separate allocation generator and grades are never inputs.
_COMMON = frozenset(
    (
        "__init__.py",
        "allocation/panel.py",
        "contracts.py",
        "cooperation/axes.py",
        "cooperation/factorial.py",
        "cooperation/isolation.py",
        "cooperation/matched/scores.py",
        "cooperation/projection.py",
        "cooperation/seal.py",
        "cooperation/separation.py",
        "cooperation/staging.py",
        "cooperation/verification/receipt.py",
        "evidence.py",
        "files.py",
        "metrics/__init__.py",
        "metrics/comparison.py",
        "metrics/predictions.py",
        "metrics/relations.py",
        "registers/cohorts.py",
        "registers/decisions.py",
        "registers/estimation.py",
        "registers/exchange.py",
        "registers/flat.py",
        "registers/provider.py",
        "registers/sensitivity.py",
        "registers/triad_reader.py",
        "registers/triads.py",
    )
)
_PHASES = {
    "link": (
        "blind_worker.py",
        "history/audit",
        "linker.py",
        "replay_gate.py",
        "worker",
        "worker.py",
        "_worker_stage2_bootstrap.py",
    ),
    "fit": (
        "dispatch.py",
        "isolated_fit",
        "isolated_fit.py",
        "_isolated_fit_stage2_bootstrap.py",
        "rotation.py",
    ),
}


def _runtime(name: str) -> tuple[str, ...]:
    prefix = f"cooperation/_{name}.venv"
    packages = f"{prefix}/lib/python3.13/site-packages"
    return (
        f"{prefix}/bin/python3",
        f"{prefix}/pyvenv.cfg",
        f"{packages}/_bazel_site_init.py",
        f"{packages}/bazel.pth",
        f"cooperation/{name}.build_data.txt",
    )


def check_inputs(phase: str, files: tuple[str, ...]) -> None:
    """Refuse any undeclared entry under the science runfiles subtree.

    This controls a known Bazel layout. It does not attest the build host,
    other source trees, executor identity or historical training labels.

    Raises:
        ValueError: Unexpected phase, duplicate, missing or additional input.
    """
    if phase not in _PHASES:
        raise ValueError("Unknown study stage")
    name = "blind_" + phase
    expected = f"cooperation/{name}.input"
    allowed = _COMMON.union(
        _runtime(name),
        _runtime("worker" if phase == "link" else "isolated_fit"),
        (
            expected,
            f"cooperation/{name}",
            f"cooperation/{name}.py",
            f"cooperation/_{name}_stage2_bootstrap.py",
        ),
        ("cooperation/" + item for item in _PHASES[phase]),
    )
    if (
        expected not in files
        or len(files) != len(set(files))
        or not allowed.issuperset(files)
    ):
        raise ValueError("Unregistered science runfiles")


def _entries(root: Path, folder: Path) -> Iterator[str]:
    if folder.is_symlink() or len(folder.relative_to(root).parts) > 8:
        raise ValueError("Invalid runfiles directory")
    for item in folder.iterdir():
        if item.is_dir():
            yield from _entries(root, item)
        elif item.is_file():
            yield item.relative_to(root).as_posix()
        else:
            raise ValueError("Invalid runfile")


def read_input(phase: str, root: Path) -> bytes:
    """Read one bounded, versioned release after checking local runfiles.

    Raises:
        OSError: An input path is inaccessible.
        ValueError: Runfiles, framing or payload length do not match.
    """
    files = tuple(sorted(_entries(root, root)))
    check_inputs(phase, files)
    path = root / "cooperation" / f"blind_{phase}.input"
    header = b"galadril/split-register/v1\0" + phase.encode("ascii") + b"\0"
    with path.open("rb") as stream:
        if stream.read(len(header)) != header:
            raise ValueError("Unexpected study input header")
        data = stream.read(MAX_BYTES + 1)
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Invalid study input size")
    print("SCIENCE_RUNFILES", phase, *files, flush=True)
    return data


def verify_link(root: Path, pins: Mapping[str, str]) -> None:
    """Require each registered blind asset before exposing a score bundle.

    Raises:
        OSError: An expected artifact is unavailable.
        ValueError: Incomplete roster or changed bytes.
    """
    if set(pins) != {
        "model.json",
        "flat.json",
        "projected.jsonl",
        "receipts.jsonl",
        "wires.bin",
    }:
        raise ValueError("Incomplete linkage commitments")
    for name, expected in pins.items():
        with (root / name).open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError("Changed pre-response evidence")
