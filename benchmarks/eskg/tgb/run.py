"""Execute one TGB control on pinned Linux BuildBuddy workers only."""

import json
import os
import resource
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic_ns, process_time_ns
from zipfile import ZipFile

from eskg.download import fetch
from eskg.tgb.replay import GITHUB, POLECAT, capture, compare
from eskg.tgb.revisions import control, select
from eskg.tgb.source import (
    MAX_ARCHIVE,
    REGISTRY,
    Dataset,
    header,
    inspect_archive,
)

PINS = {
    Dataset.POLECAT: (
        15_451_151,
        "f36f16484e9effca2608a7e15532bf87a91c0c8f8c80c24420a1abd73fc4b1f8",
    ),
    Dataset.GITHUB: (
        589_665_629,
        "ddf6b00b011782df1dbe1285e310664aa457e03ff9ee57dd770ec3c14eb39e69",
    ),
}


def main(dataset: Dataset) -> None:
    """Compare exact prefixes and aggregate diagnostics without exporting data."""
    size, digest = PINS[dataset]
    layout = GITHUB if dataset == Dataset.GITHUB else POLECAT
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as root:
        path = Path(root) / "dataset.zip"
        spool = Path(root) / "observations"
        fetch(
            dataset.url, path, max_bytes=MAX_ARCHIVE, sha256=digest, size=size
        )
        with ZipFile(path) as archive:
            members = inspect_archive(archive, dataset)
            clock = "date" if dataset == Dataset.POLECAT else "timestamp"
            if (
                header(archive, members.edges)
                != f"{clock},head,tail,relation_type"
            ):
                raise ValueError("Unexpected TGB event schema")
            if (
                members.types
                and header(archive, members.types) != "node_id,type"
            ):
                raise ValueError("Unexpected TGB node schema")
            print(
                json.dumps(
                    {"dataset": dataset, "sha256": digest, "registry": REGISTRY}
                ),
                flush=True,
            )
            start, cpu = monotonic_ns(), process_time_ns()
            result = capture(archive, members, layout, spool)
            staged, staged_cpu = monotonic_ns(), process_time_ns()
            boundaries = compare(archive, members, result, spool)
            end, end_cpu = monotonic_ns(), process_time_ns()
        with spool.open("rb") as observations:
            instant = int.from_bytes(observations.read(8), "big")
        overlay = control(1, instant)
        if (
            select(overlay, instant, 5) != overlay[0]
            or select(overlay, instant, 9) is not None
            or select(overlay, instant, 12) != overlay[2]
            or select(overlay, instant, 15) is not None
            or select(overlay, instant - 1, 15) != overlay[3]
        ):
            raise ValueError("Incorrect synthetic TGB revision")
        print(
            json.dumps(
                {
                    "dataset": dataset,
                    "archive_bytes": size,
                    "events": layout.events,
                    "nodes": layout.nodes,
                    "node_types": layout.kinds,
                    "relations": len(result.relations),
                    "instants": boundaries,
                    "observed_splits": result.splits,
                    "inclusive_cutoffs": result.thresholds,
                    "nodes_in_first_10m": result.prefix_nodes or None,
                    "verified_checkpoints": len(result.checkpoints),
                    "spool_bytes": spool.stat().st_size,
                    "capture_ns": staged - start,
                    "capture_cpu_ns": staged_cpu - cpu,
                    "compare_ns": end - staged,
                    "compare_cpu_ns": end_cpu - staged_cpu,
                    "process_peak_rss_kib": resource.getrusage(
                        resource.RUSAGE_SELF
                    ).ru_maxrss,
                },
                sort_keys=True,
            ),
            flush=True,
        )


if __name__ == "__main__":
    main(Dataset(sys.argv[1]))
