"""Private projection of the two historical raw windows, before forecasting."""

import sys
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Protocol, runtime_checkable

from science.river_eval.forward import histories
from science.river_eval.inputs import Series


@runtime_checkable
class _Runfiles(Protocol):
    def Rlocation(self, path: str, /) -> str | None: ...


@runtime_checkable
class _Library(Protocol):
    def Create(self) -> object: ...


def windows() -> tuple[Series, Series]:
    """Bind station membership, order, time and raw cells to the pilot hashes."""
    module = import_module("python.runfiles.runfiles")
    if not isinstance(module, _Library):
        raise RuntimeError("Missing Bazel runfiles library")
    assets = module.Create()
    if not isinstance(assets, _Runfiles):
        raise RuntimeError("Missing river runfiles")

    def read(relative: str, limit: int) -> bytes:
        location = assets.Rlocation("_main/benchmarks/science/" + relative)
        if not location:
            raise FileNotFoundError("Missing river input")
        with Path(location).open("rb") as source:
            data = source.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Oversized river input")
        return data

    pins = read("river_eval/smoke.sha256", 4096)
    if (
        sha256(pins).hexdigest()
        != "3b96c79b9715f9e170dbea8570c737e64693734588061e20a17ee4a7af505417"
    ):
        raise ValueError("Unexpected pilot manifest")
    expected = {
        name: digest
        for digest, name in map(str.split, pins.decode("ascii").splitlines())
    }

    def load(name: str) -> Series:
        data = read("pilot/replay/frozen/" + name, 1_048_576)
        if sha256(data).hexdigest() != expected[f"./{name}"]:
            raise ValueError("Window digest mismatch")
        series = Series.model_validate_json(data)
        if len(series.timestamps) != 3010:
            raise ValueError("Unexpected period")
        return series

    return load("window-4.json"), load("window-3.json")


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("The projection accepts no input paths")
    for series in windows():
        for history in histories(series):
            print(history.model_dump_json())
