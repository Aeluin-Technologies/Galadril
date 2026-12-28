"""Single-process timing of the fixed, generated comparison report."""

import sys
from io import BytesIO
from statistics import median, quantiles
from time import perf_counter_ns

from science.amarth_inference.comparison import compare, load


def measure(report: bytes) -> None:
    """Time parsing separately from I/O and verify each estimate and refusal."""
    times: dict[str, list[int]] = {}
    for trial in range(31):
        start = perf_counter_ns()
        cases = load(BytesIO(report))
        stages = {"parse": perf_counter_ns() - start}
        for case, truth in zip(
            cases, (0.25, 0.475, 0.025, -0.5, None), strict=True
        ):
            part: dict[str, int] = {}
            result = compare(case, durations=part)
            if truth is None:
                if result is not None:
                    raise ValueError("unexpected fit")
                continue
            if result is None or any(
                abs(value - truth) > 1e-10 for value in result
            ):
                raise ValueError("estimator mismatch")
            for key, elapsed in part.items():
                stages[key] = stages.get(key, 0) + elapsed
        if trial == 0:
            print("first_ns", stages)
        else:
            for key, elapsed in stages.items():
                times.setdefault(key, []).append(elapsed)
    for key, values in times.items():
        print(
            key,
            "median_ns",
            median(values),
            "p95_ns",
            quantiles(values, n=20, method="inclusive")[-1],
        )


if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("Pass reports.csv on standard input")
    measure(sys.stdin.buffer.read(4097))
