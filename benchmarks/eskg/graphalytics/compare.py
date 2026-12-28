"""Compare complete private candidate files with approved Graphalytics outputs."""

import argparse
import json
from pathlib import Path
from time import perf_counter_ns

from eskg.graphalytics.validation import ALGORITHMS, compare


class Inputs(argparse.Namespace):
    """Required positionals validated by the argument parser."""

    algorithm: str
    vertices: Path
    reference: Path
    candidate: Path


def main() -> None:
    """Check a single applicable pair, failing on any mismatched vertex."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("algorithm", choices=sorted(ALGORITHMS))
    parser.add_argument("vertices", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    options = parser.parse_args(namespace=Inputs())
    start = perf_counter_ns()
    rows = compare(
        options.algorithm,
        options.vertices,
        options.reference,
        options.candidate,
    )
    print(
        json.dumps(
            {
                "algorithm": options.algorithm,
                "vertices": rows,
                "validation_ns": perf_counter_ns() - start,
                "matched": True,
            }
        )
    )


if __name__ == "__main__":
    main()
