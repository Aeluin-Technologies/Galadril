"""Join a live, scoped study read with the private replay and GOLT receipt."""

import asyncio
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from itertools import batched

import psycopg
from amarth.observations import Observation, ObservationWindow
from amarth.study import Investigation
from assertions import require_mapping
from clients import ONTOLOGY_ID, POSTGRES_DSN, WorkerRequest, fetch_probe_rows
from environment import ReviewDenied, runfile
from scalar_offer import Selection, replay
from study_checkpoint import Handoff
from study_manifest import (
    ObservationRow,
    SourceMismatch,
    StudyRow,
    Upload,
    bind_sources,
    subject_manifest,
)
from study_permit import ReviewAccess, checked_read
from study_trial import StudyOrigin, adjusted_design


@dataclass(frozen=True, slots=True, repr=False)
class StudyCandidates:
    """One bounded private snapshot. Resolve permissions separately."""

    states: tuple[ObservationRow, ...]
    study: StudyRow
    sources: Mapping[str, Upload]


async def study_candidates(
    tenant: str, entity: str, run: str, *, review: "StudyReview | None" = None
) -> StudyCandidates:
    """Take a bounded snapshot after checking the review scope locally.

    Raises:
        ValueError: If the review scope, subject manifest or stored rows
            are inconsistent. An incompatible request never opens a connection.
    """
    paths = review.paths(tenant, entity, run) if review is not None else []
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute(
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
        )
        await db.execute("SET LOCAL TIME ZONE 'UTC'")
        cursor = await db.execute(
            """SELECT window_start,window_end,result_summary
               FROM public.causal_runs
               WHERE tenant_id=%s AND target=%s AND cache_key=%s
               AND status='success' LIMIT 2""",
            (tenant, "entity:" + entity, run),
        )
        (raw,) = await fetch_probe_rows(cursor)
        study = StudyRow.parse(raw, ONTOLOGY_ID)
        cursor = await db.execute(
            """SELECT event_time,state_type,entity_id,event_id,state_value
               FROM public.entity_states
               WHERE tenant_id=%s AND entity_id=%s
               ORDER BY event_time,entity_id,event_id,state_type LIMIT 31""",
            (tenant, entity),
        )
        rows = await fetch_probe_rows(cursor)

        inputs: Sequence[tuple[object, ...]] = ()
        if review is not None:
            handoff = review.original
            cursor = await db.execute(
                """SELECT sink.result #>> '{output,record,storage_path}',
                          sink.result #>> '{output,record,payload_ref,content_hash}',
                          sink.result #>> '{output,record,payload_ref,size_bytes}',
                          sink.result #>> '{output,record,record_id}', event.event_id
                   FROM public.pipeline_executions AS sink
                   JOIN public.eskg_events AS event ON event.tenant_id=sink.tenant_id
                     AND event.properties->>'record_id'=sink.result #>> '{output,record,record_id}'
                     AND event.properties->>'gol_receipt'<>''
                   JOIN public.entity_states AS state ON state.tenant_id=event.tenant_id
                     AND state.event_id=event.event_id AND state.event_time=event.event_time
                     AND state.entity_id=%s AND state.state_type='E2E_OBSERVATION'
                   WHERE sink.tenant_id=%s AND sink.pipeline=%s
                     AND sink.step='sink' AND sink.status='completed'
                     AND sink.result #>> '{output,record,source}'='e2e_text'
                     AND sink.result #>> '{output,record,payload_ref,hash_algorithm}'='SHA256'
                     AND sink.result #>> '{output,record,storage_path}'=ANY(%s)
                   LIMIT 31""",
                (
                    entity,
                    tenant,
                    "/".join((tenant, handoff.pipeline, handoff.revision)),
                    paths,
                ),
            )
            inputs = await fetch_probe_rows(cursor)
    if len(rows) != 30:
        raise ValueError("Incomplete or ambiguous adjusted study")
    states = tuple(ObservationRow.parse(r, ONTOLOGY_ID) for r in rows)
    sources = (
        bind_sources(
            tenant,
            review.original.source,
            review.uploads,
            inputs,
            tuple(r.event for r in states),
        )
        if review
        else {}
    )
    return StudyCandidates(states, study, sources)


