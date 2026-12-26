"""In-process Metal accounting for the single-device Apple Silicon profile."""

import ctypes
import sys
from collections.abc import Callable
from functools import cache


def _number[**P](
    call: Callable[P, object], *args: P.args, **kwargs: P.kwargs
) -> int:
    value = call(*args, **kwargs)
    if not isinstance(value, int) or value < 0:
        raise RuntimeError("metal_counter")
    return value


@cache
def _device() -> tuple[int, int, ctypes.CDLL]:
    if sys.platform != "darwin":
        raise RuntimeError("metal_platform")
    metal = ctypes.CDLL("/System/Library/Frameworks/Metal.framework/Metal")
    objc = ctypes.CDLL("/usr/lib/libobjc.A.dylib")
    create = metal.MTLCreateSystemDefaultDevice
    create.argtypes = []
    create.restype = ctypes.c_void_p
    selector = objc.sel_registerName
    selector.argtypes = [ctypes.c_char_p]
    selector.restype = ctypes.c_void_p
    device = _number(create)
    query = _number(selector, b"currentAllocatedSize")
    if not device or not query:
        raise RuntimeError("metal_device")
    send = objc.objc_msgSend
    send.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    send.restype = ctypes.c_size_t
    return device, query, objc


def allocated_bytes() -> int:
    """Read the default device inside the encoder, never in the grader.

    The retained device lives until the single-use worker exits. The value
    is instantaneous. A positive peak is required for a Metal run.
    """
    device, query, objc = _device()
    return _number(objc.objc_msgSend, device, query)
