"""Freeze every possible simulated response before the private grader runs."""

import sys
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from pathlib import Path

from pydantic import TypeAdapter

from science.causrca_eval.checks import CheckPlan
from science.causrca_eval.open_inspection import (
    Decision,
    Readings,
    challenge,
    inspect,
)
from science.causrca_eval.runner import read_projection

_MINIMAL = "1f8b18bd8997e74b59efcdaa9100695b1754d0f96b9b2ca8be2bbfbf6e7c02d1"
_BROAD = "4f5068f57fd218c5be0ff77a9b51467532c7415eaedaa661661234ef008c1cc4"


@dataclass(frozen=True, slots=True)
class Response:
    """Paired alternatives for the identical, possibly incomplete panel."""

    readings: Readings
    minimal: Decision
    expanded: Decision


@dataclass(frozen=True, slots=True)
class Trial:
    """A challenge bound to the exact graph, observation and prior protocols."""

    minimal: CheckPlan
    expanded: CheckPlan
    question: str | None
    responses: tuple[Response, ...]


_TABLE = TypeAdapter(Trial)


def freeze(minimal: CheckPlan, expanded: CheckPlan) -> Trial:
    """Build both response tables without accessing any realized answer."""
    if (
        minimal.prefix_sha256 != expanded.prefix_sha256
        or minimal.graph_sha256 != expanded.graph_sha256
        or minimal.checks != expanded.checks
        or not set(minimal.rivals).issubset(expanded.rivals)
    ):
        raise ValueError("unpaired diagnostic plans")
    question = challenge(expanded.rivals, minimal.checks)
    slots = (False, True, None) if question is not None else (None,)
    responses: list[Response] = []
    for answers in product(slots, repeat=3):
        panel = Readings(*answers)
        responses.append(
            Response(
                panel,
                inspect(minimal.rivals, question, panel, open_world=False),
                inspect(expanded.rivals, question, panel, open_world=True),
            )
        )
    return Trial(minimal, expanded, question, tuple(responses))


def encode(trial: Trial) -> bytes:
    """Bind the complete ordered response table to one newline-framed row."""
    return _TABLE.dump_json(trial) + b"\n"


def _plans(path: Path, expected: str) -> tuple[CheckPlan, ...]:
    raw = read_projection(path)
    if sha256(raw).hexdigest() != expected:
        raise ValueError("changed inspection stream")
    return tuple(
        CheckPlan.model_validate_json(line) for line in raw.splitlines()
    )


def main() -> None:
    """Accept only the two precommitted anonymous streams."""
    if Path("../pilot/replay/machine.zip").exists():
        raise ValueError("grader archive visible during forecasting")
    primary = _plans(Path("checks.jsonl"), _MINIMAL)
    expanded = _plans(Path("sensitivity.jsonl"), _BROAD)
    for pair in zip(primary, expanded, strict=True):
        sys.stdout.buffer.write(encode(freeze(*pair)))


if __name__ == "__main__":
    main()
