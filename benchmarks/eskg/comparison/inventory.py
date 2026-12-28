"""Exercise the checksummed executable before corpus execution."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.comparison.release import interpreter

if __name__ == "__main__":
    with TemporaryDirectory(dir=os.environ["TEST_TMPDIR"]) as scratch:
        interpreter(Path(scratch))
