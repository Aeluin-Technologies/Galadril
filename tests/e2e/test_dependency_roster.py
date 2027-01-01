"""Fixture classification and rejection of ambiguous authorization witnesses."""

import sys

import pytest
from clients import ONTOLOGY_ID, TENANT_ID
from dependency_roster import StudyInputs

_PREFIX = f"{TENANT_ID}/raw/default/"
_COMMAND = f"raw:{_PREFIX}0/e2e-record-00.txt"


def _rows() -> list[tuple[object, ...]]:
    return [
        (
            f"s3://lake/{_PREFIX}{i}/e2e-record-{i:02d}.txt",
            "alpha" if i < 30 else "decoy",
            "selected" if i < 30 else "outside",
            f"event-{i}",
            f"{ONTOLOGY_ID}::ObservationState",
            f"instance-{i}",
        )
        for i in range(36)
    ]


def _resource(i: int) -> str:
    fields = TENANT_ID, ONTOLOGY_ID, "ObservationState", f"instance-{i}"
    return "-".join(field.encode().hex() for field in fields)


def test_select_by_source_not_order() -> None:
    """Resolve the same two non-primary state instances under row reordering."""
    selected = StudyInputs.bind(list(reversed(_rows())), _COMMAND, "selected")
    assert selected.contributor == _resource(15)
    assert selected.control == _resource(33)
    assert selected.untouched == _resource(16)
    assert selected.resources == frozenset(_resource(i) for i in range(36))


@pytest.mark.parametrize(
    ("position", "column", "bad"),
    [
        (15, 0, "s3://lake/other/raw/default/15/e2e-record-15.txt"),
        (33, 0, f"s3://lake/{_PREFIX}33/e2e-record-15.txt"),
        (0, 0, f"s3://lake/{_PREFIX}777/e2e-record-00.txt"),
        (15, 1, "decoy"),
        (33, 2, "selected"),
        (35, 2, "another"),
        (12, 3, "event-27"),
        (20, 4, "foreign::ObservationState"),
        (15, 5, "instance-33"),
        (33, 5, None),
        (15, 0, f"s3://lake/{_PREFIX}15/e2e-record-15.txt/extra"),
    ],
)
def test_inconclusive_input(position: int, column: int, bad: object) -> None:
    """Refuse an invalid roster before changing a grant."""
    rows = _rows()
    values = list(rows[position])
    values[column] = bad
    rows[position] = tuple(values)
    with pytest.raises(ValueError):
        StudyInputs.bind(rows, _COMMAND, "selected")


def test_exact_support() -> None:
    """Reject missing, repeated and out-of-scope witnesses."""
    rows = _rows()
    for altered in (rows[:-1], [*rows, rows[1]], [*rows[:-1], rows[15]]):
        with pytest.raises(ValueError):
            StudyInputs.bind(altered, _COMMAND, "selected")
    with pytest.raises(ValueError):
        StudyInputs.bind(rows, _COMMAND, "outside")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
