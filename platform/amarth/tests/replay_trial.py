"""Recompute both public test inputs for the private PostgreSQL round trip."""

import sys
from contextlib import redirect_stdout
from pathlib import Path

from amarth.trials.paired import study
from amarth.trials.transfer import present
from eskg.capacity.resources import emit, sample


def main() -> None:
    """Emit two bounded records. Neither record chooses the trusted manifest."""
    data = Path(__file__).with_name("fixtures")
    emit("worker", sample())
    raw = (data / "yates.oats.txt").read_bytes()
    protocol = (data.parents[1] / "PAIRED_TRIAL.md").read_bytes()
    archive = (data / "yates.replay.json").read_bytes()
    changed = raw.replace(
        b"16\t3\t80\t0\tGoldenRain\tB1\t20\t28",
        b"16\t3\t84\t0\tGoldenRain\tB1\t21\t28",
        1,
    )
    with redirect_stdout(sys.stderr):
        historical = present(raw, protocol, archive)
        simulated = study(changed)
    print(historical.model_dump_json())
    print(simulated.archive().decode("utf-8"))


if __name__ == "__main__":
    main()