async def _receipt(selection: Selection) -> bytes:
    """Verify every occurrence through the existing Rust evidence format."""
    parts = {
        "source": selection.source,
        "plan": selection.plan,
        "archive": selection.archive,
        "roster": b"".join(selection.roster),
        "selection": b"".join(selection.selection),
    }
    framed = b"".join(len(p).to_bytes(4, "big") + p for p in parts.values())
    process = await asyncio.create_subprocess_exec(
        runfile("platform/knowledge/receipts/check_vision"),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(3):
            output, _ = await process.communicate(framed)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    fields = {k: sha256(part).hexdigest() for k, part in parts.items()}
    expected = json.dumps(
        {"type": "Receipt", "fields": fields},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    if process.returncode != 0 or output != expected:
        raise ValueError("Scientific evidence commitment mismatch")
    return sha256(output).digest()


async def replay_commitment(window: ObservationWindow, document: str) -> bytes:
    """Reproduce the admitted Vision report and cross-check its receipt.

    Use only an independently authorized window and document. Drain private
    native work on cancellation before releasing the guard. The digest is
    for comparison within the review, never for establishing a new grant.

    Raises:
        ValueError: The protocol, replay or receipt does not agree.
        TimeoutError: The receipt process exceeded its pipe deadline.
    """
    plan = Investigation.model_validate(adjusted_design())
    task = asyncio.create_task(
        asyncio.to_thread(replay, plan, window, document)
    )
    try:
        selection = await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.wait((task,))
            except asyncio.CancelledError:
                continue
        if not task.cancelled():
            _ = task.exception()
        raise
    return await _receipt(selection)


async def _observations(
    access: ReviewAccess,
    rows: tuple[ObservationRow, ...],
    tenant: str,
    entity: str,
    sources: Mapping[str, Upload],
) -> tuple[Observation, ...]:
    """Authorize bounded groups under one accumulating calculation."""
    points: list[Observation] = []
    for batch in batched(rows, 5):

        async def projection(
            items: tuple[ObservationRow, ...] = batch,
        ) -> tuple[Observation, ...]:
            authorized = tuple(
                row.observation(tenant, entity, source=sources[row.event])
                for row in items
            )
            if not points:
                first, second, *_ = items
                for state, other in ((first, second), (second, first)):
                    try:
                        state.observation(
                            tenant, entity, source=sources[other.event]
                        )
                    except SourceMismatch:
                        continue
                    raise AssertionError("Swapped observation source accepted")
                print(
                    "Review locally refused swapped source bindings", flush=True
                )
            return authorized

        requests = tuple(row.read.request() for row in batch)
        points.extend(await checked_read(access, requests, projection))
        print("Review state permits settled", len(points), flush=True)
    return tuple(points)


async def _reject_change(access: ReviewAccess, study: StudyRow) -> None:
    """A changed signed proposal must not reach a scientific method."""
    request = study.read.request()
    proposal = require_mapping(request["proposal"], "study")
    document = proposal.get("investigation")
    if not isinstance(document, str):
        raise ValueError("Missing original investigation")
    request["proposal"] = {**proposal, "investigation": document + " "}

    async def unexpected() -> None:
        raise AssertionError("Gateway allowed a changed signed study")

    try:
        await checked_read(access, (request,), unexpected)
    except ReviewDenied as error:
        error.require_phase("provenance")
        print("Review provenance phase confirmed", flush=True)
        return
    raise AssertionError("Missing rejection")


@dataclass(frozen=True, slots=True, repr=False)
class StudyReview:
    """Private recheck of one completed study. Carries no reusable permission."""

    original: Handoff
    entity: str
    run: str
    origin: StudyOrigin
    uploads: tuple[Upload, ...]

    def paths(self, tenant: str, entity: str, run: str) -> list[str]:
        """Resolve the original paths without consulting any database.

        Raises:
            ValueError: If any coordinate or the promoted roster differs.
        """
        if (tenant, entity, run) != (
            self.original.tenant,
            self.entity,
            self.run,
        ):
            raise ValueError("Inconsistent source review")
        return list(
            subject_manifest(tenant, self.original.source, self.uploads)
        )

    async def open(self, call: WorkerRequest) -> ReviewAccess:
        """Reauthorize the source under a distinct review computation."""
        return await ReviewAccess.open(call, self.original, self.origin.lineage)

    async def check(self, call: WorkerRequest, *, probe: bool = False) -> bytes:
        """Return a local comparison digest only after successful settlement."""
        access = await self.open(call)
        cut = await study_candidates(
            self.original.tenant, self.entity, self.run, review=self
        )
        points = await _observations(
            access, cut.states, self.original.tenant, self.entity, cut.sources
        )
        print("Review authorized 30 original observations", flush=True)
        print("Review bound 30 promoted subject sources", flush=True)
        print("Review matched 90 uploaded study values", flush=True)
        study = cut.study
        instance = (
            "gol:"
            + sha256(self.original.source.encode()).hexdigest()
            + ":"
            + sha256(("causal-cache:" + self.run).encode()).hexdigest()
        )

        async def verify() -> bytes:
            document = study.document(
                self.entity, self.run, instance, self.origin.document_digest
            )
            if study.end - study.start != timedelta(minutes=30):
                raise ValueError("Unexpected adjusted window")
            window = ObservationWindow(
                start=study.start,
                end=study.end,
                bucket=timedelta(seconds=1),
                observations=points,
            )
            return await replay_commitment(window, document)

        receipt = await checked_read(access, (study.read.request(),), verify)
        print(
            "Review reproduced adjusted report, contrast and GOLT receipt",
            flush=True,
        )
        if probe:
            await _reject_change(access, study)
            print("Review changed signed study refused", flush=True)
        return receipt
