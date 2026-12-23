"""Entrypoint for the isolated prediction worker."""

import sys

from science.engine.runner import serve

if __name__ == "__main__":
    raise SystemExit(serve(sys.stdin.buffer, sys.stdout.buffer))
