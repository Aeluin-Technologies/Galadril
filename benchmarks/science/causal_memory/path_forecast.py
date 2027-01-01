"""Networkless, label-free Amarth planning on opaque discharge panels."""

import unittest
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from pydantic import BaseModel, ConfigDict, Field
from science.causal_memory.noisy import frame
from science.causal_memory.path_review import seal
from science.contracts import Observation
from science.engine import discover
from science.evidence import publish


class Panel(BaseModel):
    """Opaque simultaneous measurements, never station or graph coordinates."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        strict=True,
        allow_inf_nan=False,
        hide_input_in_errors=True,
    )
    index: int = Field(ge=0, lt=124)
    rows: tuple[tuple[float, float, float, float], ...] = Field(max_length=672)

    def predict(self) -> int:
        """Return the unthresholded-by-us directed cross-channel mask."""
        data = tuple(
            Observation(
                index=i,
                timestamp=str(i * 900),
                values=tuple(
                    (f"x{j}", str(value)) for j, value in enumerate(row)
                ),
            )
            for i, row in enumerate(self.rows)
        )
        aliases = ("x0", "x1", "x2", "x3")
        mask = 0
        for edge in discover(data, 3):
            i, j = aliases.index(edge.source), aliases.index(edge.target)
            bit = 1 << (4 * i + j)
            if i == j or mask & bit:
                raise ValueError("Duplicate or self proposal")
            mask |= bit
        return mask


class PathForecast(unittest.TestCase):
    """One proposal per panel. Freeze every control before releasing labels."""

    def test_forecast(self) -> None:
        start = perf_counter_ns()
        cpu = process_time_ns()
        folder = Path("benchmarks/science/pilot/replay")
        self.assertFalse((folder / "product.zip").exists())
        source = folder / "path-windows.jsonl"
        self.assertLess(source.stat().st_size, 16_000_000)
        raw = source.read_bytes()
        self.assertTrue(raw.endswith(b"\n"))
        logs: list[str] = []
        for i, line in enumerate(raw.splitlines()):
            panel = Panel.model_validate_json(line)
            self.assertEqual(panel.index, i)
            self.assertIn(len(panel.rows), (0, 672))
            before = perf_counter_ns()
            status, mask = "empty", -1
            if panel.rows:
                try:
                    mask = panel.predict()
                    status = "ok"
                except (ValueError, ArithmeticError, RuntimeError):
                    status = "failed"
            logs.append(f"{i}\t{status}\t{mask}\t{perf_counter_ns() - before}")
        publish("plans.tsv", ("\n".join(logs) + "\n").encode("ascii"))
        table, flat, journal = seal()
        publish("policies.tsv", table)
        before = perf_counter_ns()
        publish(
            "noisy.tsv",
            "".join(frame(i) + "\n" for i in range(128)).encode("ascii"),
        )
        noisy = perf_counter_ns() - before
        record = (
            sha256(raw).hexdigest(),
            len(logs),
            flat,
            journal,
            noisy,
            process_time_ns() - cpu,
            perf_counter_ns() - start,
        )
        publish(
            "costs.tsv", ("\t".join(map(str, record)) + "\n").encode("ascii")
        )


if __name__ == "__main__":
    unittest.main()
