"""Produce the fixed anonymous causRCA partitions in a private action."""

import sys
from pathlib import Path

from science.causrca_eval.runner import project_batches

if __name__ == "__main__":
    project_batches(Path(sys.argv[1]), Path(sys.argv[2]))
