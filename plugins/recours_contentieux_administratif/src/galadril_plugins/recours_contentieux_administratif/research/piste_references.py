"""Verify source identity and literal support without inferring legal relevance."""

import hashlib
import json
import re
import unicodedata
from datetime import UTC, date, datetime
from html import unescape

from galadril_plugins.recours_contentieux_administratif.research.piste_api import (
    Provider,
)
from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator


class Citation(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    provider: Provider
    identifier: str = Field(min_length=1, max_length=96)
    number: str = Field(min_length=1, max_length=128)
    court: str = Field(min_length=1, max_length=256)
    date: date
    passage: str = Field(min_length=1, max_length=8192)


def _normalize(value: str) -> str:
    """Ignore presentation differences without paraphrasing the source text."""
    return " ".join(
        unicodedata.normalize("NFC", unescape(re.sub(r"<[^>]*>", " ", value)))
        .replace("’", "'")
        .split()
    ).casefold()


def _decision_date(value: JsonValue) -> date | None:
    """Read an ISO date or millisecond timestamp from an official record.

    A Boolean carries no date, even though Python's int type accepts it.
    """

    if isinstance(value, bool):
        return None

    try:
        if isinstance(value, (float, int)):
            return datetime.fromtimestamp(value / 1000, UTC).date()
        if isinstance(value, str):
            return date.fromisoformat(value[:10])
    except (ValueError, OverflowError, OSError):
        return None
    return None


def _source_matches(citation: Citation, record: dict[str, JsonValue]) -> bool:
    """Require a fetched official document, rather than a search-result summary."""
    return (
        record.get("operation") == "consult"
        and record.get("provider") == citation.provider
        and record.get("id") == citation.identifier
    )


def _identity_matches(citation: Citation, raw: dict[str, JsonValue]) -> bool:
    """Match each identity field independently of any quoted passage."""
    court = raw.get("juridiction", raw.get("jurisdiction"))
    if not isinstance(court, str):
        return False
    return (
        raw.get("id") == citation.identifier
        and raw.get("num", raw.get("number")) == citation.number
        and _normalize(court) == _normalize(citation.court)
        and _decision_date(raw.get("dateTexte", raw.get("decision_date")))
        == citation.date
    )


def _supports_passage(citation: Citation, raw: dict[str, JsonValue]) -> bool:
    """Reject empty normalized quotes, which otherwise match every source."""
    text = raw.get("texte", raw.get("text"))
    passage = _normalize(citation.passage)
    return (
        bool(passage) and isinstance(text, str) and passage in _normalize(text)
    )


def verify_reference(
    citation: Citation, record: dict[str, JsonValue]
) -> dict[str, JsonValue]:
    """Verify literal support without certifying relevance or legal applicability.

    Args:
        citation: Claimed official identity and exact quotation.
        record: Envelope returned by the fixed-origin official API adapter.

    Returns:
        Separate identity and quotation checks, with legal review still required.
    """
    data = record.get("data")
    raw = (
        data.get("text")
        if isinstance(data, dict) and citation.provider == "legifrance"
        else data
    )
    identity = False
    passage = False
    if isinstance(raw, dict) and _source_matches(citation, record):
        identity = _identity_matches(citation, raw)
        passage = identity and _supports_passage(citation, raw)
    return {
        "identity_verified": identity,
        "passage_verified": passage,
        "source_sha256": record.get("sha256"),
        "applicability_verified": False,
        "review_required": "Temporal/material scope, authoritative grounds versus summaries, and application to verified facts require separate legal review.",
    }


class OfficialVersion(BaseModel):
    """Public version identity. A receipt proves consultation, never material relevance."""

    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True
    )
    identifier: str = Field(pattern=r"^(?:LEGIARTI|CETATEXT|JURITEXT)\d{12}$")
    label: str = Field(min_length=2, max_length=200)
    start: date
    end: date | None

    @field_validator("end", mode="before")
    @classmethod
    def open_ended(cls, value: object) -> object:
        """Map the structured transport's empty string to an open interval."""
        return None if value == "" else value

    def applies(self, day: date) -> bool:
        """Use a half-open validity interval for legislation and exclude future decisions."""
        return self.start <= day and (self.end is None or day < self.end)

    def fingerprint(self) -> str:
        """Bind the printable identity to the version actually consulted."""
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


def lead_ids(result: dict[str, JsonValue]) -> tuple[str, ...]:
    """Collect canonical public IDs from structured hits, never from free text."""
    found: dict[str, None] = {}

    def visit(value: JsonValue, depth: int) -> None:
        if depth > 7 or len(found) >= 5:
            return
        if isinstance(value, list):
            for item in value[:10]:
                visit(item, depth + 1)
        elif isinstance(value, dict):
            for key in (
                "legifrance_id",
                "id",
                "official_url",
                "source",
                "text_id",
            ):
                raw = value.get(key)
                if isinstance(raw, str) and (
                    match := re.fullmatch(
                        r"(?:https://(?:www[.])?legifrance[.]gouv[.]fr/[^?#]*)?((?:LEGIARTI|CETATEXT|JURITEXT)[0-9]{12})/?(?:[?#].*)?",
                        raw,
                    )
                ):
                    found[match.group(1)] = None
            for key in (
                "data",
                "results",
                "sections",
                "extracts",
                "titles",
                "hits",
                "items",
                "librejustice",
                "article",
                "norm",
                "decision",
            ):
                if key in value:
                    visit(value[key], depth + 1)

    visit(result, 0)
    return tuple(found)


def official_version(record: dict[str, JsonValue]) -> OfficialVersion | None:
    """Derive a citation only from a full, digest-matched official consultation."""
    data = record.get("data")
    key = record.get("id")
    if (
        record.get("provider") != "legifrance"
        or record.get("operation") != "consult"
        or not isinstance(data, dict)
        or not isinstance(key, str)
        or hashlib.sha256(
            json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        != record.get("sha256")
    ):
        return None
    statute = key.startswith("LEGIARTI")
    raw = data.get("article" if statute else "text")
    if not isinstance(raw, dict) or raw.get("id") != key:
        return None
    number, body = raw.get("num"), raw.get("texte")
    if (
        not isinstance(number, str)
        or not number.strip()
        or not isinstance(body, str)
        or not _normalize(body)
    ):
        return None
    start = _decision_date(raw.get("dateDebut" if statute else "dateTexte"))
    if start is None:
        return None
    end = _decision_date(raw.get("dateFin")) if statute else None
    if statute:
        if raw.get("dateFin") is not None and (end is None or end <= start):
            return None
        if end is None and raw.get("etat") != "VIGUEUR":
            return None
        code = raw.get("titreTexte")
        label = f"Article {number}" + (
            f" du {code}" if isinstance(code, str) and code else ""
        )
    else:
        court = raw.get("juridiction")
        if not isinstance(court, str) or not court.strip():
            return None
        label = f"{court}, {start:%d/%m/%Y}, n° {number}"
    try:
        return OfficialVersion(
            identifier=key, label=" ".join(label.split()), start=start, end=end
        )
    except ValueError:
        return None
