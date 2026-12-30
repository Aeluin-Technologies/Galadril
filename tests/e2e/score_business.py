"""Offline, aggregate-only judge. Do not include this module in the live test."""

import hashlib
import json
import re
import sys
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TypeIs

from business_metrics import Scores, score
from business_references import resolve

MANIFEST_SHA256 = (
    "2d7f24db2f56507e11ff2c1ab7076a02e6fbc444ea2049774e8a9ba77f71fd96"
)
MISSION_SHA256 = (
    "5b5c0e52df776846a6dd42a26fdfbd7c96e8a03dc1859c268a810f6559518c05"
)
_ORACLE_SHA256 = (
    "c18e5992be2b08206c3d46427c757712ac99336b6e0be8fa76fc5330402fb81d"
)

_FILES = {
    "mail.json",
    "answer.json",
    "generation.json",
    "search.json",
    "submission.json",
    "instances.json",
    "pleading.json",
}


def _mapping(value: object) -> TypeIs[dict[str, object]]:
    return isinstance(value, dict)


def _array(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _load(
    raw: bytes | str, decode: Callable[[bytes | str], object] = json.loads
) -> object:
    return decode(raw)


def _record(value: object) -> dict[str, object]:
    if not _mapping(value):
        raise ValueError("Invalid record")
    return value


def _rows(value: object) -> list[dict[str, object]]:
    if not _array(value):
        raise ValueError("Invalid list")
    return [_record(v) for v in value]


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("Missing value")
    return value


def _keys(value: object) -> tuple[str, ...]:
    if not _array(value):
        raise ValueError("Expected a ranked list")
    result = tuple(map(_text, value))
    if len(set(result)) != len(result) or not all(
        re.fullmatch("[0-9a-f]{64}", v) for v in result
    ):
        raise ValueError("Invalid evidence key")
    return result


@dataclass(frozen=True)
class Judgments:
    """Thresholds are chosen by the evaluator before opening the correction archive."""

    relevant: set[str]
    critical: set[str]
    dates: dict[str, str]

    @classmethod
    def load(cls, archive: Path, positive: int, critical: int) -> "Judgments":
        if not 0 < positive <= critical:
            raise ValueError("Invalid cutoff")
        with zipfile.ZipFile(archive) as source:
            (entry,) = (
                item
                for item in source.infolist()
                if item.filename == "qrels.json"
            )
            if entry.file_size > 16_000_000:
                raise ValueError("Oversized reference")
            labels = _rows(_record(_load(source.read(entry)))["qrels"])
        grades: dict[str, int] = {}
        dates: dict[str, str] = {}
        for item in labels:
            key = hashlib.sha256(_text(item["message_id"]).encode()).hexdigest()
            grade = item["grade"]
            if type(grade) is not int or key in grades:
                raise ValueError("Bad judgment")
            grades[key] = grade
            if item.get("date"):
                dates[key] = _text(item["date"])[:10]
        return cls(
            {k for k, g in grades.items() if g >= positive},
            {k for k, g in grades.items() if g >= critical},
            dates,
        )


@dataclass(frozen=True)
class Report:
    scores: Scores
    dated_sources: int
    cited_sources: int
    cited_documents: int
    selected: int
    admitted: int
    retrieval: list[dict[str, object]]
    usage: dict[str, object]
    resources_after_generation: object
    tool_attempts: object
    remote_model_fees: object
    infrastructure_cost: object
    generation_ms: object
    ingestion_ms: object
    extraction: object


def _read(path: Path) -> bytes:
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 8_000_000
    ):
        raise ValueError("Invalid artifact")
    return path.read_bytes()


