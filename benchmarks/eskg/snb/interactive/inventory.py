"""Collect public software checksums without executing downloaded content."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from eskg.download import fetch
from eskg.snb.interactive.inputs import artifacts


def main() -> None:
    """Collect all independent captures before failing on missing artifacts."""
    errors = 0
    with TemporaryDirectory(dir="/tmp") as scratch:
        for name, url in artifacts().items():
            file = Path(scratch) / name
            try:
                digest = fetch(url, file, max_bytes=200_000_000)
                print(
                    json.dumps(
                        {
                            "artifact": name,
                            "bytes": file.stat().st_size,
                            "sha256": digest,
                        }
                    ),
                    flush=True,
                )
                file.unlink()
            except (RuntimeError, ValueError) as error:
                print(
                    json.dumps({"artifact": name, "error": str(error)}),
                    flush=True,
                )
                errors += 1
    if errors:
        raise RuntimeError(f"{errors} missing artifacts")


if __name__ == "__main__":
    main()
