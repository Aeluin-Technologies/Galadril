"""Fit only after the external custodian has verified the blind action."""

import json
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns

from eskg.capacity.resources import sample
from science.cooperation.dispatch import execute
from science.cooperation.separation import Cohort, verify_packet
from science.cooperation.staging import read_input
from science.evidence import publish

DEVELOPMENT = Cohort(
    100,
    "09d2f6a893dc593fb3ed75ffa904af02f6653a3c119d0e047cab9d1d0f1cb184",
    "c4f7ad59511c4ee5ef1fe264057d58108a6c3fd883f2265ea037e8f5f2ab1975",
    "d46cd4d56ad2115b0e646a1e3e28b9c60008ceb5e18b114657949e3f418daab5",
)
VALIDATION = Cohort(
    200,
    "e51beb6b45f34943f2ad8dd076cca0c0850982391987f5e82579bbe622de53f5",
    "79014f478263b6bd7907c286910935fba2e33ed51648c39b673e00d68073cbe8",
    "23fe178f4f782515e577d3263c35ca47c824c9d4125f4ac89cb241d63252458f",
)


def main() -> None:
    """Verify the registered packet before rotating the original 32 fits.

    Raises:
        ValueError: An opening, order, fit or resource control failed.
        OSError: A source, receipt, worker or output could not be opened.
        subprocess.SubprocessError: A selector failed or timed out.
    """
    start = perf_counter_ns()
    before = sample()
    raw = read_input("fit", Path("benchmarks/science"))
    digest = sha256(raw).hexdigest()
    cohort = DEVELOPMENT if digest == DEVELOPMENT.packet else VALIDATION
    panels = verify_packet(cohort, raw)
    batches = execute(panels)
    record = {
        "phase": "fit",
        "count": len(panels),
        "frames": cohort.frames,
        "scores": cohort.scores,
        "packet": digest,
        "elapsed_ns": perf_counter_ns() - start,
        "before": before,
        "after": sample(),
        "selectors": {k: b.costs for k, b in batches.items()},
    }
    publish("stage.json", json.dumps(record, allow_nan=False).encode())


if __name__ == "__main__":
    main()