def sealed(folder: Path) -> dict[str, object]:
    """Require the original live response and the completed revocation checkpoint."""
    if folder.is_symlink() or (folder / "failure.json").exists():
        raise ValueError("Unexpected trial link")
    seal = _record(_load(_read(folder / "journey.json")))
    hashes = _record(seal["artifacts"])
    pdf = _read(folder / "requete.pdf")
    if not pdf.startswith(b"%PDF-") or hashlib.sha256(
        pdf
    ).hexdigest() != seal.get("pdf_sha256"):
        raise ValueError("Missing or altered pleading")
    duration = seal.get("total_ms")
    if (
        set(hashes) != _FILES
        or type(duration) is not int
        or duration <= 0
        or seal["reopened"] is not True
        or seal["model_access_revoked"] is not True
    ):
        raise ValueError("Incomplete trial")
    data: dict[str, object] = {}
    for name in _FILES:
        raw = _read(folder / name)
        if hashlib.sha256(raw).hexdigest() != hashes[name]:
            raise ValueError("Changed trial")
        data[name] = _load(raw)
    receipt = _record(data["generation.json"])
    tokens = _record(receipt["usage"])["output_tokens"]
    if (
        type(tokens) not in (int, float)
        or not isinstance(tokens, (int, float))
        or not 0 < tokens < 1e12
    ):
        raise ValueError("No generation")
    text = _text(data["answer.json"])
    if (
        receipt["provider"] != "openai"
        or not _text(receipt["model"]).startswith("gpt-")
        or hashlib.sha256(text.encode()).hexdigest() != receipt["answer_sha256"]
    ):
        raise ValueError("Unexpected generation")
    body = text.strip()
    if body.startswith("```json\n") and body.endswith("\n```"):
        body = body[8:-4]
    search = _record(data["search.json"])
    frozen = _keys(search["admitted"])[:50]
    chronology = _rows(data["mail.json"])
    expected = {f"M{rank:02}": key for rank, key in enumerate(frozen, 1)}
    if (
        len(chronology) != len(expected)
        or {
            _text(row["mail"]): _text(row["source_sha256"])
            for row in chronology
        }
        != expected
    ):
        raise ValueError("Mail chronology differs from the frozen ranking")
    if (
        resolve(
            _load(body),
            _keys(search["admitted"])[:50],
            _keys(search["selected_documents"]),
            additional=_keys(search["admitted"])[50:],
            labels={
                key: _text(value)
                for key, value in _record(search["official_labels"]).items()
            }
            if "official_labels" in search
            else None,
            owner={
                key: _text(value)
                for key, value in _record(search["owner"]).items()
            }
            if "owner" in search
            else None,
            titles={
                key: _text(value)
                for key, value in _record(search["titles"]).items()
            }
            if "titles" in search
            else None,
        )
        != data["submission.json"]
    ):
        raise ValueError("Altered submission")
    return data


def _rows_of_ids(value: object) -> tuple[str, ...]:
    if not _array(value):
        raise ValueError("Missing GOL target")
    return tuple(map(_text, value))


def _verify_timeline(
    data: dict[str, object],
    search: dict[str, object],
    events: list[dict[str, object]],
) -> None:
    """Match each claimed fact and occurrence to the exact admitted Library files."""
    mail = _record(search["messages"])
    files = {_text(digest): identifier for identifier, digest in mail.items()}
    originals = _record(search["originals"])
    if (
        len(files) != len(mail)
        or set(files) != set(_keys(search["admitted"]))
        or set(files).intersection(originals)
    ):
        raise ValueError("Ambiguous mail provenance")
    for digest in _keys(search["selected_documents"]):
        files[digest] = _text(originals.get(digest))
    if len(set(files.values())) != len(files):
        raise ValueError("Overlapping Library files")
    rows = _rows(data["instances.json"])
    entries = [
        _record(row["body"]) for row in rows if row["symbol"] == "TimelineEntry"
    ]
    assessments = {
        identifier
        for row in rows
        if row["symbol"] == "CaseFacts"
        for roles in [_record(_record(row["body"])["roles"])]
        if roles.get("position")
        for identifier in _rows_of_ids(roles["target"])
    }
    facts = [
        _record(row["body"])
        for row in rows
        if row["symbol"] == "FactAssessment"
        and row.get("id") not in assessments
    ]
    if not events:
        raise ValueError("Missing timeline")
    for event, entry, fact in zip(events, entries, facts, strict=True):
        keys = _keys(event["sources"])
        documents = [files.get(key) for key in keys]
        occurrence = _record(entry["fields"])
        assessment = _record(fact["fields"])
        statement = _text(event["statement"])
        if (
            not keys
            or None in documents
            or entry.get("documents") != documents
            or fact.get("documents") != documents
            or occurrence.get("description") != statement
            or occurrence.get("occurred_on") != event["date"]
            or assessment.get("statement") != statement
            or assessment.get("rationale") != " ".join(keys)
        ):
            raise ValueError("Unbound timeline evidence")


