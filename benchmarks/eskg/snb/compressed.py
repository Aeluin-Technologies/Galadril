"""Streaming input for verified SNB archives, without intermediate extraction."""

from pathlib import Path
from typing import BinaryIO

import pyarrow


def open_zstd(path: Path) -> BinaryIO:
    """Open one local Zstandard stream. Callers own closing the stream."""
    return pyarrow.input_stream(str(path), compression="zstd")
