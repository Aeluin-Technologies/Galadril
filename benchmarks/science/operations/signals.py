"""Fixed PromQL for the Galadril OTLP and Ray collection paths."""

from dataclasses import dataclass
from enum import StrEnum


class Engine(StrEnum):
    """Runtime selected for the trial."""

    JVM = "jvm"
    NATIVE = "native"


@dataclass(frozen=True, slots=True)
class Window:
    """One bounded interval (start, end] in whole UTC epoch seconds."""

    start: int
    end: int
    engine: str

    def __post_init__(self) -> None:
        if (
            type(self.start) is not int
            or type(self.end) is not int
            or self.start < 0
            or not 60 <= self.end - self.start <= 86400
        ):
            raise ValueError("Expected 60 seconds to one day")
        Engine(self.engine)


def queries(window: Window) -> dict[str, str]:
    """Build anonymized aggregates over one common range without carry-in."""
    period = f"[{window.end - window.start}s]"
    intake = f'service_name="galadril-intake",galadril_intake_engine="{Engine(window.engine).value}"'
    vision = 'service_name="galadril-vision"'
    ray = 'job="ray"'
    result: dict[str, str] = {}
    for boundary, metric, labels in (
        ("intake_route", "galadril_intake_route", intake),
        ("intake_connector", "galadril_intake_connector", intake),
        ("vision_step", "galadril_vision_step", vision),
        (
            "ray_round_trip",
            "galadril_vision_phase",
            vision + ',galadril_vision_timing_phase="ray_round_trip"',
        ),
    ):
        buckets = f"{metric}_duration_seconds_bucket{{{labels}}}{period}"
        count = f"{metric}_duration_seconds_count{{{labels}}}{period}"
        result[f"{boundary}_per_second"] = f"sum(rate({count}))"
        for q in (50, 95, 99):
            result[f"{boundary}_p{q}_seconds"] = (
                f"histogram_quantile({q / 100},sum by (le)(rate({buckets})))"
            )
    for event in ("saturated", "reconnect", "failed", "delivered"):
        result[f"connector_{event}_per_second"] = (
            f'sum(rate(galadril_intake_connector_events_total{{{intake},galadril_intake_event="{event}"}}{period}))'
        )
    for outcome in ("completed", "failed", "cancelled"):
        result[f"vision_tasks_{outcome}_per_second"] = (
            f'sum(rate(galadril_vision_task_completed_total{{{vision},galadril_vision_outcome="{outcome}"}}{period}))'
        )
    for name, gauge, labels in (
        ("intake_heap_bytes", "galadril_intake_heap_used_bytes", intake),
        ("vision_active_tasks", "galadril_vision_task_active", vision),
        ("vision_memory_bytes", "process_memory_usage_bytes", vision),
        ("ray_cpu_utilization", "ray_node_cpu_utilization", ray),
        ("ray_cgroup_bytes", "ray_node_cgroup_mem_used", ray),
        ("ray_node_bytes", "ray_node_mem_used", ray),
    ):
        result[f"peak_series_{name}"] = (
            f"max(max_over_time({gauge}{{{labels}}}{period}))"
        )
    result["vision_cpu_cores"] = (
        f"sum(rate(process_cpu_time_seconds_total{{{vision}}}{period}))"
    )
    return result
