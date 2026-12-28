"""Freeze paired explanations in a networkless action without the archive."""

from hashlib import sha256
from pathlib import Path

from science.causrca_eval.investigation import BATCHES, Pair, diagnose
from science.files import regular_reader


def _read(path: Path) -> bytes:
    with regular_reader(path) as stream:
        body = stream.read(1_048_577)
    if len(body) > 1_048_576:
        raise ValueError("oversized projected input")
    return body


def main() -> None:
    """The expert worker uses the same case order nine batches later."""
    if Path("../machine.zip").exists():
        raise ValueError("reference archive visible during investigation")
    for batch, count in BATCHES:
        baseline = _read(Path(f"{batch}.out")).splitlines()
        expert = _read(Path(f"{batch + 9}.out")).splitlines()
        for ordinal, left, right in zip(
            range(count), baseline, expert, strict=True
        ):
            prefix = _read(Path(str(batch)) / f"case{ordinal:03}.csv")
            pair = Pair(
                batch=batch,
                ordinal=ordinal,
                prefix_sha256=sha256(prefix).hexdigest(),
                autonomous=diagnose(prefix, left),
                expert=diagnose(prefix, right),
            )
            print(pair.model_dump_json())


if __name__ == "__main__":
    main()
