"""Entry point appended to the reviewed model definitions by official.sh."""

import csv
import json
from collections.abc import Callable
from pathlib import Path
from typing import Protocol


class _Detector(Protocol):
    def predict(self, path: str, cut: float, /) -> object: ...


def predict_cases(
    baseline: Callable[[], _Detector],
    expert: Callable[[list[tuple[str, str]]], _Detector],
) -> None:
    """Rank the events in anonymous files with only the allowed priors."""
    if Path("edges.csv").is_file():
        with Path("edges.csv").open(encoding="utf-8") as text:
            model = expert([(a, b) for a, b in csv.reader(text)])
    else:
        model = baseline()
    for path in sorted(Path.cwd().glob("case*.csv")):
        with path.open(encoding="utf-8") as text:
            cut = max(float(row["time_s"]) for row in csv.DictReader(text))
        print(json.dumps(model.predict(str(path), cut)))
