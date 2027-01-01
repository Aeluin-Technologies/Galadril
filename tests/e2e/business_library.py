"""Meter disclosures through Utils and exercise the real tenant's Library APIs."""

import asyncio
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import PurePath
from time import perf_counter
from uuid import uuid4

from assertions import eventually, require_mapping, require_sequence
from business_documents import private_batches, projection_batches
from business_retrieval import (
    MailIndex,
    TrialScope,
    attachment_parents,
    complete_index,
    followup_mail,
    original_text,
    select_passages,
)
from clients import GatewayClient, GraphQLOperationError
from evidence_budget import EvidenceBudget
from galadril_plugin_sdk.instances import Instance
from galadril_plugins.contentieux_administratif.litigation.inquiry import (
    PassageKey,
    attachment_leads,
    complementary_passages,
    passage_key,
)
from galadril_plugins.contentieux_administratif.litigation.reads import (
    ordered_map,
)
from galadril_plugins.contentieux_administratif.litigation.research_graph import (
    ReadingPort,
    WorkingRecord,
)
from galadril_plugins.utils.sync.envelope import attachment_bytes
from gateway_scenario import GatewayScenario
from gateway_scenario import require_nonempty_string_field as string
from pengolo_library import pengolo_mutation_document, upload_pengolo_file


@dataclass(frozen=True)
class Library:
    """Map only approved, uploaded content and opaque trial evidence IDs."""

    project: str
    files: dict[str, str]
    mail: dict[str, str]
    budget: EvidenceBudget
    permitted: dict[str, set[str]]
    input_files: tuple[str, ...]
    selected_documents: tuple[str, ...]
    projection_count: int
    titles: dict[str, str] = field(default_factory=dict)
    receipts: dict[str, str] = field(default_factory=dict, repr=False)
    writing_project: str = ""
    initial: tuple[str, ...] = ()
    all_titles: dict[str, str] = field(default_factory=dict, repr=False)

    trial: TrialScope | None = field(default=None, repr=False)
    private_files: frozenset[str] = field(default_factory=frozenset, repr=False)

    page_receipts: dict[str, tuple[str, int]] = field(
        default_factory=dict, repr=False
    )

    projected_spans: frozenset[PassageKey] = field(
        default_factory=frozenset, repr=False
    )

    def delivered(self, observed: set[str]) -> set[str]:
        """Recover aliases only from the random markers minted for this project."""
        return {self.receipts[key] for key in observed if key in self.receipts}

    def aliases(self) -> dict[str, str]:
        """Resolve session-local aliases to authorized original files."""
        return {
            **{f"M{i:02}": file for i, file in enumerate(self.mail, 1)},
            **{
                f"D{i:02}": self.files[key]
                for i, key in enumerate(self.selected_documents, 1)
            },
        }


def _title(name: str) -> str:
    """Keep local Library labels single-line and strip directory components."""
    title = " ".join(
        PurePath(name.replace("\\", "/")).stem.replace("_", " ").split()
    )
    if not title.isprintable() or not 1 <= len(title) <= 512:
        raise ValueError("Invalid Library title")
    return title


