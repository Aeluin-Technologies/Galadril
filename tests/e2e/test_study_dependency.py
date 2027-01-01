"""Private verification of authorization for one contributing state."""

import json
import sys
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass
from hashlib import sha256

import psycopg
import pytest
from assertions import require_json_object, require_mapping, require_sequence
from authentication import authenticated_token, token_claims
from clients import (
    ONTOLOGY_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    RelationshipSpec,
    WorkerRequest,
    fetch_probe_rows,
)
from dependency_roster import StudyInputs, state_key
from environment import ReviewDenied
from gateway_scenario import (
    GatewayScenario,
    gateway_scenario,
    provision_fixture_administrator,
)
from reader_contract import require_refusal
from scenario import ADMIN
from study_checkpoint import Handoff, LedgerRow
from study_evidence import STUDY_QUERY, study_definition
from study_manifest import ObservationRow
from study_permit import (
    AdmissionSeries,
    ReviewAccess,
    ReviewPurpose,
    checked_read,
)
from study_release import (
    authorize_transfer,
    can_execute,
    read_ledger,
    require_denial,
    require_transfer_refusal,
    restore_context,
)
from study_review import study_candidates
from study_trial import StudyOrigin, require_study_text, run_adjusted_study


@pytest.fixture
def anyio_backend() -> str:
    """Run the same event loop as the signed study."""
    return "asyncio"


def _resource(instance: str) -> str:
    return "-".join(
        text.encode().hex()
        for text in (TENANT_ID, ONTOLOGY_ID, "CausalRun", instance)
    )


async def _exact_instance(handoff: Handoff, entity: str, run: str) -> str:
    """Bind the concrete resource to the admitted source and successful cache key."""
    if not handoff.source.startswith(f"raw:{TENANT_ID}/"):
        raise AssertionError("Unexpected source scope")
    instance = (
        "gol:"
        + sha256(handoff.source.encode()).hexdigest()
        + ":"
        + sha256(("causal-cache:" + run).encode()).hexdigest()
    )
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute("SET TRANSACTION READ ONLY")
        cursor = await db.execute(
            """SELECT COUNT(*) FROM public.causal_runs
               WHERE tenant_id=%s AND target=%s AND cache_key=%s
               AND status='success' AND result_summary->>'gol_id'=%s
               AND result_summary->>'gol_symbol_key'=%s""",
            (
                TENANT_ID,
                f"entity:{entity}",
                run,
                instance,
                f"{ONTOLOGY_ID}::CausalRun",
            ),
        )
        if await fetch_probe_rows(cursor) != [(1,)]:
            raise AssertionError("Study source binding mismatch")
    return _resource(instance)


async def _inputs(handoff: Handoff, entity: str) -> StudyInputs:
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute("SET TRANSACTION READ ONLY")
        cursor = await db.execute(
            """
            SELECT sink.result #>> '{output,record,storage_path}',
                   s.state_value->>'source_field', s.entity_id, s.event_id,
                   s.state_value->>'gol_state_symbol_key',
                   s.state_value->>'gol_state_id', projection.value->>'event_time'
              FROM public.pipeline_executions sink
              JOIN eskg_events e ON e.tenant_id=sink.tenant_id
               AND e.properties->>'record_id'=sink.result #>> '{output,record,record_id}'
               AND e.properties->>'gol_receipt'<>''
              JOIN entity_states s ON s.tenant_id=e.tenant_id
               AND s.event_id=e.event_id AND s.event_time=e.event_time
              CROSS JOIN LATERAL (SELECT s.state_value->'gol_state_value' AS value) projection
             WHERE sink.tenant_id=%s AND sink.pipeline=%s
               AND sink.step='sink' AND sink.status='completed'
               AND s.state_type='E2E_OBSERVATION'
               AND s.state_value->>'gol_state_receipt'<>''
               AND projection.value->>'tenant_id'=s.tenant_id
               AND projection.value->>'entity_id'=s.entity_id
               AND projection.value->>'event_id'=s.event_id
               AND projection.value->>'state_type'=s.state_type
               AND (projection.value->>'event_time')::timestamptz=s.event_time
               AND (projection.value->'scalar_names') ?& ARRAY['x','y','z']
               AND jsonb_array_length(projection.value->'scalar_names')=jsonb_array_length(projection.value->'scalar_values')
               AND NOT EXISTS (
                 SELECT 1 FROM jsonb_array_elements_text(projection.value->'scalar_names')
                 WITH ORDINALITY AS labels(field_name,ordinal)
                 WHERE (projection.value->'scalar_values'->(labels.ordinal::int-1)) IS DISTINCT FROM
                       (s.state_value->'scalar_evidence'->labels.field_name)
               )
             LIMIT 37
            """,
            (
                TENANT_ID,
                "/".join((TENANT_ID, handoff.pipeline, handoff.revision)),
            ),
        )
        records = await fetch_probe_rows(cursor)
    rows: list[tuple[object, ...]] = []
    for record in records:
        path, cohort, member, event, symbol, instance, instant = map(
            require_study_text, record
        )
        source = "raw:" + path.removeprefix("s3://lake/")
        local = f"state:{member}:{event}:E2E_OBSERVATION:{instant}"
        if (
            instance
            != "gol:"
            + sha256(source.encode()).hexdigest()
            + ":"
            + sha256(local.encode()).hexdigest()
        ):
            raise AssertionError("Mismatched state binding")
        rows.append((path, cohort, member, event, symbol, instance))
    return StudyInputs.bind(rows, handoff.source, entity)


