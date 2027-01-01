"""Publish the locked graph census without acquiring data or invoking an estimator."""

import unittest
from time import perf_counter_ns, process_time_ns

from science.causal_memory.identification_study import census
from science.evidence import publish


class Census(unittest.TestCase):
    """Preserve every labeled class and every price offer in the locked scope."""

    def test_complete_domain(self) -> None:
        start = perf_counter_ns()
        cpu = process_time_ns()
        counts: list[str] = []
        lines: list[str] = []
        sensitivity: list[str] = []
        for names in (("x", "y", "z"), ("x", "y", "z", "w")):
            row, instances = census(names)
            counts.append(row)
            for primary, rebuilt in instances:
                lines.append(primary)
                sensitivity.append(rebuilt)
        self.assertEqual(
            len(lines), len({tuple(s.split("\t")[:4]) for s in lines})
        )
        publish("without.tsv", ("\n".join(sensitivity) + "\n").encode("ascii"))
        publish("counts.tsv", ("\n".join(counts) + "\n").encode("ascii"))
        publish("instances.tsv", ("\n".join(lines) + "\n").encode("ascii"))
        publish(
            "clocks.tsv",
            f"{perf_counter_ns() - start}\t{process_time_ns() - cpu}\n".encode(
                "ascii"
            ),
        )


if __name__ == "__main__":
    unittest.main()
