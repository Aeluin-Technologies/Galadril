"""Inputs for the official SNB PostgreSQL and BI reference workflows."""

from enum import StrEnum
from pathlib import PurePosixPath


class Workload(StrEnum):
    """The two families use different data generators and release layouts."""

    INTERACTIVE = "interactive"
    BI = "bi"


SIZES = {
    1: {
        "initial": 222302549,
        "updates": 79580826,
        "parameters": 513588,
        "batch": 317616424,
        "factors": 9150532,
    },
    10: {
        "initial": 2452429726,
        "updates": 898239423,
        "parameters": 731295,
        "batch": 3179281460,
        "factors": 42759117,
    },
}


def archives(workload: Workload, scale: int) -> dict[str, str]:
    """Resolve the generated initial load and associated update controls."""
    if scale not in SIZES:
        raise ValueError("Unregistered scale factor")
    if workload is Workload.INTERACTIVE:
        prefix = "snb-interactive-v1"
        return {
            "parameters": f"{prefix}-parameters/substitution_parameters-sf{scale}.tar.zst",
            "updates": f"{prefix}-updates/social_network-sf{scale}-numpart-1.tar.zst",
            "initial": f"{prefix}/social_network-sf{scale}-CsvMergeForeign-StringDateFormatter.tar.zst",
        }
    if workload is Workload.BI:
        return {
            "factors": f"bi-pre-audit/factors/factors-sf{scale}.tar.zst",
            "batch": f"bi-pre-audit/bi-sf{scale}-composite-projected-fk.tar.zst",
        }
    raise ValueError("Unknown workload")


def checked_name(name: str, seen: set[PurePosixPath]) -> PurePosixPath:
    """Reject ambiguous member identities before recording an inventory."""
    path = PurePosixPath(name)
    if (
        not path.parts
        or path.is_absolute()
        or ".." in path.parts
        or path in seen
        or len(name) > 1024
    ):
        raise ValueError("Invalid archive member")
    seen.add(path)
    return path
