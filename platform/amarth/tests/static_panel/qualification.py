"""Manual BuildBuddy static holdout, never run as part of the development suite."""

import json
import os
import resource
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

from eskg.capacity.resources import emit, sample
from report import summarize
from static_panel import METHODS, Trial, evaluate


def main() -> None:
    """Archive each trial before checking replay integrity across the panel."""
    output = Path(os.environ["TEST_UNDECLARED_OUTPUTS_DIR"])
    emit("worker", sample())
    clean = True
    with (
        (output / "trials.jsonl").open("w", encoding="utf-8") as archive,
        (output / "summary.jsonl").open("w", encoding="utf-8") as report,
    ):
        for case in range(1, 7):
            groups: dict[str, list[Trial]] = {method: [] for method in METHODS}
            for repetition in range(1, 101):
                for trial in evaluate(case, 2, repetition):
                    groups[trial.method].append(trial)
                    print(
                        json.dumps(asdict(trial), allow_nan=False),
                        file=archive,
                        flush=True,
                    )
            for group in groups.values():
                summary = summarize(group)
                line = json.dumps(asdict(summary), allow_nan=False)
                print(line, flush=True)
                print(line, file=report, flush=True)
                clean = clean and summary.clean_replay
    environment = {
        "profile": "static-v1",
        "packages": {
            name: version(name)
            for name in ("causal-learn", "numpy", "scipy", "pydantic")
        },
        "linux_peak_rss_kib": resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss,
    }
    (output / "environment.json").write_text(
        json.dumps(environment), encoding="utf-8"
    )
    print(json.dumps(environment))
    if not clean:
        raise SystemExit(
            "Incomplete provider agreement or admission failure. See trials.jsonl."
        )


if __name__ == "__main__":
    main()
