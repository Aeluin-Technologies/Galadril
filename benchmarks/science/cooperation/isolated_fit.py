"""Fit one selector in a fresh budgeted Linux process without the generator."""

import resource
import sys
from contextlib import ExitStack
from hashlib import sha256
from socket import socket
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
    with ExitStack() as stack:
        gate = (
            stack.enter_context(socket(fileno=int(sys.argv[2])))
            if len(sys.argv) == 3
            else None
        )
        for panel in panels:
            if gate is not None and gate.recv(1) != b"G":
                raise ValueError("Missing or invalid execution token")
            scores = panel.scores.get(selector)
            if scores is None:
                result = Result(
                    panel.source, "provider_error", None, None, 0, 0
                )
            else:
                observed = fit(
                    tuple(choice(p) for p in scores), panel.responses
                )
                result = Result(
                    panel.source,
                    observed.status,
                    observed.amarth,
                    observed.official,
                    observed.adapter_ns,
                    observed.direct_ns,
                )
            results.append(result)
            if gate is not None:
                gate.sendall(b"K")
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
