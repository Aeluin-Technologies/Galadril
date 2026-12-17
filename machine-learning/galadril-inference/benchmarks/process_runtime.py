"""Replay the complete pinned Helpdesk log as independent whole-case cohorts."""

import gzip
import json
from collections import Counter
from collections.abc import Iterator
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from statistics import median
from time import perf_counter_ns
from xml.etree import ElementTree

import httpx
from galadril_inference.models.process import ObjectCentricProcess
from galadril_inference.partition.contracts import Plan, Snapshot
from galadril_inference.partition.execution import Memo, execute

_SOURCE = "https://raw.githubusercontent.com/pm4py/pm4py-core/035cf45457d4b6f66d0324111a2350a6fd52ae06/tests/input_data/helpdesk.xes.gz"
_DIGEST = "fb133a5b70711d523bdbb95279d6bd86d975661ad3d23d23129bfe5121cea453"
_XES = "{http://www.xes-standard.org/}"
type EventRow = dict[str, int | str]


def _elements(
    events: Iterator[tuple[str, object]],
) -> Iterator[ElementTree.Element]:
    """Narrow XML event payloads before reading XES attributes."""
    for kind, element in events:
        if kind != "end" or not isinstance(element, ElementTree.Element):
            raise ValueError("Invalid XES element")
        yield element


def _traces(data: bytes) -> Iterator[list[EventRow]]:
    """Read only one complete trace at a time after verifying the compressed file."""
    with gzip.GzipFile(fileobj=BytesIO(data)) as log:
        for trace in _elements(ElementTree.iterparse(log, events=("end",))):
            if trace.tag != _XES + "trace":
                continue
            identity = next(
                field.attrib["value"]
                for field in trace
                if field.get("key") == "concept:name"
            )
            rows: list[EventRow] = []
            for i, event in enumerate(trace.iterfind(_XES + "event")):
                attributes = {
                    field.attrib["key"]: field.attrib["value"]
                    for field in event
                }
                tick = datetime.fromisoformat(attributes["time:timestamp"])
                if tick.tzinfo is None or tick.microsecond % 1000:
                    raise ValueError("Invalid source precision")
                rows.append(
                    dict(
                        event=f"{identity}/{i}",
                        activity=attributes["concept:name"],
                        case=identity,
                        completed=int(tick.timestamp()) * 1000
                        + tick.microsecond // 1000,
                        resource=attributes["org:resource"],
                        cohort=attributes["service_type"],
                    )
                )
            trace.clear()
            yield rows


def main() -> None:
    """Check all event and object totals and compare cold with incremental execution."""
    data = httpx.get(_SOURCE, timeout=30).raise_for_status().content
    if sha256(data).hexdigest() != _DIGEST:
        raise ValueError("Unexpected Helpdesk revision")
    plan = Plan.model_validate(
        {
            "features": ["event", "activity", "case", "completed", "resource"],
            "version": "1.0.0",
            "axes": [{"field": "cohort", "kind": "category"}],
            "discovery": {
                "series": "helpdesk",
                "parameters": {"optional": "resource"},
            },
        }
    )
    model = ObjectCentricProcess()
    variants: Counter[str] = Counter()
    activities: Counter[str] = Counter()
    runs: list[float] = []
    reused: list[float] = []
    sizes: list[int] = []
    components = (Snapshot.model_validate(trace) for trace in _traces(data))
    for snapshot in model.batches(plan, components, rows=3000):
        if len(snapshot.model_dump_json().encode()) > 1_572_864:
            raise ValueError("Source exceeds the admission envelope")
        memo = Memo()
        start = perf_counter_ns()
        report = execute(
            model,
            plan,
            snapshot,
            memo=memo,
            scope=_DIGEST,
            node_bytes=104 * 1024,
        )
        runs.append((perf_counter_ns() - start) / 1e6)
        start = perf_counter_ns()
        replay = execute(
            model,
            plan,
            snapshot,
            memo=memo,
            scope=_DIGEST,
            node_bytes=104 * 1024,
        )
        reused.append((perf_counter_ns() - start) / 1e6)
        if (
            replay != report
            or memo.hits != len(report.nodes)
            or not report.tables
            or not report.discovery
            or report.discovery.truncated
        ):
            raise ValueError("Invalid or incomplete result")
        sizes.append(
            len(
                json.dumps(
                    report.model_dump_json(), ensure_ascii=False
                ).encode()
            )
        )
        if (
            "processing_ms" in report.tables["summary"][0]
            or "waiting_ms" in report.tables["summary"][0]
        ):
            raise ValueError(
                "Completion timestamps do not establish work or wait durations"
            )
        for row in report.tables["activities"]:
            activities[str(row["activity"])] += int(row["events"])
        for row in report.tables["variants"]:
            variants[str(row["variant"])] += int(row["objects"])
    if (
        activities.total() != 21348
        or variants.total() != 4580
        or max(sizes) > 128 * 1024
    ):
        raise ValueError("Incomplete observation set")
    print(
        json.dumps(
            {
                "events": activities.total(),
                "objects": variants.total(),
                "activities": len(activities),
                "variants": len(variants),
                "batches": len(runs),
                "bytes_max": max(sizes),
                "full_ms": sum(runs),
                "median_ms": median(runs),
                "replay_ms": sum(reused),
                "events_per_second": activities.total() * 1000 / sum(runs),
            }
        )
    )


if __name__ == "__main__":
    main()
