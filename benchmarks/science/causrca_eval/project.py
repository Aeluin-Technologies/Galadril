"""Produce the fixed anonymous causRCA partitions in a private action."""

from pathlib import Path

from science.causrca_eval.runner import project_batches

if __name__ == "__main__":
    project_batches(Path("machine.zip"), Path("batches"))
