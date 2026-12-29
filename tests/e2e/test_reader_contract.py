"""A refusal is meaningful only after the effective permission is gone."""

import sys

import pytest
from reader_contract import require_refusal


def _error(
    code: str = "FORBIDDEN", field: str = "analyticalSnapshot"
) -> dict[str, object]:
    return {"path": [field], "extensions": {"code": code}}


@pytest.mark.parametrize(
    ("status", "body", "readable"),
    [
        (200, {"errors": [_error()]}, True),
        (200, {"errors": [_error(), _error()]}, False),
        (
            200,
            {"errors": [_error()], "data": {"analyticalSnapshot": "{}"}},
            False,
        ),
        (200, {"data": {"analyticalSnapshot": None}}, False),
        (200, {"errors": [_error("REQUEST_FAILED")]}, False),
        (200, {"errors": [_error(field="other")]}, False),
        (403, {"errors": [_error()]}, False),
    ],
)
def test_inconclusive_refusal(
    status: int, body: dict[str, object], readable: bool
) -> None:
    """Reject inherited access, duplicate errors, partial data and unrelated failures."""
    with pytest.raises(AssertionError):
        require_refusal(status, body, readable=readable)


def test_single_denial() -> None:
    """Accept an exact field refusal with no page."""
    require_refusal(200, {"data": None, "errors": [_error()]}, readable=False)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
