"""Private source-checkout runner for the fixed CausalRivers smoke cohorts."""

import hashlib
import json
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from science.amarth_eval.river import check_pin, decode, encode
from science.river_eval import Batch, Series, score
from science.river_eval.cohort import window
from science.river_eval.inputs import Matrix
from science.rivers import identities, labels

_COHORT = (
    "east:confounder_3:0",
    "east:random_3:0",
    "flood:confounder_3:0",
    "flood:random_3:0",
    "east:random_3:68",
)
_MANIFEST = Path(__file__).resolve().parents[1] / "river_eval" / "smoke.sha256"


class _Prediction(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    predictions: Matrix


def _verify(source: Path) -> None:
    with source.open("rb") as stream:
        if (
            source.stat().st_size != 133228548
            or hashlib.file_digest(stream, "sha256").hexdigest()
            != "4f779fa9222653af092046eacba39a955cc65638bfb70fb7e31a32d9d8373b55"
        ):
            raise ValueError("Unexpected release archive")


def _pinned(root: Path, name: str) -> bytes:
    pins = {
        line.split()[1]: line.split()[0]
        for line in _MANIFEST.read_text().splitlines()
    }
    data = (root / name).read_bytes()
    check_pin(data, pins["./" + name])
    return data


def prepare(source: Path, root: Path) -> None:
    """Bind the unmodified discovery windows to the original input hashes."""
    _verify(source)
    for i, key in enumerate(_COHORT):
        sample = window(source, key)
        name = f"window-{i}.json"
        (root / name).write_text(sample.model_dump_json() + "\n")
        _pinned(root, name)
        missing = any(
            all(row[column] is None for row in sample.values)
            for column in range(len(sample.values[0]))
        )
        if missing != (i == 0):
            raise ValueError("Changed support disposition")


def _summary(
    ref: Path,
    items: tuple[Matrix, ...],
    actual: tuple[tuple[tuple[int, ...], ...], ...],
) -> dict[str, float]:
    return score(ref, Batch(predictions=items, labels=actual))


def grade(ref: Path, root: Path) -> None:
    """Score only the sealed complete cohort after checking replay and OOD pairing."""
    source = ref / "product.zip"
    _verify(source)
    native: list[Matrix] = []
    var: list[Matrix] = []
    for i in range(1, 5):
        _pinned(root, f"window-{i}.json")
        _pinned(root, f"preprocess-{i}.json")
        baseline = _pinned(root, f"var-{i}.json")
        var.append(_Prediction.model_validate_json(baseline).predictions)
        native.append(decode((root / f"prediction-{i}").read_bytes()))
    if identities(source, _COHORT[3]) != identities(source, _COHORT[4]):
        raise ValueError("Mismatched flood stations")
    actual = tuple(labels(source, key) for key in _COHORT[1:])
    if actual[2] != actual[3]:
        raise ValueError("Mismatched flood graph")
    print(json.dumps({"window": 0, "status": "absent_channels"}))
    for i, (prediction, control, target) in enumerate(
        zip(native, var, actual, strict=True), start=1
    ):
        tp = sum(
            int(prediction[a][b]) * target[a][b]
            for a in range(3)
            for b in range(3)
            if a != b
        )
        count = sum(map(sum, prediction))
        positives = sum(map(sum, target))
        print(
            json.dumps(
                {
                    "window": i,
                    "tp": tp,
                    "fp": int(count) - tp,
                    "fn": positives - tp,
                    "fixed_f1": 2 * tp / (count + positives),
                    "native": _summary(ref, (prediction,), (target,)),
                    "var": _summary(ref, (control,), (target,)),
                },
                allow_nan=False,
            )
        )
    print(
        json.dumps(
            {
                "eligible": len(_COHORT),
                "scored": len(actual),
                "native": _summary(ref, tuple(native), actual),
                "var": _summary(ref, tuple(var), actual),
            },
            allow_nan=False,
        )
    )


def main() -> None:
    """Operate only in the trusted coordinator, never the isolated model process."""
    _, op, reference, output = sys.argv
    ref, root = Path(reference), Path(output)
    if op == "prepare":
        prepare(ref / "product.zip", root)
    elif op == "grade":
        grade(ref, root)
    elif op in ("1", "2", "3", "4"):
        series = Series.model_validate_json(
            _pinned(root, f"preprocess-{op}.json")
        )
        sys.stdout.buffer.write(encode(series))
    else:
        raise ValueError("Unknown operation")


if __name__ == "__main__":
    main()
