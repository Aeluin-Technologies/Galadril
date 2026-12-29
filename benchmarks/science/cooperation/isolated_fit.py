"""Fit one selector in a fresh budgeted Linux process without the generator."""

import resource
import sys
from hashlib import sha256
from time import process_time_ns


def _main(selector: str) -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (180, 180))
    memory = 8 * 1024**3
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))

    from science.cooperation.isolation import (
        MAX_BYTES,
        REPLY,
        Reply,
        Result,
        unpack,
    )
    from science.registers.decisions import choice
    from science.registers.estimation import fit

    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    panels = unpack(raw, selector)
    results: list[Result] = []
    for panel in panels:
        scores = panel.scores.get(selector)
        if scores is None:
            results.append(
                Result(panel.source, "provider_error", None, None, 0, 0)
            )
            continue
        observed = fit(tuple(choice(p) for p in scores), panel.responses)
        results.append(
            Result(
                panel.source,
                observed.status,
                observed.amarth,
                observed.official,
                observed.adapter_ns,
                observed.direct_ns,
            )
        )
    reply = Reply(
        sha256(raw).hexdigest(),
        selector,
        tuple(results),
        process_time_ns(),
        resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
    sys.stdout.buffer.write(REPLY.dump_json(reply))


if __name__ == "__main__":
    _main(sys.argv[1])
