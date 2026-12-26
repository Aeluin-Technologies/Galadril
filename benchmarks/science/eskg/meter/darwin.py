"""Darwin process and disposable store probes."""

import ctypes
import errno
import os
import stat
import sys
from collections.abc import Callable
from functools import cache
from pathlib import Path

from .policy import SCRATCH, BudgetError


@cache
def _probe() -> Callable[
    [int, int, int, ctypes.Array[ctypes.c_char], int], object
]:
    if sys.platform != "darwin":
        raise BudgetError("platform")
    info = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pidinfo
    info.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    ]
    info.restype = ctypes.c_int
    return info


def sample(pid: int) -> tuple[int, int] | None:
    """Return resident bytes and task thread count or await a mandatory wait4."""
    # Darwin sys/proc_info.h: PROC_PIDTASKINFO, six uint64_t and twelve int32_t.
    buf = ctypes.create_string_buffer(96)
    result = _probe()(pid, 4, 0, buf, len(buf))
    if result == 0 and ctypes.get_errno() == errno.ESRCH:
        return None
    if result != len(buf):
        raise BudgetError("pidinfo")
    rss = int.from_bytes(buf.raw[8:16], "little")
    threads = int.from_bytes(buf.raw[84:88], "little", signed=True)
    if threads < 1:
        return None
    return rss, threads


_DIRECTORY = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY


def _walk(directory: int, total: int) -> int:
    with os.scandir(directory) as entries:
        for entry in entries:
            info = entry.stat(follow_symlinks=False)
            total += max(info.st_size, info.st_blocks * 512)
            if total > SCRATCH:
                return total
            if stat.S_ISDIR(info.st_mode):
                child = os.open(entry.name, _DIRECTORY, dir_fd=directory)
                try:
                    if not os.path.samestat(info, os.fstat(child)):
                        raise BudgetError("scratch_changed")
                    total = _walk(child, total)
                finally:
                    os.close(child)
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise BudgetError("scratch_link")
    return total


def scratch_bytes(root: Path) -> int:
    """Charge logical or allocated bytes, whichever is greater, rejecting links."""
    directory = os.open(root, _DIRECTORY)
    try:
        return _walk(directory, 0)
    except RecursionError as exc:
        raise BudgetError("scratch_depth") from exc
    finally:
        os.close(directory)
