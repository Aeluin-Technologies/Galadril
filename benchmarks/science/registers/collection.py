"""Shared blinded transfer for the effect and verification-budget studies."""

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import batched
from time import perf_counter_ns

from eskg.capacity.resources import percentiles
from science.evidence import create
from science.registers.cohorts import ENVIRONMENTS, SUBJECTS
from science.registers.triad_reader import Evidence, Request, link
from science.registers.triads import Booking

_BATCH = SUBJECTS * 5


def collect(
    profile: str,
    items: tuple[Request, ...],
    roster: tuple[Booking, ...],
    costs: dict[str, object],
) -> tuple[list[Evidence], str]:
    """Collect every booking and return the digest of the ordered archive."""
    stream = sha256()
    if len(items) != len(roster) or len(items) != ENVIRONMENTS * SUBJECTS:
        raise ValueError("Incomplete input roster")
    received: list[Evidence] = []
    times: list[int] = []
    size = 0
    start = perf_counter_ns()
    with (
        create(profile + ".bin") as archive,
        ThreadPoolExecutor(max_workers=4) as pool,
    ):
        for batch in pool.map(
            link,
            batched(items, _BATCH, strict=True),
            batched(roster, _BATCH, strict=True),
        ):
            size += archive.write(batch.wire)
            stream.update(batch.wire)
            times.append(batch.elapsed_ns)
            received.extend(batch.evidence)
    if len(received) != ENVIRONMENTS * SUBJECTS or len(
        {e.revision for e in received}
    ) != len(received):
        raise ValueError("Missing or repeated booking revision")
    costs.update(
        transfer_wall_ns=perf_counter_ns() - start,
        transfer_batch_ns=percentiles(times),
        batch_size=_BATCH,
        archive_bytes=size,
    )
    return received, stream.hexdigest()
