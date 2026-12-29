"""Freeze paired explanations in a networkless action without the archive."""

from pathlib import Path

from science.causrca_eval.investigation import BATCHES, freeze_pair
from science.causrca_eval.runner import read_projection


def main() -> None:
    """The expert worker uses the same case order nine batches later."""
    if Path("../machine.zip").exists():
        raise ValueError("reference archive visible during investigation")
    for batch, count in BATCHES:
        baseline = read_projection(Path(f"{batch}.out")).splitlines()
        expert = read_projection(Path(f"{batch + 9}.out")).splitlines()
        for ordinal, left, right in zip(
            range(count), baseline, expert, strict=True
        ):
            prefix = read_projection(Path(str(batch)) / f"case{ordinal:03}.csv")
            pair = freeze_pair(batch, ordinal, prefix, left, right)
            print(pair.model_dump_json())


if __name__ == "__main__":
    main()
