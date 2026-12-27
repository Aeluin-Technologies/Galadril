"""Fixed SELECT roster and explicit Madrid parameter policy."""

import re
from datetime import date
from hashlib import sha256


def bind(query: str, agency: str, route: str, day: str) -> str:
    """Bind the raw source templates only with validated non-executable terms."""
    if not all(
        re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", key)
        for key in (agency, route)
    ):
        raise ValueError("Unsafe GTFS identifier")
    date_term = f'"{date.fromisoformat(day).isoformat()}"'
    typed = date_term + "^^xsd:date"
    parameters = {
        "%DATE%^^xsd:date": typed,
        "%AGENCYID%": agency,
        "%ROUTEID%": route,
        "%LATMEAN%": "40.4",
        "%AVERAGELAT%": "40.4",
        "%STRING%": '"a"',
        "%DATE1%": '"1900-01-01"^^xsd:date',
        "%DATE2%": '"2100-01-01"^^xsd:date',
        "%DATE%": typed,
    }
    for key, value in parameters.items():
        query = query.replace(key, value)
    if re.search(
        r"%\w+%|\sSERVICE\s*(?:SILENT\s*)?[<?$]", query, re.IGNORECASE
    ):
        raise ValueError("Unexpected parameter or federated operation")
    return query


def result_hash(rows: list[bytes]) -> str:
    """Commit to the entire binding bag, preserving duplicates and unbound terms."""
    digest = sha256()
    for row in sorted(rows):
        digest.update(len(row).to_bytes(8, "big"))
        digest.update(row)
    return digest.hexdigest()
