"""Persist reviewed factual derivatives in a fresh, isolated evaluation project.

Only the evaluator can supply the expected pin and source policy. Model access
is a separate permission. A failed stage is never reused as a drafting project.
"""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, date, datetime
from uuid import UUID

from clients import UPLOADER_ID
from galadril_plugin_sdk.instances import (
    Assertion,
    Instance,
    InstanceBody,
    InstanceProposal,
    InstanceSearch,
)
from galadril_plugins.contentieux_administratif.litigation.inquiry import (
    Inquiry,
)
from galadril_plugins.contentieux_administratif.litigation.reads import (
    ordered_map,
)
from galadril_plugins.contentieux_administratif.pipelines.evidence import (
    propose_evidence,
)
from galadril_plugins.contentieux_administratif.research.piste_references import (
    OfficialVersion,
)
from galadril_plugins.contentieux_administratif.research.temporal import (
    Basis,
    Reading,
    Reliance,
    SourceHistory,
    TemporalReceipt,
)
from gateway_scenario import require_nonempty_string_field as string
from historical_replay import (
    Admission,
    Material,
    Packet,
    Passage,
    Scope,
    read_passage,
)
from official_applications import ApplicationSession
from pengolo_library import upload_pengolo_file


def _statement(part: Passage) -> tuple[str, str]:
    """Keep provenance in the projected statement even if status is not selected."""
    if part.kind is Material.ATTRIBUTION:
        status, text = (
            "alleged",
            f"Allégation ({part.attribution}) — {part.text}",
        )
    elif part.kind is Material.DOCUMENT:
        status, text = "documented", f"Extrait documentaire — {part.text}"
    else:
        raise PermissionError
    if (
        any(not c.isprintable() and c not in "\u00a0\u202f" for c in text)
        or len(text.encode()) > 1024
    ):
        raise PermissionError
    return status, text


def _require_destination(
    app: ApplicationSession, anchor: Instance, packet: Packet, expected: str
) -> None:
    """Bind the allowlist to its authenticated project and proceeding."""
    scope = packet.scope
    if not (
        app.project
        and scope.tenant == app.scenario.tenant_id == anchor.tenant_id
        and scope.principal == UPLOADER_ID
        and scope.cabinet == app.workspace == anchor.workspace_id
        and anchor.installation_id == app.installation
        and anchor.definition.symbol == "CaseProceedings"
        and anchor.body.roles.get("target") == (scope.proceeding,)
        and len(anchor.body.roles.get("source", ())) == 1
        and packet.digest() == expected
    ):
        raise PermissionError


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


async def _check_anchor(app: ApplicationSession, anchor: Instance) -> None:
    """A link alone never grants access to its case or proceeding."""
    keys = (
        anchor.instance_id,
        anchor.body.roles["source"][0],
        anchor.body.roles["target"][0],
    )

    async def read(key: str) -> Instance:
        return await app.store.get(key)

    rows = await ordered_map(keys, read)
    if (
        rows[0] != anchor
        or tuple(row.instance_id for row in rows) != keys
        or tuple(row.definition.symbol for row in rows[1:])
        != ("Case", "Proceeding")
    ):
        raise PermissionError