@dataclass(frozen=True, slots=True)
class Pages:
    """Expected full and unchanged analytical responses under the same token."""

    query: str
    full: dict[str, object]
    known: str
    delta: dict[str, object]

    @classmethod
    async def capture(
        cls, scenario: GatewayScenario, entity: str, run: str
    ) -> "Pages":
        """Require one nonempty authorized snapshot of this precise run."""
        query = study_definition(entity, run)
        result = await scenario.gateway.execute(
            scenario.uploader_token, STUDY_QUERY, {"definition": query}
        )
        full = require_json_object(
            require_study_text(result["analyticalSnapshot"]), "original"
        )
        study = require_mapping(
            require_mapping(full["sources"], "sources")["study"], "study"
        )
        rows = require_sequence(study.get("rows"), "records")
        if (
            not rows
            or study.get("ids") != [entity] * len(rows)
            or not all(
                require_mapping(r, "record").get("run") == run for r in rows
            )
        ):
            raise AssertionError("Mismatched projection")
        known = json.dumps({"study": require_study_text(study["snapshot"])})
        delta: dict[str, object] = {
            "snapshot": require_study_text(full["snapshot"]),
            "sources": {},
        }
        return cls(query, full, known, delta)

    async def verify(
        self, scenario: GatewayScenario, withdrawn: str | None
    ) -> None:
        """Check exact authorized snapshots or explicit denials on both paths."""
        for known, expected in ((None, self.full), (self.known, self.delta)):
            variables = {"definition": self.query}
            if known is not None:
                variables["known"] = known
            response = await scenario.gateway.request(
                scenario.uploader_token, STUDY_QUERY, variables
            )
            body = require_json_object(response.content, "study")
            if withdrawn is not None:
                readable = await scenario.spicedb.allowed(
                    resource_type="gol_resource",
                    resource_id=withdrawn,
                    permission="read",
                    user_id=UPLOADER_ID,
                )
                require_refusal(response.status_code, body, readable=readable)
            else:
                if response.status_code != 200 or "errors" in body:
                    raise AssertionError("Authorized read unavailable")
                page = require_mapping(body.get("data"), "payload")
                decoded = require_json_object(
                    require_study_text(page["analyticalSnapshot"]), "snapshot"
                )
                if json.dumps(decoded, sort_keys=True) != json.dumps(
                    expected, sort_keys=True
                ):
                    raise AssertionError(
                        "Page changed during authorization probe"
                    )


