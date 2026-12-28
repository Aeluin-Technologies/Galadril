"""Private paired grading of exposed CausalRivers predictions on BuildBuddy."""

import json
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from statistics import median

from science.evidence import publish
from science.river_eval.forward import Prediction, histories, revision, verified
from science.river_eval.grading import paired_scores
from science.river_eval.projection import windows


def _lag_deltas(
    first: tuple[Prediction, ...], second: tuple[Prediction, ...]
) -> dict[str, object]:
    pairs = [
        (a.coefs, b.coefs)
        for a, b in zip(first, second, strict=True)
        if a.coefs is not None and b.coefs is not None
    ]
    changes: list[dict[str, int | float | None]] = []
    for lag in range(3):
        for response in range(3):
            for predictor in range(3):
                delta = [
                    b[lag][response][predictor] - a[lag][response][predictor]
                    for a, b in pairs
                ]
                changes.append(
                    dict(
                        lag=lag + 1,
                        response=response,
                        predictor=predictor,
                        median_delta=median(delta) if delta else None,
                    )
                )
    return dict(paired=len(pairs), changes=changes)


def main() -> None:
    """Verify every reply before comparing predictive performance."""
    base = Path("benchmarks/science")
    package = base / "river_eval"
    old, new = windows(
        package / "smoke.sha256",
        tuple(
            base / "pilot/replay/frozen" / f"window-{i}.json" for i in (4, 3)
        ),
    )
    with (package / "forecasts.jsonl").open("rb") as stream:
        raw = stream.read(32 * 1024 * 1024 + 1)
    if len(raw) > 32 * 1024 * 1024 or len(raw.splitlines()) != 1440:
        raise ValueError("Invalid prediction stream")
    replies = tuple(map(Prediction.model_validate_json, raw.splitlines()))
    first = verified(tuple(histories(old)), replies[:720])
    second = verified(tuple(histories(new)), replies[720:])
    publish("forecasts.jsonl", raw)
    report = dict(
        profile="exposed_river_pair_v1",
        stations=[59, 176, 257],
        contexts=["east:random_3:68", "flood:random_3:0"],
        methods=["persistence", "ar3", "var3"],
        predictions_sha256=sha256(raw).hexdigest(),
        origins_per_context=len(first),
        initial="predictive_transfer_candidate",
        review=asdict(revision(old, new)),
        mechanism="undetermined",
        lag_deltas=_lag_deltas(first, second),
        scores=[
            asdict(paired_scores(old, new, first, second, j, h))
            for j in range(3)
            for h in range(1, 5)
        ],
    )
    text = json.dumps(report, allow_nan=False)
    publish("paired.json", text.encode())
    print(text)


if __name__ == "__main__":
    main()