def evaluate_trial(folder: Path, reference: Judgments) -> Report:
    """Measure dated evidence matches separately from the meaning of an event."""
    data = sealed(folder)
    search = _record(data["search.json"])
    admitted = set(_keys(search["admitted"]))
    if len(admitted) > 120 or len(admitted) != search["consulted"]:
        raise ValueError("Unmetered retrieval")
    submission = _record(data["submission.json"])
    ranking = _keys(submission["ranking"])
    if not ranking or len(ranking) > 50 or not admitted.issuperset(ranking):
        raise ValueError("Unseen evidence")
    documents = set(_keys(search["selected_documents"]))
    if not documents.issubset(
        _record(search["originals"])
    ) or documents.intersection(admitted):
        raise ValueError("Invalid document provenance")
    authorized = admitted | documents
    matches = total = document_count = 0
    events = _rows(submission["events"])
    _verify_timeline(data, search, events)
    for event in events:
        keys = _keys(event["sources"])
        if not keys or not authorized.issuperset(keys):
            raise ValueError("Invalid event source")
        total += len(keys)
        document_count += len(documents.intersection(keys))
        matches += sum(
            key not in documents and reference.dates.get(key) == event["date"]
            for key in keys
        )
    modes: list[dict[str, object]] = []
    for row in _rows(search["modes"]):
        candidates = _keys(row["ranking"])
        if not admitted.issuperset(candidates):
            raise ValueError("Invalid result scope")
        modes.append(
            {
                "scores": asdict(
                    score(candidates, reference.relevant, reference.critical)
                ),
                "requested_mode": row["requested_mode"],
                "requested_eskg": row["requested_eskg"],
                "engine": row["engine"],
                "backend": row.get("backend"),
                "profile": row.get("profile"),
                "gol_scope": row["gol_scope"],
                "warnings": row.get("warnings"),
                "elapsed_ms": row["elapsed_ms"],
                "graph_hits": row["graph_hits"],
                "linked_hits": row["linked_hits"],
            }
        )
    generation = _record(data["generation.json"])
    return Report(
        score(ranking, reference.relevant, reference.critical),
        matches,
        total,
        document_count,
        len(ranking),
        len(admitted),
        modes,
        _record(generation["usage"]),
        generation.get("resources_after_generation"),
        generation.get("tool_attempts"),
        generation.get("remote_model_fees"),
        generation.get("infrastructure_cost"),
        generation.get("elapsed_ms"),
        search.get("ingestion_ms"),
        search.get("extraction"),
    )


def evaluate_selection(
    receipt: object, judgments: Judgments
) -> dict[str, object]:
    """Score only the frozen mail selection without issuing a trial verdict."""
    data = _record(receipt)
    ranking = _keys(data["ranking"])
    if (
        set(data) != {"ranking", "consulted"}
        or type(data["consulted"]) is not int
        or not ranking
        or len(ranking) != data["consulted"]
    ):
        raise ValueError("Invalid retrieval receipt")
    scores = score(ranking, judgments.relevant, judgments.critical)
    selected = set(ranking)
    return {
        "scope": "mail_selection_only",
        "selected": len(selected),
        "relevant": len(judgments.relevant),
        "hits": len(selected & judgments.relevant),
        "critical": len(judgments.critical),
        "critical_hits": len(selected & judgments.critical),
        "scores": asdict(scores),
    }