@dataclass(frozen=True, slots=True, repr=False)
class BatchHistory:
    """Hold only candidates. Each private projection requires a live read."""

    handoff: Handoff
    origin: StudyOrigin
    entity: str
    prior: ObservationRow
    other: ObservationRow
    access: ReviewAccess
    series: AdmissionSeries
    outside: bool

    @classmethod
    async def begin(
        cls,
        call: WorkerRequest,
        handoff: Handoff,
        origin: StudyOrigin,
        entity: str,
        run: str,
        inputs: StudyInputs,
        series: AdmissionSeries,
        *,
        outside: bool,
    ) -> "BatchHistory":
        """Read two disjoint states under one authority before withdrawal."""
        access = await ReviewAccess.open(
            call,
            handoff,
            origin.lineage,
            purpose=ReviewPurpose.DECOY if outside else ReviewPurpose.HISTORY,
        )
        series.accept(access)
        cut = await study_candidates(handoff.tenant, entity, run)
        rows: dict[str, ObservationRow] = {}
        for row in cut.states:
            key = state_key(
                require_study_text(row.read.request().get("instanceId"))
            )
            if key not in inputs.resources or key in rows:
                raise AssertionError("Unexpected or repeated signed input")
            rows[key] = row
        pair = cls(
            handoff,
            origin,
            entity,
            rows[inputs.contributor],
            rows[inputs.untouched],
            access,
            series,
            outside,
        )
        await pair.read(access, pair.prior)
        await pair.read(access, pair.other)
        return pair

    async def read(self, access: ReviewAccess, row: ObservationRow) -> None:
        """Consume no state values until authorized and retain no result."""

        async def verify() -> None:
            row.observation(self.handoff.tenant, self.entity)

        await checked_read(access, (row.read.request(),), verify)

    async def independent(self, purpose: ReviewPurpose) -> ReviewAccess:
        """Confirm the same data scope and a distinct admission and context."""
        access = await ReviewAccess.open(
            self.access.call, self.handoff, self.origin.lineage, purpose=purpose
        )
        self.series.accept(access)
        return access

    async def withdrawn(self) -> None:
        """Only the live admission carrying the lost dependency must fail."""
        if self.outside:
            await self.read(self.access, self.other)
            return

        async def unexpected() -> None:
            raise AssertionError(
                "Reader withdrawal failed to fence the computation"
            )

        try:
            await checked_read(
                self.access, (self.other.read.request(),), unexpected
            )
        except ReviewDenied as error:
            error.require_phase("dependencies")
            print("INPUT inside dependencies phase confirmed", flush=True)
        else:
            raise AssertionError("Missing historical read denial")

        fresh = await self.independent(ReviewPurpose.ISOLATED)
        await self.read(fresh, self.other)

    async def restored(self) -> None:
        """A newly authorized command can again use both inputs."""
        renewed = await self.independent(
            ReviewPurpose.DECOY_RESTORED
            if self.outside
            else ReviewPurpose.RESTORED
        )
        await self.read(renewed, self.prior)
        await self.read(renewed, self.other)


