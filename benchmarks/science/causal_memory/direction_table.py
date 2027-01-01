"""Produce a complete one-step table in a data-blind action."""

import hashlib
import unittest
from pathlib import Path
from time import perf_counter_ns, process_time_ns

from pydantic import TypeAdapter
from science.causal_memory.direction import Plan, reviews
from science.evidence import publish


class DirectionTable(unittest.TestCase):
    """Seal both hypothetical answers before the private histogram is computed."""

    def test_freeze(self) -> None:
        raw = Path(__file__).with_name("classes.tsv").read_bytes()
        self.assertEqual(
            hashlib.sha256(raw).hexdigest(),
            "bede37a0379fbd6373d5f06ee8c0767c915eac57e1e090f87cb478a01b12a289",
        )
        start = perf_counter_ns()
        cpu = process_time_ns()
        lines: list[bytes] = []
        adapter = TypeAdapter(Plan)
        for key in raw.splitlines():
            size, family = key.split(b"\t")
            for plan in reviews(int(size), tuple(map(int, family.split(b".")))):
                lines.append(key + b"\t" + adapter.dump_json(plan))
        publish("reviews.tsv", b"\n".join(lines) + b"\n")
        publish(
            "duration.tsv",
            f"{perf_counter_ns() - start}\t{process_time_ns() - cpu}\n".encode(
                "ascii"
            ),
        )


if __name__ == "__main__":
    unittest.main()
