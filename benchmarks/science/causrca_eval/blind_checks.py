"""Freeze graph-conditional checks with neither labels nor worker rankings."""

from pathlib import Path

from science.causrca_eval.investigation import BATCHES, plan_check
from science.causrca_eval.runner import decode_graph, read_projection


def main() -> None:
    """Read only anonymous expert test panels in their original order."""
    if Path("../machine.zip").exists() or any(Path.cwd().glob("*.out")):
        raise ValueError("private inputs visible during check planning")
    for batch, count in BATCHES:
        folder = Path(str(batch + 9))
        graph = decode_graph(read_projection(folder / "edges.csv"))
        for ordinal in range(count):
            prefix = read_projection(folder / f"case{ordinal:03}.csv")
            print(plan_check(prefix, graph).model_dump_json())


if __name__ == "__main__":
    main()
