"""Contract checks for the disposable signed study reader."""

from assertions import require_mapping, require_sequence


def require_refusal(
    status: int, body: dict[str, object], *, readable: bool
) -> None:
    """Require loss of effective read and one exact field refusal with no page."""
    if readable or status != 200:
        raise AssertionError("Inconclusive withdrawal or transport failure")
    errors = require_sequence(body.get("errors"), "field errors")
    if len(errors) != 1:
        raise AssertionError("Expected one field refusal")
    failure = require_mapping(errors[0], "field refusal")
    extension = require_mapping(failure.get("extensions"), "extensions")
    if extension.get("code") != "FORBIDDEN" or failure.get("path") != [
        "analyticalSnapshot"
    ]:
        raise AssertionError("Unexpected analytical refusal")
    if body.get("data") not in (None, {"analyticalSnapshot": None}):
        raise AssertionError("Unexpected data after withdrawal")
