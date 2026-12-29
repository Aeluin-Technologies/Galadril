"""Diagnostic use of the original six-check agreement screen before grading."""

from dataclasses import dataclass

_LAWS = {
    "development": "2e4d7e8581f77fa9b47cdfdbed256a8da8f7d4bef9943691cb7bae971da09a81",
    "validation": "d37d4b750d956596bd7ce793859a1b2a67c9c0475e95cb6f25d2a8d369aed724",
    "replication": "51ea7672dac36e48f53de5eaae548efcb4b6620d8d497c2629914e496330d55a",
}


def verify_laws(series: str, digest: str) -> None:
    """Require the complete ordered law archive committed in ADMISSION.md.

    Raises:
        ValueError: The cohort was not disclosed or the law bytes changed.
    """
    if series not in _LAWS or _LAWS[series] != digest:
        raise ValueError("Unregistered or altered measurement series")


@dataclass(frozen=True, slots=True)
class Screen:
    """Count from one selected roster under the independent redraw null.

    Passing does not establish an identity, a calibration or a mechanism.
    """

    agreements: int

    def __post_init__(self) -> None:
        if type(self.agreements) is not int or not 0 <= self.agreements <= 216:
            raise ValueError("Invalid agreement count")

    @property
    def passes(self) -> bool:
        """Keep the original threshold from audits/freeze.py inclusive."""
        return self.agreements >= 25

    @classmethod
    def evaluate(cls, fields: tuple[tuple[int, ...], ...]) -> "Screen":
        """Count all three comparisons on each of the 24 selected bookings.

        Raises:
            ValueError: A row, edge or binary measurement is invalid.
        """
        if len(fields) != 24 or any(
            len(row) != 9
            or any(type(v) is not int or v not in (0, 1) for v in row)
            for row in fields
        ):
            raise ValueError("Expected 24 complete nine-bit comparisons")
        return cls(sum(map(sum, fields)))
