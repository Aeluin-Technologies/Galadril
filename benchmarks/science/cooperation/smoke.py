"""Run only public development index zero through the frozen study pipeline."""

import json
import sys

from science.allocation.generator import Trial, generate
from science.cooperation.custody import smoke_coordinates
from science.cooperation.factorial import ARMS
from science.cooperation.seal import NAMES, Block
from science.cooperation.statistics.quality import Record, report
from science.evidence import publish


def public_block() -> tuple[Trial]:
    """Build the singleton trial roster independently of statistical releases."""
    split, index, key = smoke_coordinates()
    if split != "development" or index != 0:
        raise ValueError("Expected public development index zero")
    return (generate(key, split, index),)


def summarize(
    blocks: tuple[Block, ...], rows: list[dict[str, Record]]
) -> dict[str, dict[str, object]]:
    """Describe each registered arm and control without interval estimation.

    Raises:
        ValueError: If the one sealed roster and its grades disagree.
    """
    (block,) = blocks
    (row,) = rows
    controls = ("matched", "challenge", "challengeL", "exact")
    if (
        len(set(ARMS)) != 8
        or NAMES != (*ARMS, *controls)
        or set(row) != set(NAMES)
    ):
        raise ValueError("Expected eight arms and all four controls")
    block.verify(block.source)
    for name, result in row.items():
        if result.scores != block.scores.get(name) or (
            name in block.refusals and result.status != block.refusals[name]
        ):
            raise ValueError("Grade differs from the sealed decision")
    return {name: report([row[name]]) for name in NAMES}


def main() -> None:
    """Retain the same evidence and refusal policy as the full study.

    Raises:
        ValueError: If any coordinate or sample size is supplied.
        RuntimeError: If any provider, context or estimation step failed.
    """
    if len(sys.argv) != 1:
        raise ValueError("The smoke check has no parameters")
    from science.cooperation.study import evaluate

    blocks, estimates, rows = evaluate(public_block())
    arms = summarize(blocks, rows)
    (fits,) = estimates
    split, index, _ = smoke_coordinates()
    result = {"split": split, "index": index, "n": 1, "arms": arms}
    publish("results.json", json.dumps(result, allow_nan=False).encode())
    (block,) = blocks
    if block.refusals or any(
        item.status == "estimation_error" for item in fits.values()
    ):
        raise RuntimeError("Retained incomplete smoke evidence")
    print(split, index, "one block", tuple(arms), flush=True)


if __name__ == "__main__":
    main()
