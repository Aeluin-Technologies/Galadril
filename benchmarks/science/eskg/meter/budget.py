"""One supervised attempt, from pre-launch through teardown."""

import os
import resource
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import Never, Self

from .darwin import sample, scratch_bytes
from .policy import (
    CONTROLLER_RESERVATION,
    INGESTION,
    MEMORY,
    QUERY,
    SCRATCH,
    THREADS,
    TOKENS,
    BudgetError,
    Report,
    Role,
)

_SERIAL = threading.Lock()
INTERVAL_S = 0.01


class Budget:
    """Single-use controller ledger. The supervisor owns termination and wait4."""

    def __init__(
        self,
        controller_pid: int,
        scratch: Path,
        *,
        metal: bool = False,
        shared: Report | None = None,
        reserve_controller: bool = False,
    ) -> None:
        if controller_pid != os.getpid():
            raise BudgetError("controller")
        self.scratch = scratch
        self._pid = controller_pid
        self._metal = metal
        if type(reserve_controller) is not bool:
            raise BudgetError("reservation")
        self._reservation = CONTROLLER_RESERVATION if reserve_controller else 0
        self._base = shared
        if shared:
            shared.validate()
            if shared.controller_reservation_bytes != self._reservation:
                raise BudgetError("reservation")
        self._tokens: dict[Role, int] = {
            "document": shared.document if shared else 0,
            "auxiliary": shared.auxiliary if shared else 0,
            "generated": shared.generated if shared else 0,
        }
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._monitor, daemon=True)
        self._error: str | None = None
        self._report: Report | None = None
        self._failed: Report | None = None
        self._samples = shared.samples if shared else 0
        self._gap = shared.max_gap_s if shared else 0.0
        self._started = 0.0
        self._query: float | None = None
        self._worker_cpu = shared.worker_cpu_s if shared else 0.0
        self._threads = shared.peak_threads if shared else 0
        self._scratch = shared.peak_scratch_bytes if shared else 0
        self._device = 0
        self._rss = 0
        self._live: dict[int, int] = {}
        self._peaks: list[int] = []
        self._groups: list[tuple[int, ...]] = []

    def __enter__(self) -> Self:
        if self._started or not _SERIAL.acquire(blocking=False):
            raise BudgetError("concurrency")
        self._started = time.monotonic()
        self._last = self._started
        self._cpu_start = time.process_time()
        try:
            self.check()
            self._thread.start()
            self.check()
        except BaseException:
            self._stop.set()
            if self._thread.is_alive():
                self._thread.join()
            self._failed = self._receipt(False)
            _SERIAL.release()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self._stop.set()
        try:
            self._thread.join()
            if exc_type is None:
                self._finish()
        finally:
            if self._report is None:
                self._failed = self._receipt(False)
            _SERIAL.release()

    def _fail(self, reason: str) -> Never:
        self._error = self._error or reason
        raise BudgetError(self._error)

    @property
    def deadline(self) -> float:
        """Absolute monotonic deadline for the active phase, including inherited cost."""
        if self._query is None:
            return (
                self._started
                + INGESTION
                - (self._base.ingestion_s if self._base else 0)
            )
        return self._query + QUERY - (self._base.query_s if self._base else 0)

    def query(self) -> None:
        """Cross the seal exactly once before releasing any query information."""
        with self._lock:
            self.check()
            if self._query is not None:
                self._fail("phase")
            self._query = time.monotonic()

    def debit(self, role: Role, tokens: int) -> None:
        """Charge a submitted delta, including unsuccessful probes."""
        with self._lock:
            self.check()
            if role not in TOKENS or type(tokens) is not int or tokens < 0:
                self._fail("tokens")
            self._tokens[role] += tokens
            if self._tokens[role] > TOKENS[role]:
                self._fail(role)

    def metal_peak(self, size: int) -> None:
        """Record a positive byte peak from the encoder process."""
        with self._lock:
            if not self._metal or type(size) is not int or size <= 0:
                self._fail("metal")
            self._device = max(self._device, size)
            self.check()

    def watch(self, pid: int) -> None:
        """Register a freshly launched sandbox child before accepting its handshake."""
        with self._lock:
            if (
                type(pid) is not int
                or pid <= 1
                or pid == self._pid
                or pid in self._live
            ):
                self._fail("pid")
            self._live[pid] = len(self._peaks)
            self._peaks.append(0)
            self._groups.append(tuple(self._live.values()))
            self.check()

    def reap(self, pid: int, usage: resource.struct_rusage) -> None:
        """Record final worker CPU and kernel peak RSS even after a timeout."""
        with self._lock:
            if pid not in self._live or usage.ru_maxrss <= 0:
                self._fail("wait4")
            index = self._live.pop(pid)
            self._peaks[index] = max(self._peaks[index], usage.ru_maxrss)
            self._worker_cpu += usage.ru_utime + usage.ru_stime
            if self._error:
                self._record_rss(0)
            else:
                self.check()

    def _monitor(self) -> None:
        next_sample = self._started + INTERVAL_S
        while not self._stop.wait(max(0, next_sample - time.monotonic())):
            with self._lock:
                if self._stop.is_set():
                    return
                try:
                    self.check()
                except BudgetError:
                    return
                except Exception:
                    self._error = "probe"
                    return
            next_sample = max(next_sample + INTERVAL_S, time.monotonic())

    def check(self) -> None:
        """Refuse immediately on any latched breach, probe failure or timeout."""
        with self._lock:
            if self._error:
                raise BudgetError(self._error)
            if not self._started or self._stop.is_set():
                self._fail("inactive")
            self._measure()

    def _measure(self) -> None:
        try:
            self._sample()
        except BudgetError as exc:
            self._fail(str(exc))
        except (OSError, OverflowError, ValueError):
            self._fail("probe")
        now = time.monotonic()
        self._gap = max(self._gap, now - self._last)
        self._last = now
        self._samples += 1
        if now > self.deadline:
            self._fail("timeout")

    def _sample(self) -> None:
        controller = sample(self._pid)
        if not controller:
            self._fail("controller")
        rss, threads = controller
        for pid, index in self._live.items():
            worker = sample(pid)
            if worker:
                self._peaks[index] = max(self._peaks[index], worker[0])
                threads += worker[1]
        self._threads = max(self._threads, threads)
        self._record_rss(rss)
        if threads > THREADS:
            self._fail("threads")
        if self._rss + self._device > MEMORY:
            self._fail("memory")
        self._scratch = max(self._scratch, scratch_bytes(self.scratch))
        if self._scratch > SCRATCH:
            self._fail("scratch")

    def _record_rss(self, rss: int) -> None:
        worker_peak = max(
            (sum(self._peaks[i] for i in group) for group in self._groups),
            default=0,
        )
        high_water = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if high_water <= 0:
            self._fail("peak_rss")
        controller_peak = max(rss, high_water)
        self._rss = max(
            self._rss, worker_peak + max(controller_peak, self._reservation)
        )
        if self._reservation and controller_peak > self._reservation:
            self._fail("controller_memory")

    def _finish(self) -> None:
        if self._error:
            raise BudgetError(self._error)
        if self._live or self._query is None:
            self._fail("incomplete")
        if self._metal and not self._device:
            self._fail("metal")
        self._measure()
        receipt = self._receipt(True)
        receipt.validate()
        self._report = receipt

    def _receipt(self, complete: bool) -> Report:
        end = time.monotonic()
        seal = self._query if self._query is not None else end
        base = self._base
        controller_cpu = (
            time.process_time()
            - self._cpu_start
            + (base.controller_cpu_s if base else 0)
        )
        return Report(
            ingestion_s=seal
            - self._started
            + (base.ingestion_s if base else 0),
            query_s=end - seal + (base.query_s if base else 0),
            cpu_s=controller_cpu + self._worker_cpu,
            peak_rss_bytes=max(self._rss, base.peak_rss_bytes if base else 0),
            peak_metal_bytes=max(
                self._device, base.peak_metal_bytes if base else 0
            ),
            peak_threads=self._threads,
            peak_scratch_bytes=self._scratch,
            document=self._tokens["document"],
            auxiliary=self._tokens["auxiliary"],
            generated=self._tokens["generated"],
            controller_cpu_s=controller_cpu,
            worker_cpu_s=self._worker_cpu,
            samples=self._samples,
            max_gap_s=max(self._gap, end - self._last),
            complete=complete,
            controller_reservation_bytes=self._reservation,
        )

    def failed_attempt(self) -> Report:
        """Expose partial counters on failure without granting replay authority."""
        if self._failed is None:
            raise BudgetError("no_failure")
        return self._failed

    def report(self) -> Report:
        """Return a transferable receipt only after successful validated teardown."""
        if self._report is None:
            raise BudgetError("incomplete")
        return self._report