class HistoricalLaw:
    """Scoped offline research. Only search and consult face the researcher.

    The evaluator supplies independently approved passages and official versions.
    A lookup proves neither reading nor legal relevance. The host checks a read
    against an independent source and approves each proposed use separately.
    """

    def __init__(
        self,
        app: ApplicationSession,
        anchor: Instance,
        packet: Packet,
        expected: str,
        versions: tuple[OfficialVersion, ...],
        authorize: Callable[[Scope, str], bool],
        read: Callable[[str], bytes],
    ) -> None:
        _require_destination(app, anchor, packet, expected)
        if len(versions) != len(packet.entries):
            raise PermissionError
        records: dict[tuple[str, date], tuple[Admission, SourceHistory]] = {}
        for entry, version in zip(packet.entries, versions, strict=True):
            law = entry.law
            if (
                entry.kind is not Material.AUTHORITY
                or law is None
                or entry.version != version.fingerprint()
                or (version.identifier, law.on) in records
            ):
                raise PermissionError
            statute = version.identifier.startswith("LEGIARTI")
            if (
                law.start if statute else law.issued
            ) != version.start or law.end != version.end:
                raise PermissionError
            history = SourceHistory(
                version=version,
                published_on=law.published.date() if law.published else None,
                available_at=entry.available,
                expiry="not_applicable"
                if not statute
                else "unknown"
                if law.expiry_unknown
                else "closed"
                if law.end
                else "open",
                access_proof=_digest(entry.access_proof),
                passage=entry.digest,
            )
            if not history.visible(packet.scope.cutoff):
                raise PermissionError
            records[version.identifier, law.on] = entry, history
        self._app = app
        self._anchor = anchor
        self._packet = packet
        self._pin = expected
        self._records = records
        self._authorize = authorize
        self._read = read
        self._readings: dict[tuple[str, date], Reading] = {}

    async def _verify(self) -> None:
        _require_destination(self._app, self._anchor, self._packet, self._pin)
        await _check_anchor(self._app, self._anchor)

    def _authorized(
        self, key: tuple[str, date]
    ) -> tuple[Admission, SourceHistory]:
        row = self._records.get(key)
        if row is None or not self._authorize(self._packet.scope, row[0].key):
            raise PermissionError
        return row

    async def search(self, query: str, on: date) -> tuple[OfficialVersion, ...]:
        """Match public identifiers or label terms after filtering the day's grants."""
        await self._verify()
        if not query.strip() or len(query) > 200:
            return ()
        terms = query.casefold().split()
        return tuple(
            h.version
            for (_, day), (entry, h) in self._records.items()
            if day == on
            and self._authorize(self._packet.scope, entry.key)
            and all(
                term in f"{h.version.identifier} {h.version.label}".casefold()
                for term in terms
            )
        )[:12]

    async def consult(self, identifier: str, on: date) -> Passage:
        """Deliver an approved passage. A new read requires a fresh check."""
        await self._verify()
        key = (identifier, on)
        entry, source = self._authorized(key)
        part = read_passage(
            self._packet.scope, entry, self._authorize, self._read
        )
        await self._verify()
        self._authorized(key)
        self._readings[key] = Reading(
            source=source,
            scope=self._pin,
            cutoff=self._packet.scope.cutoff,
            consulted_at=datetime.now(UTC),
        )
        return part

    async def verify(
        self,
        version: OfficialVersion,
        on: date,
        passage_digest: str,
        reviewer: str,
    ) -> None:
        """Record a trusted evaluator check, never a self-report by the writer."""
        await self._verify()
        key = (version.identifier, on)
        _, source = self._authorized(key)
        prior = self._readings.get(key)
        if (
            prior is None
            or source.version != version
            or source.passage != passage_digest
            or not reviewer.strip()
        ):
            raise PermissionError
        checked = Reading(
            source=source,
            scope=self._pin,
            cutoff=prior.cutoff,
            consulted_at=prior.consulted_at,
            checked_at=datetime.now(UTC),
            reviewer=_digest(reviewer),
        )
        if checked.status != "verified":
            raise PermissionError
        self._readings[key] = checked

    async def admit(
        self, inquiry: Inquiry, decisions: dict[tuple[int, str], Basis]
    ) -> tuple[TemporalReceipt, ...]:
        """Require one checked reading and an explicit assessment for each proposed use."""
        await self._verify()
        versions = {v.identifier: v for v in inquiry.versions}
        if len(versions) != len(inquiry.versions):
            raise PermissionError
        grouped: dict[str, list[Reliance]] = {}
        for number, issue in enumerate(inquiry.issues, 1):
            for identifier in issue.authorities:
                key = identifier, issue.on
                entry, source = self._authorized(key)
                reading = self._readings.get(key)
                basis = decisions.get((number, identifier))
                if (
                    reading is None
                    or reading.status != "verified"
                    or entry.law is None
                    or source.version != versions.get(identifier)
                    or basis is None
                    or basis.on != issue.on
                    or entry.law.governing_on
                    != (
                        basis.transition.governing_on
                        if basis.transition
                        else None
                    )
                ):
                    raise PermissionError
                grouped.setdefault(identifier, []).append(
                    Reliance(
                        question=number,
                        proposition=_digest(issue.model_dump_json()),
                        basis=basis,
                        reading=reading,
                    )
                )
        if grouped.keys() != versions.keys() or sum(
            map(len, grouped.values())
        ) != len(decisions):
            raise PermissionError
        receipts: list[TemporalReceipt] = []
        for identifier, uses in grouped.items():
            receipt = TemporalReceipt(
                uses=tuple(uses), admitted_at=datetime.now(UTC)
            )
            receipt.verify(
                versions[identifier], self._packet.scope.cutoff.date()
            )
            receipts.append(receipt)
        try:
            TemporalReceipt.package(
                tuple(receipts), self._packet.scope.cutoff.date()
            )
        except ValueError:
            raise PermissionError from None
        return tuple(receipts)


