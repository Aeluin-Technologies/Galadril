"""Private projection of the two historical raw windows, before forecasting."""

import sys
from hashlib import sha256
from pathlib import Path

from science.river_eval.forward import histories
from science.river_eval.inputs import Series


def windows(pins: Path, files: tuple[Path, ...]) -> tuple[Series, Series]:
    """Bind station membership, order, time and raw cells to the pilot hashes."""
    expected = {
        name: digest
        for digest, name in map(str.split, pins.read_text().splitlines())
    }
    paths = {path.name: path for path in files}
    if len(files) != 2 or set(paths) != {"window-4.json", "window-3.json"}:
        raise ValueError("Expected matched pilot windows")

    def load(name: str) -> Series:
        with paths[name].open("rb") as source:
            data = source.read(1_048_577)
        if sha256(data).hexdigest() != expected[f"./{name}"]:
            raise ValueError("Window digest mismatch")
        series = Series.model_validate_json(data)
        if len(series.timestamps) != 3010:
            raise ValueError("Unexpected period")
        return series

    return load("window-4.json"), load("window-3.json")


if __name__ == "__main__":
    for series in windows(Path(sys.argv[1]), tuple(map(Path, sys.argv[2:]))):
        for history in histories(series):
            print(history.model_dump_json())