async def ingest(
    scenario: GatewayScenario,
    index: MailIndex,
    documents: dict[str, bytes],
    mission: str,
    project: str,
    legal_project: str,
    *,
    supplemental: tuple[str, ...] = (),
    previous: Library | None = None,
) -> Library:
    """Publish original bytes unchanged and charge every mail projection before upload."""
    trial = index.trial_scope(
        scenario.tenant_id, project, legal_project, documents
    )
    if previous is not None and (
        previous.trial != trial
        or previous.project != project
        or previous.writing_project != legal_project
        or not previous.private_files
        or not supplemental
    ):
        raise ValueError("Changed search scope or missing follow-up")
    if previous:
        for scope, identifiers, private in (
            (project, set(previous.mail) | set(previous.files.values()), False),
            (legal_project, set(previous.private_files), True),
        ):
            await indexed(
                scenario.gateway,
                scenario.uploader_token,
                scope,
                identifiers,
                private=private,
            )
    budget = previous.budget if previous else EvidenceBudget()
    prior = tuple(previous.mail.values()) if previous else ()
    files = previous.files.copy() if previous else {}
    mail = previous.mail.copy() if previous else {}
    permitted = (
        {key: set(rows) for key, rows in previous.permitted.items()}
        if previous
        else {}
    )
    inputs = list(previous.input_files) if previous else []
    titles = previous.all_titles.copy() if previous else {}
    if previous:
        matches = select_passages(
            {
                key: [unit.text for unit in parts]
                for key, parts in index.documents.units.items()
            },
            "",
            supplemental=supplemental,
            select_followup=lambda queues: attachment_leads(
                queues, frozenset(files)
            ),
        )
        # A document hit is a lead. Charge the parent before any disclosure.
        owners: dict[str, str] = {}
        for key, row in index.messages.items():
            for digest in row.digests:
                if digest not in files and digest in matches:
                    owners.setdefault(digest, key)
        questions = [
            key
            for ranked in index.rank_many(
                supplemental, attachments=True, threads=True, limit=6
            )
            for key in ranked
        ]
        admitted = prior + tuple(
            key
            for key in budget.admit([*owners.values(), *questions])
            if key not in prior
        )
    else:
        admitted = index.search(
            mission, budget, attachments=True, threads=True, limit=50
        )
    probes: set[tuple[str, str]] = set()
    projections: list[bytes] = []
    projected: set[str] = set()

    async def put(
        name: str, data: bytes, mime: str, *, scope: str = project
    ) -> str:
        integrity = (scope, mime) not in probes
        probes.add((scope, mime))
        record = await upload_pengolo_file(
            scenario.gateway,
            content=data,
            name=name,
            mime=mime,
            project=scope,
            probe_integrity=integrity,
        )
        if record.get("projectId") != scope:
            raise ValueError("File did not remain in the project")
        return string(record, "id")

    pending: dict[str, tuple[str, bytes, str]] = {}

    async def flush(*, initial: bool) -> None:
        async def original(digest: str) -> str:
            return await put(*pending[digest])

        keys = tuple(pending)
        published = await ordered_map(keys, original)
        for digest, identifier in zip(keys, published, strict=True):
            files[digest] = identifier
            titles[digest] = _title(pending[digest][0])
            if initial:
                inputs.append(identifier)
        pending.clear()

    for name, data in documents.items():
        digest = hashlib.sha256(data).hexdigest()
        if digest not in files and digest not in pending:
            pending[digest] = (
                name,
                data,
                "image/png"
                if name.lower().endswith(".png")
                else "application/pdf",
            )
        if len(pending) == 4:
            await flush(initial=True)
    await flush(initial=True)
    messages: list[tuple[str, bytes]] = []
    for key in admitted[len(prior) :]:
        evidence = index.messages[key]
        message = evidence.message
        for part in message.attachments:
            data, descriptor = attachment_bytes(part)
            sha = descriptor.sha256
            permitted.setdefault(sha, set()).add(key)
            if sha not in files and sha not in pending:
                pending[sha] = (descriptor.name, data, descriptor.mime)
                if len(pending) == 4:
                    await flush(initial=False)
        payload = json.dumps(
            {
                "id": key,
                "subject": message.subject,
                "date": message.date,
                "from": message.sender,
                "to": message.recipients,
                "copy_count": message.copy_count,
                "thread": hashlib.sha256(
                    (message.thread_id or message.message_id).encode()
                ).hexdigest(),
                "text": original_text(message.body),
                "attachments": evidence.digests,
            },
            ensure_ascii=False,
        ).encode()
        messages.append((key, payload))
    await flush(initial=False)

    async def send_message(item: tuple[str, bytes]) -> tuple[str, str]:
        key, payload = item
        return await put(key + ".txt", payload, "text/plain"), key

    mail.update(await ordered_map(tuple(messages), send_message))
    if not mail:
        raise ValueError("No matching mail")
    existing = previous.projected_spans if previous else frozenset[PassageKey]()
    selected = select_passages(
        {
            key: [unit.text for unit in index.documents.units[key]]
            for key in files
        },
        "" if previous else mission,
        supplemental=supplemental,
        select_followup=(
            (lambda queues: complementary_passages(queues, existing))
            if previous
            else None
        ),
    )
    receipts = previous.receipts.copy() if previous else {}
    if previous:
        selected = {
            **{key: [] for key in previous.selected_documents},
            **selected,
        }
        if len(selected) > 120:
            raise ValueError("Too many distinct passages for this trial")

    page_receipts = previous.page_receipts.copy() if previous else {}

    def marker(alias: str) -> str:
        value = "entry" + uuid4().hex
        receipts[hashlib.sha256(value.encode()).hexdigest()] = alias
        return value

    aliases = {key: f"D{i:02}" for i, key in enumerate(selected, 1)}
    for number, key in enumerate(admitted[len(prior) :], 1 + len(prior)):
        row = index.messages[key]
        projections.append(
            json.dumps(
                {
                    "id": f"M{number:02}",
                    "receipt": marker(f"M{number:02}"),
                    "date": row.message.date,
                    "subject": row.message.subject[:200],
                    "batch": "complément" if previous else "initial",
                    "text": original_text(row.message.body)[:800],
                    "attachments": [
                        aliases[v] for v in row.digests if v in aliases
                    ],
                },
                ensure_ascii=False,
            ).encode()
        )
    if previous:
        passages = followup_mail(
            {
                key: original_text(index.messages[key].message.body)
                for key in admitted
            },
            supplemental,
        )
        for number, key in enumerate(admitted, 1):
            for excerpt in passages.get(key, []):
                row = index.messages[key]
                if excerpt in original_text(row.message.body)[:800]:
                    continue
                projections.append(
                    json.dumps(
                        {
                            "id": f"M{number:02}",
                            "date": row.message.date,
                            "batch": "complément",
                            "text": excerpt,
                            "receipt": marker(f"M{number:02}"),
                        },
                        ensure_ascii=False,
                    ).encode()
                )
    spans_indexed: set[PassageKey] = (
        set(previous.projected_spans) if previous else set()
    )
    for key, spans in selected.items():
        # A later search can select an attachment after its parent was indexed.
        # Link from the new passage without rewriting the earlier mail or its receipt.
        parents = attachment_parents(admitted, permitted, key)
        for text in spans:
            spans_indexed.add(passage_key(key, text))
            page_matches = {
                part.page
                for part in index.documents.units[key]
                if text in part.text
            }
            page = next(iter(page_matches)) if len(page_matches) == 1 else None
            receipt = marker(aliases[key])
            if page is not None:
                page_receipts[hashlib.sha256(receipt.encode()).hexdigest()] = (
                    key,
                    page,
                )
            projections.append(
                json.dumps(
                    {
                        "digest": aliases[key],
                        **({"attached_to": parents} if parents else {}),
                        "batch": "complément" if previous else "initial",
                        "receipt": receipt,
                        "page": page,
                        "text": text,
                    },
                    ensure_ascii=False,
                ).encode()
            )

    async def upload_batch(batch: bytes) -> str:
        name = hashlib.sha256(batch).hexdigest() + ".txt"
        return await put(name, batch, "text/plain", scope=legal_project)

    batches = projection_batches(projections, followup=previous is not None)
    # Finish indexing the originals before publishing any derived batch.
    # This also lets the two index slots admit adjacent private batches together.
    # Recheck both scopes below in case access changes during projection.
    await indexed(
        scenario.gateway,
        scenario.uploader_token,
        project,
        set(mail) | set(files.values()),
    )
    projected.update(await ordered_map(batches, upload_batch))
    if len(projected) != len(batches):
        raise ValueError("Duplicate private batch receipt")
    print(
        f"E2E stage: {len(mail)} mail, {len(files)} originals, {len(projected)} private batches",
        flush=True,
    )
    if previous:
        if not projected.isdisjoint(previous.private_files):
            raise ValueError("Replaced a prior private batch receipt")
        projected.update(previous.private_files)
    async with asyncio.TaskGroup() as tasks:
        for scope, identifiers, private in (
            (project, set(mail) | set(files.values()), False),
            (legal_project, projected, True),
        ):
            tasks.create_task(
                indexed(
                    scenario.gateway,
                    scenario.uploader_token,
                    scope,
                    identifiers,
                    private=private,
                )
            )

    if len(mail) != budget.consulted or len(inputs) != len(documents):
        raise ValueError("Incomplete Library ingestion")
    return Library(
        project,
        files,
        mail,
        budget,
        permitted,
        tuple(inputs),
        tuple(selected),
        len(projected),
        {key: titles[key] for key in selected},
        receipts,
        legal_project,
        previous.initial if previous else admitted,
        titles,
        trial,
        frozenset(projected),
        page_receipts,
        frozenset(spans_indexed),
    )


