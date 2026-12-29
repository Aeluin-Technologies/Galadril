"""Retain every selector, refusal and resource charge in the registered order."""

import json
import subprocess
from hashlib import sha256
from time import perf_counter_ns

from pydantic import TypeAdapter
from science.cooperation.axes import BATCHES, verify_order
from science.cooperation.isolation import Batch, Panel
from science.cooperation.rotation import rotating
from science.evidence import publish

_BATCH = TypeAdapter(Batch)


def _dispatch(
    panels: tuple[Panel, ...], group: tuple[str, ...], index: int, digest: str
) -> dict[str, Batch]:
    start = perf_counter_ns()
    trace: list[tuple[int, str]] = []

    def record(panel: int, selector: str) -> None:
        trace.append((panel, selector))

    try:
        completed = rotating(panels, group, record=record)
        verify_order(group, len(panels), trace)
        if set(completed) != set(group) or any(
            batch.digest != digest for batch in completed.values()
        ):
            raise ValueError("Changed inputs or roster")
    except (
        ValueError,
        OSError,
        subprocess.SubprocessError,
        RuntimeError,
    ) as exc:
        publish(
            "failure.json",
            json.dumps(
                {
                    "group": group,
                    "reason": type(exc).__name__,
                    "elapsed_ns": perf_counter_ns() - start,
                    "n": len(panels),
                    "packet": digest,
                    "completed": trace,
                }
            ).encode(),
        )
        raise
    publish(f"order-{index}.json", json.dumps(trace).encode())
    return completed


def execute(panels: tuple[Panel, ...]) -> dict[str, Batch]:
    """Dispatch all selectors against one shared packet, retaining errors.

    Raises:
        ValueError: A selector, input or order check failed.
        OSError: The launcher or private evidence sink was unavailable.
        subprocess.SubprocessError: A selector terminated or timed out.
    """
    packet = b"".join(p.wire + b"\n" for p in panels)
    digest = sha256(packet).hexdigest()
    publish("packet.jsonl", packet)
    batches: dict[str, Batch] = {}
    for index, group in enumerate(BATCHES):
        completed = _dispatch(panels, group, index, digest)
        for selector in group:
            batch = completed[selector]
            publish(selector + ".json", _BATCH.dump_json(batch))
            batches[selector] = batch
    return batches
