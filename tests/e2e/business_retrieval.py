"""Blind lexical reference over authorized mail, optional OCR and message relations."""

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from business_documents import DocumentIndex
from evidence_budget import EvidenceBudget
from galadril_plugins.utils.models import MailMessage
from galadril_plugins.utils.pipelines.observations import message_instant
from galadril_plugins.utils.related_mail import (
    SearchableMail,
    rank_related_mail,
)
from galadril_plugins.utils.search import normalize
from pydantic import BaseModel, ConfigDict, Field
from retrieval_benchmark import bm25_rank

_QUOTE = re.compile(
    r"^(?:on .{1,512} wrote:|le .{1,512} a écrit\s*:|-{2,}\s*(?:original message|message d'origine|forwarded message)\s*-{2,})$",
    re.I,
)


def attachment_parents(
    admitted: tuple[str, ...], permitted: Mapping[str, set[str]], document: str
) -> tuple[str, ...]:
    """Recover session-local mail aliases for a selected attachment without minting receipts."""
    if len(set(admitted)) != len(admitted):
        raise ValueError("Ambiguous mail aliases")
    parents = permitted.get(document)
    if not parents:
        return ()
    return tuple(
        f"M{i:02}" for i, key in enumerate(admitted, 1) if key in parents
    )


def evidence_delivery(
    markers: Mapping[str, str], initial: set[str], final: set[str]
) -> set[str]:
    """Resolve both bounded log snapshots against the current trial's random markers."""
    return {markers[key] for key in initial | final if key in markers}


class _Receipt(BaseModel):
    """Selected GraphQL fields for a Library checkpoint or publication."""

    model_config = ConfigDict(
        strict=True, extra="forbid", hide_input_in_errors=True
    )
    status: str
    profile: str | None = Field(alias="profileId")
    warnings: list[str]


def complete_index(metadata: Mapping[str, object], *, private: bool) -> bool:
    """Only final receipts may attest to a profile and privacy preprocessing."""
    receipt = _Receipt.model_validate(metadata)
    if receipt.status == "failed":
        raise ValueError("Library indexing failed")
    if receipt.status != "ready" or "enrichment_pending" in receipt.warnings:
        return False
    if private and "pseudonymized_text" not in receipt.warnings:
        raise ValueError("Missing pseudonymization receipt")
    if receipt.profile is not None:
        raise ValueError("Unexpected embedding space")
    return True


def lexical_query(query: str) -> str:
    """Exclude function words from the authorization-scoped BM25 candidates."""
    stop = {
        "ainsi",
        "alors",
        "au",
        "aux",
        "avec",
        "avoir",
        "ce",
        "ces",
        "cette",
        "comme",
        "dans",
        "de",
        "des",
        "du",
        "elle",
        "en",
        "est",
        "et",
        "etre",
        "il",
        "la",
        "le",
        "les",
        "leur",
        "mais",
        "ne",
        "nous",
        "ou",
        "par",
        "pas",
        "pour",
        "que",
        "qui",
        "sa",
        "sans",
        "se",
        "ses",
        "son",
        "sur",
        "tous",
        "tout",
        "toute",
        "toutes",
        "un",
        "une",
        "vous",
    }
    return " ".join(
        match.group()
        for match in re.finditer(r"\w{2,}", normalize(query))
        if match.group() not in stop
    )


def select_passages(
    units: dict[str, list[str]],
    query: str,
    *,
    supplemental: tuple[str, ...] = (),
    select_followup: Callable[
        [Sequence[Iterable[tuple[str, str]]]], dict[str, list[str]]
    ]
    | None = None,
) -> dict[str, list[str]]:
    """Freeze initial ranking. Only a reauthorized follow-up skips existing passages."""
    if select_followup is not None and (query or not supplemental):
        raise ValueError("Expected supplemental questions only")
    candidates: dict[str, tuple[str, str]] = {}
    for digest, parts in units.items():
        for text in parts:
            for offset in range(0, len(text), 1200):
                span = text[offset : offset + 1200]
                if span.strip():
                    candidates[str(len(candidates))] = (digest, span)
    texts = {key: normalize(text) for key, (_, text) in candidates.items()}
    ranked = bm25_rank(texts, lexical_query(query))
    if len(supplemental) > 12:
        raise ValueError("Too many research questions")
    selected: dict[str, list[str]] = {}
    for key in ranked:
        digest, text = candidates[key]
        if digest not in selected and len(selected) >= 12:
            continue
        spans = selected.setdefault(digest, [])
        if len(spans) < 2 and text not in spans:
            spans.append(text)
    queues = [
        bm25_rank(texts, lexical_query(question)) for question in supplemental
    ]
    if select_followup is not None:
        return select_followup(
            [map(candidates.__getitem__, queue) for queue in queues]
        )
    for depth in range(max(map(len, queues), default=0)):
        for queue in queues:
            if depth >= len(queue):
                continue
            digest, text = candidates[queue[depth]]
            if digest not in selected and len(selected) >= 24:
                continue
            spans = selected.setdefault(digest, [])
            if len(spans) < 2 and text not in spans:
                spans.append(text)
    return selected


def followup_mail(
    messages: dict[str, str], questions: tuple[str, ...]
) -> dict[str, list[str]]:
    """Rank overlapping body windows, including beyond a previously disclosed prefix."""
    return select_passages(
        {
            key: [text[n : n + 800] for n in range(0, len(text), 704)]
            for key, text in messages.items()
        },
        "",
        supplemental=questions,
    )


