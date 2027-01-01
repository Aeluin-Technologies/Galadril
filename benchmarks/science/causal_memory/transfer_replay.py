"""One source fit and three isolated target stages with explicit runfiles."""

import os
import unittest
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from pydantic import BaseModel, ConfigDict, Field
from science.causal_memory.transfer import Sample, fit
from science.causal_memory.transfer_record import deliver, order
from science.contracts import Observation
from science.engine import discover
from science.evidence import publish

_ROOT = Path("benchmarks/science/pilot/replay")
_ROLES = ("current", "history", "reference")


class Panel(BaseModel):
    """One anonymous week or an explicit absence."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )
    index: int = Field(ge=0, lt=4096)
    rows: tuple[tuple[float, float], ...] = Field(max_length=672)

    def direction(self) -> int:
        """Return the orientation proxy based on the observed totals."""
        return order(
            tuple(x for x, _ in self.rows), tuple(y for _, y in self.rows)
        )

    def discovery(self) -> int:
        """Return only a unique direction and leave both kinds of ambiguity open."""
        data = tuple(
            Observation(
                index=i,
                timestamp=str(900 * i),
                values=(("x0", str(x)), ("x1", str(y))),
            )
            for i, (x, y) in enumerate(self.rows)
        )
        edges = discover(data, 3)
        return int(edges[0].source == "x0") if len(edges) == 1 else -1


@dataclass(frozen=True, slots=True, repr=False)
class Signal:
    """Anonymous order and optional discovery result plus private cost log."""

    direction: int
    lag: int
    log: str


def _signal(panel: Panel, history: bool) -> Signal:
    start = perf_counter_ns()
    sign = panel.direction()
    status = "missing" if not panel.rows else "tie" if sign == -1 else "ok"
    lag = -2
    if history:
        flat = journal = 0
        if sign != -1:
            sign, flat, journal = deliver(sign)
        log = (sign, status, perf_counter_ns() - start, flat, journal)
    else:
        if panel.rows:
            try:
                lag = panel.discovery()
            except (ArithmeticError, ValueError):
                status = "provider_error" if sign >= 0 else "tie_provider_error"
        log = (sign, lag, status, perf_counter_ns() - start)
    return Signal(sign, lag, "\t".join(map(str, (panel.index, *log))) + "\n")


def _signals(data: bytes, history: bool) -> tuple[Signal, ...]:
    results: list[Signal] = []
    for i, raw in enumerate(data.splitlines()):
        panel = Panel.model_validate_json(raw)
        if panel.index != i or len(panel.rows) not in (0, 672):
            raise ValueError("Invalid panel alignment")
        results.append(_signal(panel, history))
    return tuple(results)


def _train(
    current: tuple[Signal, ...], old: tuple[Signal, ...], reference: bytes
) -> None:
    samples: list[Sample] = []
    records: list[str] = []
    joined = zip(current, old, reference.splitlines(), strict=True)
    for i, (now, before, line) in enumerate(joined):
        ordinal, block, truth = map(int, line.split(b"\t"))
        if ordinal != i or block < 0 or truth not in (0, 1):
            raise ValueError("Invalid source reference")
        sample = Sample(block, truth, now.direction, now.lag, before.direction)
        samples.append(sample)
        records.append(
            "\t".join(
                map(
                    str,
                    (i, block, truth, sample.current, sample.pcmci, sample.old),
                )
            )
            + "\n"
        )
    policies = fit(tuple(samples))
    publish("train.tsv", "".join(records).encode("ascii"))
    publish(
        "policies.tsv", "".join(p.encode() for p in policies).encode("ascii")
    )


class TransferReplay(unittest.TestCase):
    """Each East action must receive exactly one authorized projection."""

    def test_role(self) -> None:
        job = os.environ["TRANSFER_JOB"]
        self.assertIn(job, ("train", *_ROLES))
        roles = _ROLES if job == "train" else (job,)
        prefix = "transfer_bav_" if job == "train" else "transfer_east_"
        paths = {role: _ROOT / (prefix + role) for role in roles}
        self.assertEqual(set(_ROOT.iterdir()), set(paths.values()))
        start = perf_counter_ns()
        cpu = process_time_ns()
        digests: list[str] = []
        signals: dict[str, tuple[Signal, ...]] = {}
        for role, path in paths.items():
            raw = path.read_bytes()
            digests.append(sha256(raw).hexdigest())
            if role != "reference":
                signals[role] = _signals(raw, role == "history")
                table = "".join(s.log for s in signals[role]).encode("ascii")
                publish(
                    f"{job}-{role}.tsv" if job == "train" else f"{role}.tsv",
                    table,
                )
            elif job == "train":
                _train(signals["current"], signals["history"], raw)
            else:
                publish("reference.tsv", raw)
        costs = (process_time_ns() - cpu, perf_counter_ns() - start, *digests)
        publish(
            f"{job}-cost.tsv",
            ("\t".join(map(str, costs)) + "\n").encode("ascii"),
        )


if __name__ == "__main__":
    _ = unittest.main()
