"""Discrete events for tandem service stations."""

from collections.abc import Mapping
from heapq import heapreplace
from math import isfinite
from random import Random

from amarth.scenario_contract import Data, Kernel, Method, Stage

_QUEUE_PORTS = ("jobs", "interval", "first", "second", "serversA", "serversB")
_QUEUE_MEASURES = ("waitA", "waitB", "makespan")


def _count(value: float, limit: int) -> int:
    if not 1 <= value <= limit or int(value) != value:
        raise ValueError("Invalid discrete resource count")
    return int(value)


class ServiceQueue:
    """Schedule an independent cohort each tick using two FCFS service stations."""

    contract = Method(
        name="queue",
        version="1",
        capabilities=("discrete_events", "resource_capacity", "waiting_times"),
        assumptions=(
            "deterministic_service",
            "regular_arrivals",
            "empty_initial_queues",
            "first_come_first_served",
        ),
        requirements=(
            "positive_service_times",
            "up_to_256_jobs",
            "up_to_64_parallel_servers",
        ),
        modifiable=_QUEUE_PORTS,
        execution="independent_cohort_per_tick",
        work=256,
        semantics="simulated",
        uncertainty=(),
        stochastic=False,
    )

    def prepare(self, stage: Stage, data: Data) -> Kernel:
        if (
            stage.options
            or stage.inputs.keys() != set(_QUEUE_PORTS)
            or stage.outputs.keys() != set(_QUEUE_MEASURES)
        ):
            raise ValueError("Invalid queue bindings")
        return self

    def advance(
        self,
        inputs: Mapping[str, float],
        previous: Mapping[str, float],
        tick: int,
        rng: Random,
    ) -> Mapping[str, float]:
        interval, first, second = (
            inputs["interval"],
            inputs["first"],
            inputs["second"],
        )
        if not (
            all(map(isfinite, (interval, first, second)))
            and interval >= 0
            and first > 0
            and second > 0
        ):
            raise ValueError("Invalid service times")
        jobs = _count(inputs["jobs"], 256)
        a = [0.0] * _count(inputs["serversA"], 64)
        b = [0.0] * _count(inputs["serversB"], 64)
        wait_a = wait_b = 0.0
        # Identical servers and constant service preserve order. Each heap
        # contains the next release event for each server in its station.
        for job in range(jobs):
            arrival = job * interval
            start = max(arrival, a[0])
            exit_a = start + first
            heapreplace(a, exit_a)
            transfer = max(exit_a, b[0])
            heapreplace(b, transfer + second)
            wait_a += start - arrival
            wait_b += transfer - exit_a
        return {
            "waitA": wait_a / jobs,
            "waitB": wait_b / jobs,
            "makespan": max(b),
        }