def original_text(body: str) -> str:
    """Exclude reply blocks from evidence extraction without changing the original."""
    lines: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if _QUOTE.fullmatch(stripped) or _QUOTE.fullmatch(stripped.strip("- ")):
            break
        if not stripped.startswith(">"):
            lines.append(line)
    return "\n".join(lines).strip()


@dataclass(frozen=True)
class Evidence:
    """Resolve evidence IDs only within this account and trial."""

    key: str
    message: MailMessage = field(repr=False)
    digests: tuple[str, ...] = field(repr=False)


@dataclass(frozen=True, slots=True, repr=False)
class TrialScope:
    """Bind follow-ups to one index lifetime, project pair and source snapshot."""

    trial: object
    tenant: str
    project: str
    writing_project: str
    corpus: bytes


@dataclass
class MailIndex:
    """One authorized corpus. No global document cache or unscoped thread traversal."""

    messages: dict[str, Evidence] = field(repr=False)
    documents: DocumentIndex = field(repr=False)
    _trial: object = field(default_factory=object, init=False, repr=False)

    def trial_scope(
        self,
        tenant: str,
        project: str,
        writing_project: str,
        documents: dict[str, bytes],
    ) -> TrialScope:
        """Recheck exact envelopes including encoded attachments and extracted text."""
        self.documents.verify_inputs(documents)
        digest = hashlib.sha256(self.documents.profile.encode())
        digest.update(
            json.dumps(self.documents.library, sort_keys=True).encode()
        )
        for key, evidence in self.messages.items():
            digest.update(b"mail")
            digest.update(json.dumps((key, evidence.digests)).encode())
            digest.update(evidence.message.model_dump_json().encode())
        for key, units in self.documents.units.items():
            digest.update(b"units")
            digest.update(json.dumps((key, self.documents.media[key])).encode())
            for unit in units:
                digest.update(unit.model_dump_json().encode())
        return TrialScope(
            self._trial, tenant, project, writing_project, digest.digest()
        )

    @classmethod
    def create(
        cls, rows: list[tuple[str, MailMessage]], documents: DocumentIndex
    ) -> "MailIndex":
        """Collapse equivalent occurrences and reject ambiguous Message-ID collisions."""
        messages: dict[str, Evidence] = {}
        for source, message in rows:
            key = hashlib.sha256(message.message_id.encode()).hexdigest()
            evidence = Evidence(key, message, documents.parts[source])
            if previous := messages.get(key):
                if (
                    previous.digests != evidence.digests
                    or previous.message.body != message.body
                ):
                    raise ValueError("Conflicting occurrences require review")
            else:
                messages[key] = evidence
        return cls(messages, documents)

    def chronology(
        self, keys: tuple[str, ...], budget: EvidenceBudget
    ) -> list[dict[str, str | None]]:
        """Order admitted envelopes by source instant, leaving undated items last."""
        budget.require_admitted(keys)
        rows: list[dict[str, str | None]] = []
        for rank, key in enumerate(dict.fromkeys(keys), 1):
            evidence = self.messages[key]
            message = evidence.message
            instant = message_instant(message.date)
            rows.append(
                {
                    "mail": f"M{rank:02}",
                    "utc": instant.isoformat() if instant is not None else None,
                    "original_date": message.date,
                    "subject": message.subject,
                    "source_sha256": key,
                    "thread_sha256": hashlib.sha256(
                        (message.thread_id or message.message_id).encode()
                    ).hexdigest(),
                    "attachments_sha256": " ".join(evidence.digests),
                }
            )
        return sorted(rows, key=lambda row: row["utc"] or "~")

    def search(
        self,
        query: str,
        budget: EvidenceBudget,
        *,
        attachments: bool,
        threads: bool,
        limit: int = 50,
    ) -> tuple[str, ...]:
        """Rank within the account before disclosing a bounded selection."""
        if not 1 <= limit <= 120:
            raise ValueError("Invalid consultation request")
        return budget.admit(
            self.rank(
                query, attachments=attachments, threads=threads, limit=limit
            )[:limit]
        )

    def rank(
        self, query: str, *, attachments: bool, threads: bool, limit: int
    ) -> list[str]:
        """Compute internal candidates before metering the actual tool response."""
        return self.rank_many(
            (query,), attachments=attachments, threads=threads, limit=limit
        )[0]

    def rank_many(
        self,
        queries: tuple[str, ...],
        *,
        attachments: bool,
        threads: bool,
        limit: int,
    ) -> tuple[list[str], ...]:
        """Normalize the current corpus once per batch. Never cache decisions or rankings."""
        if len(queries) > 12:
            raise ValueError("Too many research questions")
        if not queries:
            return ()
        messages: dict[str, SearchableMail] = {}
        for key, evidence in self.messages.items():
            message = evidence.message
            fields = [
                message.subject,
                message.sender,
                *message.recipients,
                original_text(message.body),
                *(part.name for part in message.attachments),
            ]
            if attachments:
                fields.extend(
                    unit.text
                    for digest in evidence.digests
                    for unit in self.documents.units[digest]
                )
            messages[key] = SearchableMail.from_message(
                message, text=lexical_query("\n".join(fields))
            )
        library = (
            {
                digest: lexical_query(
                    "\n".join(
                        unit.text for unit in self.documents.units[digest]
                    )
                )
                for digest in set(self.documents.library.values())
            }
            if attachments
            else {}
        )
        return tuple(
            rank_related_mail(
                messages, library, lexical_query(query), threads=threads
            )[:limit]
            for query in queries
        )