@dataclass(frozen=True, slots=True, repr=False)
class Witness:
    """One already released study and two fixed input resources."""

    scenario: GatewayScenario
    handoff: Handoff
    origin: StudyOrigin
    entity: str
    run: str
    study: str
    inputs: StudyInputs
    pages: Pages
    ledger: LedgerRow

    async def check(
        self, key: str, *, owner: bool, reader: bool, ingestion: bool = True
    ) -> None:
        """Require one precisely isolated state and no unrelated denial."""
        scenario = self.scenario
        claims = token_claims(scenario.uploader_token)
        if claims.sub != UPLOADER_ID or claims.tenant_id != TENANT_ID:
            raise AssertionError("Principal changed")
        if not await can_execute(scenario):
            raise AssertionError("Pipeline execution unavailable")

        async def verify(
            kind: str, resource: str, right: str, expected: bool
        ) -> None:
            decision = await scenario.spicedb.allowed(
                resource_type=kind,
                resource_id=resource,
                permission=right,
                user_id=UPLOADER_ID,
            )
            if decision != expected:
                raise AssertionError(f"Uncontrolled {kind} {right} permission")

        await verify("tenant", TENANT_ID, "member", True)
        await verify("tenant", TENANT_ID, "manage", False)
        await verify("tenant", TENANT_ID, "ingest", False)
        await verify("group", f"{TENANT_ID}/default", "ingester", ingestion)
        await verify("group", f"{TENANT_ID}/default", "ingest", ingestion)
        await verify(
            "raw", self.handoff.source.removeprefix("raw:"), "view", True
        )
        await verify("entity_state", f"{TENANT_ID}/{self.entity}", "view", True)
        await verify("gol_resource", self.study, "read", True)
        await verify("gol_resource", self.study, "transfer", True)
        await verify("gol_resource", _resource("__schema"), "describe", True)
        for right, expected in (
            ("owner", owner),
            ("readers", reader),
            ("write", owner),
            ("transfer", owner or reader),
        ):
            await verify("gol_resource", key, right, expected)
        for instance in sorted(self.inputs.resources):
            await verify(
                "gol_resource",
                instance,
                "read",
                instance != key or owner or reader,
            )

    async def unchanged(self) -> None:
        """Bind all subsequent reads to the same committed execution."""
        if await read_ledger(self.handoff, self.run) != self.ledger:
            raise AssertionError("Execution changed")
        if (
            await _exact_instance(self.handoff, self.entity, self.run)
            != self.study
        ):
            raise AssertionError("Study changed")

    async def positive(self) -> None:
        """Reconcile the same snapshot and unused broker permit."""
        call = self.scenario.environment.worker_request
        await self.pages.verify(self.scenario, None)
        context = await restore_context(
            call, self.handoff, self.handoff.restore(self.ledger)
        )
        await authorize_transfer(call, context, self.handoff.target)
        await self.unchanged()

    async def compare(self, series: AdmissionSeries, *, outside: bool) -> None:
        """Withdraw only the selected reader after an authorized control."""
        key = self.inputs.control if outside else self.inputs.contributor
        label = "outside" if outside else "inside"
        grant = RelationshipSpec(
            "gol_resource", key, "readers", "user", UPLOADER_ID
        )
        ownership = RelationshipSpec(
            "gol_resource", key, "owner", "user", UPLOADER_ID
        )
        db = self.scenario.spicedb
        call = self.scenario.environment.worker_request
        restore = self.handoff.restore(self.ledger)
        await self.check(key, owner=True, reader=False)

        async with AsyncExitStack() as cleanup:
            cleanup.push_async_callback(db.delete, grant)
            await db.touch(grant)
            cleanup.push_async_callback(db.touch, ownership)
            await db.delete(ownership)
            await self.check(key, owner=False, reader=True)
            await self.positive()
            print(f"INPUT {label} reader positive", flush=True)
            pair = await BatchHistory.begin(
                self.scenario.environment.review_request,
                self.handoff,
                self.origin,
                self.entity,
                self.run,
                self.inputs,
                series,
                outside=outside,
            )
            print(f"INPUT {label} both state reads admitted", flush=True)
            opened = await restore_context(call, self.handoff, restore)
            start = time.monotonic()
            await db.delete(grant)
            await self.check(key, owner=False, reader=False)
            if time.monotonic() - start >= 10:
                raise AssertionError(
                    "Inconclusive elapsed time before transfer"
                )
            print(f"INPUT {label} isolated withdrawal", flush=True)
            if outside:
                await authorize_transfer(call, opened, self.handoff.target)
            else:
                await require_transfer_refusal(
                    call, opened, self.handoff.target
                )
            await pair.withdrawn()
            print(
                f"INPUT {label} history and current scope checked", flush=True
            )
            if time.monotonic() - start >= 90:
                raise AssertionError(
                    "Inconclusive elapsed time on prior context"
                )
            print(f"INPUT {label} existing context verified", flush=True)
            if outside:
                await self.positive()
            else:
                await require_denial(call, "runtime", restore)
                print("INPUT inside restore refused", flush=True)
                await self.pages.verify(self.scenario, key)
                await self.unchanged()
            await self.check(key, owner=False, reader=False)
            print(
                f"INPUT {label} fresh restore and both pages verified",
                flush=True,
            )
            await db.touch(grant)
            await self.check(key, owner=False, reader=True)
            await pair.restored()
            await self.positive()
        await self.check(key, owner=True, reader=False)
        await self.positive()
        print(f"INPUT {label} recovered", flush=True)


async def _ingest_grant(scenario: GatewayScenario, enabled: bool) -> None:
    """Change only the member's disposable default-domain ingest relation."""
    reply = await scenario.gateway.execute(
        authenticated_token(ADMIN),
        """
        mutation SetDomain($member: String!, $enabled: Boolean!){
            administration {
                setDataDomainGrant(groupId:"default",userId:$member,grant:INGEST,enabled:$enabled)
            }
        }
        """,
        {"member": UPLOADER_ID, "enabled": enabled},
    )
    if (
        require_mapping(reply["administration"], "administration").get(
            "setDataDomainGrant"
        )
        is not True
    ):
        raise AssertionError("Group grant did not settle")


