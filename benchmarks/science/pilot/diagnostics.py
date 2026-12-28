"""Allowlisted historical comparisons. No trial payload enters test logs."""

from hashlib import sha256
from pathlib import Path
from typing import Literal

from pydantic import (
    BaseModel,
    FiniteFloat,
    JsonValue,
    TypeAdapter,
    ValidationError,
)


class _Topology(BaseModel):
    tp: int
    fp: int
    fn: int
    f1: FiniteFloat


class _Panel(BaseModel):
    key: Literal["coolant", "hydraulics", "probe"]
    shd: int | None = None
    topology: _Topology | None = None


class _Errors(BaseModel):
    mae: FiniteFloat
    rmse: FiniteFloat


class _Forecast(BaseModel):
    input_sha256: str | None = None
    metrics: _Errors | None = None
    status: Literal["measured", "incomplete_input", "rejected"]


def _panels(root: Path, label: str) -> None:
    panels = TypeAdapter(list[_Panel]).validate_json(
        (root / "discovery.json").read_bytes(), strict=True
    )
    for panel in panels:
        score = panel.topology
        if score is None:
            print(f"{label} {panel.key} unavailable")
            continue
        print(
            f"{label} {panel.key} tp={score.tp} fp={score.fp} fn={score.fn} "
            f"f1={score.f1} directed_shd={panel.shd}"
        )


def _forecasts(root: Path) -> list[_Forecast]:
    return TypeAdapter(list[_Forecast]).validate_json(
        (root / "forecast.json").read_bytes(), strict=True
    )


def describe(expected: Path, replay: Path) -> None:
    """Summarize deltas only across corresponding frozen forecast requests."""
    try:
        _panels(expected, "archive")
        _panels(replay, "replay")
        old, new = _forecasts(expected), _forecasts(replay)
    except ValidationError:
        raise ValueError("Malformed archived or replayed scores") from None
    if len(old) != len(new):
        raise ValueError("Changed forecast cohort size")
    mae: list[float] = []
    rmse: list[float] = []
    unavailable = 0
    for before, after in zip(old, new, strict=True):
        if before.status == after.status == "incomplete_input":
            unavailable += 1
        elif (
            before.status == after.status == "measured"
            and before.input_sha256
            and before.input_sha256 == after.input_sha256
            and before.metrics is not None
            and after.metrics is not None
        ):
            mae.append(abs(before.metrics.mae - after.metrics.mae))
            rmse.append(abs(before.metrics.rmse - after.metrics.rmse))
    print(
        f"forecast paired={len(mae)} unavailable={unavailable} "
        f"unpaired={len(old) - len(mae) - unavailable} "
        f"max_mae_delta={max(mae, default=None)} "
        f"max_rmse_delta={max(rmse, default=None)}"
    )


class _VarResult(BaseModel):
    prediction_sha256: str
    scores: dict[str, FiniteFloat]


def var_scores(replay: Path) -> tuple[float, ...]:
    """Bind the upstream AUROCs to the four actual frozen VAR matrices."""
    scores: list[float] = []
    for index in range(1, 5):
        body = (replay / f"score-{index}.json").read_bytes()
        try:
            result = _VarResult.model_validate_json(body, strict=True)
        except ValidationError:
            raise ValueError("Invalid river score report") from None
        matrix = (replay / "frozen" / f"var-{index}.json").read_bytes()
        if sha256(matrix).hexdigest() != result.prediction_sha256:
            raise ValueError("Score belongs to another VAR result")
        scores.append(result.scores["AUROC"])
    return tuple(scores)


def control_changes(expected: Path, actual: Path) -> None:
    """Compare only public scalar metrics in historical report order."""
    keys = (
        ("runs", "abstentions", "published_match")
        + tuple(f"{name}@{k}" for k in (1, 3, 5) for name in ("Prec", "MAP"))
        if expected.name == "baseline.jsonl"
        else (
            "fdr",
            "tpr",
            "fpr",
            "shd",
            "nnz",
            "precision",
            "recall",
            "F1",
            "gscore",
        )
    )
    adapter = TypeAdapter(dict[str, JsonValue])
    pairs = zip(
        expected.read_bytes().splitlines(),
        actual.read_bytes().splitlines(),
        strict=True,
    )
    for index, (old, new) in enumerate(pairs):
        try:
            before = adapter.validate_json(old)
            after = adapter.validate_json(new)
        except ValidationError:
            raise ValueError("Invalid control report") from None
        for key in keys:
            left, right = before.get(key), after.get(key)
            if left == right:
                continue
            if any(
                value is not None and not isinstance(value, (int, float))
                for value in (left, right)
            ):
                raise ValueError("Invalid control metric")
            print(f"{expected.name}[{index}] {key} {left} -> {right}")