async def check_transfer(
    app: ApplicationSession,
    anchor: Instance,
    packet: Packet,
    expected: str,
    authorize: Callable[[Scope, str], bool],
    facts: tuple[Instance, ...],
) -> None:
    """Bind all staged rows to the ordered approved passages on each transfer."""
    _require_destination(app, anchor, packet, expected)
    packet.reauthorize(expected, authorize)
    if len(facts) != len(packet.entries) or len(
        {row.instance_id for row in facts}
    ) != len(facts):
        raise PermissionError
    await _check_anchor(app, anchor)

    async def current(row: Instance) -> Instance:
        return await app.store.get(row.instance_id)

    rows = await ordered_map(facts, current)
    for row, original, entry in zip(rows, facts, packet.entries, strict=True):
        if (
            row != original
            or row.definition.symbol != "FactAssessment"
            or entry.kind not in (Material.DOCUMENT, Material.ATTRIBUTION)
        ):
            raise PermissionError
        status, prefix = _statement(
            Passage(entry.kind, "", entry.attribution, "", None)
        )
        field = string(row.body.fields, "statement")
        if (
            row.body.fields.get("status") != status
            or not field.startswith(prefix)
            or _digest(field.removeprefix(prefix)) != entry.digest
        ):
            raise PermissionError
    packet.reauthorize(expected, authorize)


async def stage_facts(
    app: ApplicationSession,
    anchor: Instance,
    packet: Packet,
    expected: str,
    authorize: Callable[[Scope, str], bool],
    read: Callable[[str], bytes],
) -> tuple[Instance, ...]:
    """Validate a whole factual stage before the first private Library upload."""
    _require_destination(app, anchor, packet, expected)
    scope = packet.scope

    async def verify() -> None:
        await _check_anchor(app, anchor)
        if not all(authorize(scope, entry.key) for entry in packet.entries):
            raise PermissionError

    if any(
        entry.kind not in (Material.DOCUMENT, Material.ATTRIBUTION)
        for entry in packet.entries
    ):
        raise PermissionError
    await verify()
    for symbol in ("FactAssessment", "EvidenceCandidate"):
        if await app.store.search(InstanceSearch(symbol=symbol)):
            raise PermissionError
    prepared = tuple(
        _statement(item) for item in packet.open(expected, authorize, read)
    )
    results: list[Instance] = []
    library_project = UUID(app.workspace).hex
    for number, (status, text) in enumerate(prepared, 1):
        await verify()
        body = text.encode()
        uploaded = await upload_pengolo_file(
            app.scenario.gateway,
            content=body,
            name=f"source-{number}.txt",
            mime="text/plain",
            project=library_project,
        )
        if uploaded.get("projectId") != library_project:
            raise PermissionError
        document = string(uploaded, "id")
        output = await propose_evidence(
            {
                "source": {
                    "document": document,
                    "page": 1,
                    "text": text,
                    "source_digest": hashlib.sha256(body).hexdigest(),
                },
                "candidate": {
                    "kind": "fact",
                    "passage": text,
                    "start_offset": 0,
                },
            },
            {},
        )
        proposal = InstanceProposal.model_validate_json(json.dumps(output))
        if (
            proposal.symbol != "EvidenceCandidate"
            or proposal.body.documents != (document,)
            or proposal.body.fields.get("passage") != text
        ):
            raise PermissionError
        await verify()
        candidate = await app.create(proposal.symbol, proposal.body)
        fact = await app.create(
            "FactAssessment",
            InstanceBody(
                documents=(document,),
                assertions=(Assertion(field="statement", document=document),),
                fields={
                    "statement": text,
                    "status": status,
                    "rationale": "Origine de l’extrait uniquement. Portée à contrôler.",
                },
            ),
        )
        await app.create(
            "CaseFacts",
            InstanceBody(
                roles={
                    "source": anchor.body.roles["source"],
                    "proceeding": (scope.proceeding,),
                    "target": (fact.instance_id,),
                    "evidence": (candidate.instance_id,),
                }
            ),
        )
        results.append(fact)
    await verify()
    return tuple(results)
