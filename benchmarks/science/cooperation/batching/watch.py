"""Supervise the trusted Linux benchmark worker and record failed groups."""

import json
import os
import signal
import subprocess
from collections.abc import Generator
from contextlib import contextmanager
from threading import Lock
from time import perf_counter_ns
from typing import BinaryIO


def supervise(
    command: list[str],
    wire: bytes,
    env: dict[str, str],
    *,
    descriptor: int | None = None,
) -> None:
    """Bound a fresh session and pass only its designated output directory.

    With no output descriptor the child inherits no additional descriptors.
    Reject a missing or inconsistent binding before launching the process.
    """
    expected = None if descriptor is None else str(descriptor)
    if env.get("GALADRIL_WORKER_FD") != expected or (
        descriptor is not None and descriptor < 3
    ):
        raise ValueError("Invalid worker descriptor binding")
    with subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        start_new_session=True,
        env=env,
        pass_fds=() if descriptor is None else (descriptor,),
    ) as worker:
        try:
            worker.communicate(input=wire, timeout=900)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            worker.wait()
            raise
        if worker.returncode:
            raise subprocess.CalledProcessError(worker.returncode, command)


class Journal:
    """Flush one sanitized record per group after its peer threads have joined."""

    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream
        self._failures: dict[str, str] = {}
        self._lock = Lock()

    @contextmanager
    def attempt(self, arm: str) -> Generator[None]:
        """Retain the exception class for each independently failing arm."""
        try:
            yield
        except Exception as error:
            with self._lock:
                self._failures[arm] = type(error).__name__
            raise

    @contextmanager
    def group(self, index: int) -> Generator[None]:
        """Run groups serially, never copying exception text into evidence."""
        start = perf_counter_ns()
        self._failures.clear()
        status = "completed"
        try:
            yield
        except Exception as error:
            status = type(error).__name__
            raise
        finally:
            record = {
                "group": index,
                "status": status,
                "elapsed_ns": perf_counter_ns() - start,
                "failures": self._failures,
            }
            self._stream.write(
                json.dumps(record, sort_keys=True).encode() + b"\n"
            )
            self._stream.flush()