class _PendingReads:
    """Coalesce concurrent reads through one principal's port, never completed results."""

    def __init__(self, store: ReadingPort, owner: asyncio.TaskGroup) -> None:
        self._store = store
        self._owner = owner
        self._live: dict[str, asyncio.Task[Instance]] = {}
        self._slots = asyncio.Semaphore(4)

    async def _read(self, identifier: str) -> Instance:
        async with self._slots:
            return await self._store.get(identifier)

    async def get(self, identifier: str, /) -> Instance:
        """Share only a still-running request. Always check new or repeated reads."""
        task = self._live.get(identifier)
        if task is None or task.done():
            task = self._owner.create_task(self._read(identifier))
            self._live[identifier] = task
        try:
            return await asyncio.shield(task)
        finally:
            if task.done() and self._live.get(identifier) is task:
                del self._live[identifier]


async def working_rows(graph: WorkingRecord, store: ReadingPort) -> list[bytes]:
    """Collect a bounded group in order, failing before upload on any stale pin."""

    async def read_one(port: ReadingPort, key: str) -> bytes:
        finding = await graph.recall(port, key)
        return json.dumps(
            {"kind": "instruction préparatoire", "finding": finding},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()

    rows: list[bytes] = []
    for start in range(0, len(graph.questions), 4):
        async with asyncio.TaskGroup() as group:
            port = _PendingReads(store, group)
            tasks = [
                group.create_task(read_one(port, question.key))
                for question in graph.questions[start : start + 4]
            ]
        rows.extend(task.result() for task in tasks)
    return rows


async def index_working_note(
    scenario: GatewayScenario,
    project: str,
    graph: WorkingRecord,
    store: ReadingPort,
) -> None:
    """Keep authorized questions independently searchable after private indexing."""
    identifiers: set[str] = set()
    rows = await working_rows(graph, store)

    async def upload(data: bytes) -> str:
        record = await upload_pengolo_file(
            scenario.gateway,
            content=data,
            name=hashlib.sha256(data).hexdigest() + ".txt",
            mime="text/plain",
            project=project,
        )
        if record.get("projectId") != project:
            raise ValueError("Changed writing scope")
        return string(record, "id")

    batches = tuple(private_batches(rows, target=32768))
    identifiers.update(await ordered_map(batches, upload))
    if len(identifiers) != len(batches):
        raise ValueError("Duplicate research batch receipt")
    await indexed(
        scenario.gateway,
        scenario.uploader_token,
        project,
        identifiers,
        private=True,
    )


async def indexed(
    gateway: GatewayClient,
    token: str,
    project: str,
    expected: set[str],
    *,
    private: bool = False,
) -> None:
    """Require a terminal indexing receipt for every searchable item, across pages."""

    previous = -1
    started = perf_counter()
    scope = "private" if private else "comparison"

    async def ready() -> bool:
        nonlocal previous
        remaining = expected.copy()
        after = None
        for _ in range(32):
            result = await gateway.execute(
                token,
                """query($project:String!,$after:String){pengoloLibrary(projectId:$project,after:$after){
                after items{id projectId data{retrieval{status profileId warnings}}}}}""",
                {"project": project, "after": after},
            )
            page = require_mapping(result.get("pengoloLibrary"), "library")
            for item in require_sequence(page.get("items"), "files"):
                file = require_mapping(item, "file")
                if file.get("projectId") != project:
                    raise AssertionError("Unexpected document scope")
                metadata = require_mapping(file.get("data"), "metadata").get(
                    "retrieval"
                )
                identifier = string(file, "id")
                if (
                    identifier in remaining
                    and metadata is not None
                    and complete_index(
                        require_mapping(metadata, "retrieval"),
                        private=private,
                    )
                ):
                    remaining.remove(identifier)
            if not remaining or page.get("after") is None:
                complete = len(expected) - len(remaining)
                if complete != previous:
                    previous = complete
                    elapsed = round(perf_counter() - started)
                    print(
                        f"E2E stage: {scope} index {complete}/{len(expected)} in {elapsed}s",
                        flush=True,
                    )
                return not remaining
            after = string(page, "after")
        raise ValueError("Library page limit exceeded")

    await eventually(
        ready,
        timeout_seconds=180,
        description="Complete scoped Library indexing",
        abort_on=(GraphQLOperationError, ValueError, AssertionError),
    )


def require_rejection(error: GraphQLOperationError, field: str) -> None:
    """Match the public Pengolo denial without mistaking a transport failure for it."""
    (denial,) = error.errors
    assert error.status_code == 200 and denial.get("path") == [field]
    assert (
        require_mapping(denial.get("extensions"), "code").get("code")
        == "REQUEST_FAILED"
    )


_SEARCH = """query($input:DocumentSearchInput!){ documentSearch(input:$input){
    hits{sourceId sourceChecksum graphScore eskgRefs{eventId}} warnings engine embeddingProfile lexicalBackend
}}"""


async def verify_isolation(
    session: GatewayScenario, tenant: str, foreign: str
) -> None:
    """Warm caches with an owned secondary marker before probing each denied scope."""
    marker = "boundary" + uuid4().hex
    file = await upload_pengolo_file(
        session.gateway, tenant=tenant, content=marker.encode()
    )
    identifier = string(file, "id")
    for actor in (session.uploader_token, session.outsider_token):
        try:
            await session.gateway.execute(
                actor,
                pengolo_mutation_document("pengoloDownload"),
                {"input": {"id": identifier}},
            )
        except GraphQLOperationError as error:
            require_rejection(error, "pengoloDownload")
        else:
            raise AssertionError("Unauthorized download capability")

    async def probe(actor: str) -> bool:
        page = await session.gateway.execute(
            actor,
            _SEARCH,
            {
                "input": {
                    "fileIds": [identifier],
                    "mode": "lexical",
                    "includeEskg": False,
                    "query": marker,
                }
            },
        )
        hits = require_sequence(
            require_mapping(page.get("documentSearch"), "page").get("hits"),
            "hits",
        )
        if any(
            string(require_mapping(hit, "result"), "sourceId") != identifier
            for hit in hits
        ):
            raise AssertionError("Search returned an unrelated source")
        return bool(hits)

    await eventually(
        lambda: probe(foreign),
        timeout_seconds=40,
        description="secondary owner can retrieve the control file",
    )
    for actor in (session.uploader_token, session.outsider_token):
        try:
            leaked = await probe(actor)
        except GraphQLOperationError as error:
            error.require_search_rejection()
        else:
            if leaked:
                raise AssertionError("Secondary index crossed tenant boundary")
    assert await probe(foreign), (
        "Secondary owner lost access during negative probes"
    )


async def compare(
    gateway: GatewayClient,
    token: str,
    foreign: str,
    library: Library,
    mission: str,
    *,
    context: dict[str, object] | None = None,
    allowed: set[str] | None = None,
) -> list[dict[str, object]]:
    """Measure one lexical service query per authorization scope."""
    query = mission[:500]
    scope = list(library.mail)

    async def search(actor: str) -> dict[str, object]:
        result = await gateway.execute(
            actor,
            _SEARCH,
            {
                "input": {
                    **(
                        {"projectId": library.project, "fileIds": scope}
                        if context is None
                        else {"pluginContext": context}
                    ),
                    "query": query,
                    "mode": "lexical",
                    "includeEskg": False,
                    "limit": 20,
                }
            },
        )
        return dict(require_mapping(result.get("documentSearch"), "search"))

    results: list[dict[str, object]] = []
    start = perf_counter()
    page = await search(token)
    elapsed = round((perf_counter() - start) * 1000)
    if (
        page.get("engine") != "first-stage"
        or page.get("embeddingProfile") is not None
    ):
        raise ValueError("Unexpected ranking or embedding")
    hits = [
        require_mapping(hit, "hit")
        for hit in require_sequence(page.get("hits"), "search hits")
    ]
    if context is None and not hits:
        raise ValueError("Lexical baseline returned no hits")
    if allowed is not None and any(
        string(hit, "sourceId") not in allowed for hit in hits
    ):
        raise ValueError("GOL search left the admitted neighborhood")
    ranking = list(
        dict.fromkeys(
            library.mail[string(hit, "sourceId")]
            for hit in hits
            if string(hit, "sourceId") in library.mail
        )
    )
    try:
        denied = await search(foreign)
    except GraphQLOperationError as error:
        error.require_search_rejection()
    else:
        if require_sequence(denied.get("hits"), "foreign results"):
            raise AssertionError("Cross-tenant search returned content")
    results.append(
        {
            "gol_scope": context is not None,
            "requested_mode": "lexical",
            "requested_eskg": False,
            "elapsed_ms": elapsed,
            "ranking": ranking,
            "engine": page.get("engine"),
            "warnings": page.get("warnings"),
            "graph_hits": sum(
                hit.get("graphScore") is not None for hit in hits
            ),
            "linked_hits": sum(bool(hit.get("eskgRefs")) for hit in hits),
            "profile": page.get("embeddingProfile"),
            "backend": page.get("lexicalBackend"),
        }
    )
    return results
