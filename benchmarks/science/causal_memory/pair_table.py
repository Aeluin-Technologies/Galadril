"""Seal all nominal policies without any network measurements or labels."""

import unittest
from hashlib import sha256
from time import perf_counter_ns, process_time_ns

from science.causal_memory.noisy import paired_frame
from science.evidence import publish


class TableTest(unittest.TestCase):
    """Keep the original actions and probabilities byte for byte."""

    def test_table(self) -> None:
        start, cpu = perf_counter_ns(), process_time_ns()
        rows = [paired_frame(mask) for mask in range(128)]
        original = "".join(
            "\t".join(row.split("\t")[:16]) + "\n" for row in rows
        )
        self.assertEqual(
            sha256(original.encode("ascii")).hexdigest(),
            "448c67cf82eae058b7f65779a3e2c2e638c166c1ef6e8c271a457f55b8f24f24",
        )
        self.assertTrue(all(len(row.split("\t")) == 44 for row in rows))
        costs = (process_time_ns() - cpu, perf_counter_ns() - start)
        publish("pair.tsv", ("\n".join(rows) + "\n").encode("ascii"))
        publish("time.tsv", f"{costs[0]}\t{costs[1]}\n".encode("ascii"))


if __name__ == "__main__":
    _ = unittest.main()
