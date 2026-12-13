"""Run the same SDK suite discovered by pytest from the source checkout."""

from pathlib import Path

import pytest

if __name__ == "__main__":
    raise SystemExit(pytest.main([str(Path(__file__).parent)]))
