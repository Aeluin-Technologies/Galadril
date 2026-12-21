"""Regenerate the reviewed discovery catalog from the official Apache JARs."""

import sys
from pathlib import Path

from projection import project

if __name__ == "__main__":
    catalog, kamelets, output = map(Path, sys.argv[1:])
    output.write_text(project(catalog, kamelets), encoding="utf-8")
