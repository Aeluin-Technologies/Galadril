"""Freeze graph-conditional checks with neither labels nor worker rankings."""

import sys
from pathlib import Path

from science.causrca_eval.investigation import BATCHES, plan_check
from science.causrca_eval.runner import decode_graph, read_projection


def main() -> None:
    """Read only anonymous expert test panels in their original order."""
    if sys.argv[1:] not in ([], ["--sensitivity"]):
        raise ValueError("unexpected inspection profile")
    if Path("../machine.zip").exists() or any(Path.cwd().glob("*.out")):
        raise ValueError("private inputs visible during check planning")
    for batch, count in BATCHES:
        folder = Path(str(batch + 9))
        graph = decode_graph(read_projection(folder / "edges.csv"))
        for ordinal in range(count):
            prefix = read_projection(folder / f"case{ordinal:03}.csv")
            plan = plan_check(
                prefix, graph, include_redundant=len(sys.argv) == 2
            )
            print(plan.model_dump_json())


if __name__ == "__main__":
    main()
