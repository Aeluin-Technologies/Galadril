"""Inject fixed process attributes before exec, leaving worker inputs untouched."""

import sys
from collections.abc import Iterator

_SETUP = """
import os
import resource
import signal
import sys

signal.signal(signal.SIGXFSZ,signal.SIG_DFL)
mode = sys.argv[1]
if mode == "cpu-ceiling":
    resource.setrlimit(resource.RLIMIT_CPU, (1, 1))
elif mode == "ignore-term":
    signal.signal(signal.SIGTERM,signal.SIG_IGN)
elif mode == "ignore-cpu":
    signal.signal(signal.SIGXCPU,signal.SIG_IGN)
elif mode == "ignore-file":
    signal.signal(signal.SIGXFSZ,signal.SIG_IGN)
elif mode == "blocked":
    signal.pthread_sigmask(signal.SIG_BLOCK,{signal.SIGTERM, signal.SIGXCPU})
elif mode != "baseline":
    raise ValueError(mode)
os.execv(sys.argv[2], sys.argv[2:])
"""


def inherited_attributes(
    command: list[str],
) -> Iterator[tuple[str, bool, list[str]]]:
    """The positive controls distinguish setup failure from a broken launcher."""
    for mode in (
        "baseline",
        "blocked",
        "ignore-term",
        "ignore-file",
        "ignore-cpu",
        "cpu-ceiling",
    ):
        yield (
            mode,
            mode in {"baseline", "blocked"},
            [sys.executable, "-I", "-c", _SETUP, mode, *command],
        )
