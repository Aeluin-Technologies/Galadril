"""Entry point appended to the reviewed model definitions by official.sh."""

import csv
import json
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from typing import Protocol


class _Detector(Protocol):
    def predict(self, path: str, cut: float, /) -> object: ...


def predict_cases(
    baseline: Callable[[], _Detector],
    expert: Callable[[list[tuple[str, str]]], _Detector],
    *,
    bind: bool = False,
) -> None:
    """Rank the events in anonymous files with only the allowed priors."""
    informed = Path("edges.csv").is_file()
    if informed:
        with Path("edges.csv").open(encoding="utf-8") as text:
            model = expert([(a, b) for a, b in csv.reader(text)])
    else:
        model = baseline()
    for path in sorted(Path.cwd().glob("case*.csv")):
        with path.open(encoding="utf-8") as text:
            cut = max(float(row["time_s"]) for row in csv.DictReader(text))
        digest = sha256(path.read_bytes()).digest() if bind else None
        response = json.dumps(model.predict(str(path), cut))
        if digest is not None:
            # Keep the original ranking bytes inside the Linux transport.
            print(
                json.dumps(
                    dict(
                        case=path.name,
                        expert=informed,
                        prefix_sha256=digest.hex(),
                        binding_sha256=sha256(
                            digest + response.encode()
                        ).hexdigest(),
                        response=response,
                    )
                )
            )
        else:
            print(response)
