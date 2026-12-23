"""Private projection and post-freeze grading of fixed smoke windows."""

import json
import sys
from hashlib import sha256
from itertools import dropwhile, islice
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import BaseModel, ConfigDict

from science.files import regular_reader
from science.river_eval import Batch, Series, score
from science.river_eval.inputs import Matrix
from science.rivers import labels, observations

_COHORT = (
    "east:confounder_3:0",
    "east:random_3:0",
    "flood:confounder_3:0",
    "flood:random_3:0",
    "east:random_3:68",
)


class _Frozen(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    predictions: Matrix


def window(source: Path, key: str) -> Series:
    """Project up to 90 days of quarter-hourly observations per graph."""
    samples = observations(source, key)
    if key == "east:random_3:68":
        # Match the previous year by station, month, day, time and length.
        start = "2023-09-09 00:00:00"
        rows = tuple(
            islice(dropwhile(lambda row: row.timestamp < start, samples), 3010)
        )
        if (
            len(rows) != 3010
            or rows[0].timestamp != start
            or rows[-1].timestamp != "2023-10-10 08:15:00"
        ):
            raise ValueError("Incomplete matched window")
    else:
        rows = tuple(islice(samples, 8640))
    return Series(
        timestamps=tuple(row.timestamp for row in rows),
        values=tuple(
            tuple(float(cell) if cell else None for _, cell in row.values)
            for row in rows
        ),
    )


def _copy_product(root: Path, target: Path) -> None:
    """Bind all subsequent ZIP opens to the same verified private snapshot."""
    remaining = 133228548
    digest = sha256()
    with (
        regular_reader(root / "product.zip") as stream,
        target.open("xb") as output,
    ):
        while block := stream.read(min(remaining + 1, 262144)):
            remaining -= len(block)
            if remaining < 0:
                raise ValueError("Oversized product release")
            digest.update(block)
            output.write(block)
    if (
        remaining
        or digest.hexdigest()
        != "4f779fa9222653af092046eacba39a955cc65638bfb70fb7e31a32d9d8373b55"
    ):
        raise ValueError("Unexpected product release")


def main() -> None:
    """Write an observation-only window or score a frozen prediction."""
    _, operation, reference, index = sys.argv
    root = Path(reference)
    if index not in ("0", "1", "2", "3", "4"):
        raise ValueError("Invalid cohort ordinal")
    with TemporaryDirectory() as work:
        source = Path(work) / "product.zip"
        _copy_product(root, source)
        _evaluate(operation, root, source, _COHORT[int(index)])


def _evaluate(operation: str, root: Path, source: Path, key: str) -> None:
    series = window(source, key)
    if operation == "project":
        print(series.model_dump_json())
        return
    if operation != "grade":
        raise ValueError("Unknown operation")
    raw = sys.stdin.buffer.read(65537)
    if len(raw) > 65536:
        raise ValueError("Excessive matrix")
    frozen = _Frozen.model_validate_json(raw)
    if len(frozen.predictions) != 3:
        raise ValueError("Expected three channels")
    batch = Batch(
        predictions=(frozen.predictions,), labels=(labels(source, key),)
    )
    print(
        json.dumps(
            dict(
                selection=key,
                rows=len(series.values),
                input_sha256=sha256(
                    series.model_dump_json().encode()
                ).hexdigest(),
                prediction_sha256=sha256(raw).hexdigest(),
                scores=score(root, batch),
            ),
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