def verified_oracle(archive: Path, positive: int, critical: int) -> Judgments:
    """Bind the network-isolated judge to the reviewed v2 archive and cutoffs."""
    if (positive, critical) != (1, 2) or hashlib.sha256(
        _read(archive)
    ).hexdigest() != _ORACLE_SHA256:
        raise ValueError("Unexpected Valdorne reference or thresholds")
    return Judgments.load(archive, positive, critical)


def validate_cohort(receipts: list[dict[str, object]]) -> None:
    """Reject repeated trials and changes in any controlled comparison variable."""
    if len(receipts) != 3 or len({_text(r["chat"]) for r in receipts}) != 3:
        raise ValueError("Three independent generations required")
    first = receipts[0]
    if (
        first["manifest_sha256"] != MANIFEST_SHA256
        or first["mission_sha256"] != MISSION_SHA256
        or first["architecture"] not in ("single", "adaptive")
        or not _record(first["research_limits"])
    ):
        raise ValueError("Unexpected protocol")
    researchers = {
        _text(row.get("researcher", row["model"])) for row in receipts
    }
    if len(researchers) != 1:
        raise ValueError("Mixed research models")
    for field in ("skills_sha256", "format_sha256", "protocol_sha256"):
        if not re.fullmatch("[0-9a-f]{64}", _text(first[field])):
            raise ValueError("Missing or invalid fingerprint")
    for field in (
        "model",
        "effort_policy",
        "mission_sha256",
        "manifest_sha256",
        "skills_sha256",
        "format_sha256",
        "protocol_sha256",
        "architecture",
        "research_limits",
    ):
        if any(row[field] != first[field] for row in receipts[1:]):
            raise ValueError("Mixed qualification conditions")


def selection_diagnostic() -> None:
    """Expose aggregate mail metrics only on the isolated evaluator."""
    judgments = verified_oracle(
        Path("/reference.zip"), int(sys.argv[1]), int(sys.argv[2])
    )
    receipt = _load(_read(Path("/selection.json")))
    payload = _record(receipt)
    if payload.pop("manifest_sha256", None) != MANIFEST_SHA256:
        raise ValueError("Wrong selection corpus")
    print(json.dumps(evaluate_selection(payload, judgments)))


def main() -> int:
    """Read only fixed, read-only mounts from the separate grading container."""
    trials = [Path("/runs") / f"trial-{i}" for i in range(1, 4)]
    receipts = [_record(sealed(folder)["generation.json"]) for folder in trials]
    validate_cohort(receipts)
    reference = verified_oracle(
        Path("/reference.zip"), int(sys.argv[1]), int(sys.argv[2])
    )
    reports = [evaluate_trial(folder, reference) for folder in trials]
    expected = {
        (mode, eskg, gol)
        for mode in ("lexical",)
        for eskg in (False,)
        for gol in (True, False)
    }
    for report in reports:
        if (
            len(report.retrieval) != len(expected)
            or any(
                row["profile"] is not None or row["engine"] != "first-stage"
                for row in report.retrieval
            )
            or {
                (
                    _text(row["requested_mode"]),
                    row["requested_eskg"],
                    row["gol_scope"],
                )
                for row in report.retrieval
            }
            != expected
        ):
            raise ValueError("Incomplete retrieval comparison")
    print(
        json.dumps(
            {
                "positive_grade": int(sys.argv[1]),
                "critical_grade": int(sys.argv[2]),
                "trials": [asdict(report) for report in reports],
                "legal_review": "required",
            },
            ensure_ascii=False,
        )
    )
    return 0 if all(report.scores.passed for report in reports) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        raise SystemExit("Invalid sealed trials or reference") from None