async def _without_ingest(witness: Witness) -> None:
    """Distinguish a valid observation read from authorization to resume delivery."""
    await witness.check(
        witness.inputs.control, owner=True, reader=False, ingestion=False
    )
    await witness.pages.verify(witness.scenario, None)
    await require_denial(
        witness.scenario.environment.worker_request,
        "runtime",
        witness.handoff.restore(witness.ledger),
    )
    await witness.unchanged()
    print("INGRESS member read confirmed and restore refused", flush=True)


async def _with_ingest(witness: Witness) -> None:
    """Hold only a group-scoped ingestion delegation during the two contrasts."""
    scenario = witness.scenario
    group = f"{TENANT_ID}/default"
    initial = await scenario.spicedb.allowed(
        resource_type="group",
        resource_id=group,
        permission="view",
        user_id=UPLOADER_ID,
    )
    await _without_ingest(witness)
    async with AsyncExitStack() as cleanup:
        if not initial:
            cleanup.push_async_callback(
                scenario.spicedb.delete,
                RelationshipSpec("group", group, "parent", "tenant", TENANT_ID),
            )
        cleanup.push_async_callback(_ingest_grant, scenario, False)
        await _ingest_grant(scenario, True)
        await witness.check(witness.inputs.control, owner=True, reader=False)
        await witness.positive()
        print("INGRESS delegated restore positive", flush=True)
        series = AdmissionSeries()
        await witness.compare(series, outside=True)
        await witness.compare(series, outside=False)
        print("INPUT five distinct admissions and contexts", flush=True)
    if (
        await scenario.spicedb.allowed(
            resource_type="group",
            resource_id=group,
            permission="view",
            user_id=UPLOADER_ID,
        )
        != initial
    ):
        raise AssertionError("Changed group scope")
    await _without_ingest(witness)


@pytest.mark.anyio
async def test_study_dependency() -> None:
    """Check both active and restored releases after a single upstream withdrawal."""
    async with gateway_scenario() as scenario:
        await provision_fixture_administrator(scenario, ADMIN)
        origins: list[StudyOrigin] = []
        handoff, entity, run = await run_adjusted_study(
            scenario, capture_input=origins.append
        )
        (origin,) = origins
        witness = Witness(
            scenario,
            handoff,
            origin,
            entity,
            run,
            await _exact_instance(handoff, entity, run),
            await _inputs(handoff, entity),
            await Pages.capture(scenario, entity, run),
            await read_ledger(handoff, run),
        )
        if not await scenario.spicedb.allowed(
            resource_type="tenant",
            resource_id=TENANT_ID,
            permission="administrator",
            user_id=UPLOADER_ID,
        ):
            raise AssertionError("Missing original fixture administration")
        for key in (witness.inputs.control, witness.inputs.contributor):
            if not await scenario.spicedb.allowed(
                resource_type="gol_resource",
                resource_id=key,
                permission="owner",
                user_id=UPLOADER_ID,
            ):
                raise AssertionError("Missing original input owner")
        witness.handoff.restore(witness.ledger)
        print("INPUT roster 30 plus 6 bound", flush=True)
        admin = RelationshipSpec(
            "tenant", TENANT_ID, "administrator", "user", UPLOADER_ID
        )
        async with AsyncExitStack() as cleanup:
            cleanup.push_async_callback(scenario.spicedb.touch, admin)
            await scenario.spicedb.delete(admin)
            await _with_ingest(witness)
        if not await scenario.spicedb.allowed(
            resource_type="tenant",
            resource_id=TENANT_ID,
            permission="manage",
            user_id=UPLOADER_ID,
        ):
            raise AssertionError("Fixture not restored")
        await witness.positive()
        if await _inputs(handoff, entity) != witness.inputs:
            raise AssertionError("Input scopes changed")
        elapsed = time.monotonic() - origin.dispatch_started
        if not 0 < elapsed < 900:
            raise AssertionError("Unbounded age of authorization")
        print(
            "INGRESS dispatch to final checks ms",
            int(elapsed * 1000),
            flush=True,
        )
        print("INPUT authority and execution restored", flush=True)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [
                __file__,
                "--import-mode=importlib",
                "--capture=no",
                "--tb=short",
                *sys.argv[1:],
            ]
        )
    )
