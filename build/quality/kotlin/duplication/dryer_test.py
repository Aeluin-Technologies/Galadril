"""Block structural duplicates across all production Kotlin source files."""

import sys
from pathlib import Path

from kotlin_dryer import check

if __name__ == "__main__":
    sources = [Path(argument) for argument in sys.argv[1:]]
    measured = check(sources)
    print(
        f"Dryer Kotlin scanned {len(sources)} sources, {measured} eligible functions, 0 candidates"
    )
