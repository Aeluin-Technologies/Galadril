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


def scratch(capacities: dict[str, int], required: int) -> str:
    """Select a temporary worker volume with room for one complete artifact."""
    if not capacities or required <= 0:
        raise ValueError("Invalid staging requirement")
    selected = max(capacities, key=capacities.__getitem__)
    if capacities[selected] < required:
        raise ValueError("SNB archive does not fit available worker storage")
    return selected


SHA256 = {
    "bi-pre-audit/bi-sf1-composite-projected-fk.tar.zst": "79c135ed3eb76369befd9952ffc8f53c3135aedd8438d86c61877410f51b300e",
    "bi-pre-audit/bi-sf10-composite-projected-fk.tar.zst": "64c59d11e751001a0c750dad9e0b023155615403a295598f0fec46cd2a2fc776",
    "bi-pre-audit/factors/factors-sf1.tar.zst": "e46d0d0c4efdc2e10d23db1727f424970b9dc14b91741390022bf893671d8174",
    "bi-pre-audit/factors/factors-sf10.tar.zst": "b293cf8bfa2f1970ce145aa7f85759d50b3fd00ea01652d21b63629da4998478",
    "snb-interactive-v1-parameters/substitution_parameters-sf1.tar.zst": "35ed6bd8d86e9911b826421a0d514a764b2141c09e6a0df087239ae0b1d595cb",
    "snb-interactive-v1-parameters/substitution_parameters-sf10.tar.zst": "a021adc5ce9054083f1e3558ba47c5d13ed72804e838d92d49edb5b45e4b6796",
    "snb-interactive-v1-updates/social_network-sf1-numpart-1.tar.zst": "cb8d0e7b21d659a6909e76467cab4d79aa4a6e5c7cec6eb7d410a759001a2a07",
    "snb-interactive-v1-updates/social_network-sf10-numpart-1.tar.zst": "28d59d630460a21648bc79da82942617837b1285a965cddb083b87117d28a060",
    "snb-interactive-v1/social_network-sf1-CsvMergeForeign-StringDateFormatter.tar.zst": "bfa76cb798e507e931e1bc46830ade8f22d0096bcd7ec820856252c5ec17f6c2",
    "snb-interactive-v1/social_network-sf10-CsvMergeForeign-StringDateFormatter.tar.zst": "3f31c253332050e0663492b83718ea74c020678dd8cfbadfedd6dc6a82a13df9",
}
