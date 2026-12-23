"""Write a GitHub Actions summary without echoing private logs."""

import sys

from science.operations.pair import workflow_report


def main(args: list[str]) -> int:
    """Fail closed on missing evidence for a successful test."""
    if (
        len(args) != 2
        or args[0] not in ("local", "ray")
        or args[1] not in ("success", "failure")
    ):
        return 2
    try:
        print(workflow_report(sys.stdin, args[0], args[1] == "success"))
    except ValueError:
        print("❌ Invalid or incomplete benchmark evidence")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
