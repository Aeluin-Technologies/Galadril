"""Manual disposable study reader control. No canonical journal promotion."""

import json
import sys
from contextlib import AsyncExitStack
from hashlib import sha256

import psycopg
import pytest
from assertions import require_json_object, require_mapping, require_sequence
from authentication import token_claims
from clients import (
    ONTOLOGY_ID,
    POSTGRES_DSN,
    TENANT_ID,
    UPLOADER_ID,
    RelationshipSpec,
    fetch_probe_rows,
)
from gateway_scenario import gateway_scenario
from reader_contract import require_refusal
from study_checkpoint import Handoff
from study_evidence import STUDY_QUERY, study_definition
from study_trial import require_study_text, run_adjusted_study


@pytest.fixture
def anyio_backend() -> str:
    """Use the production event loop."""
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


@pytest.mark.anyio
async def test_member_loses_read_on_selected_study() -> None:
    """Withdraw one reader edge after its initial owner has relinquished write."""
    async with gateway_scenario() as scenario:
        handoff, entity, run = await run_adjusted_study(scenario)
        key = await _exact_instance(handoff, entity, run)
        source = handoff.source.removeprefix("raw:")
        db = scenario.spicedb
        admin = RelationshipSpec(
            "tenant", TENANT_ID, "administrator", "user", UPLOADER_ID
        )
        owner = RelationshipSpec(
            "gol_resource", key, "owner", "user", UPLOADER_ID
        )
        reader = RelationshipSpec(
            "gol_resource", key, "readers", "user", UPLOADER_ID
        )
        definition = study_definition(entity, run)

        async def allowed(kind: str, resource: str, right: str) -> bool:
            return await db.allowed(
                resource_type=kind,
                resource_id=resource,
                permission=right,
                user_id=UPLOADER_ID,
            )

        async def controls(
            *, administrator: bool, owns: bool, reads: bool
        ) -> None:
            claims = token_claims(scenario.uploader_token)
            if claims.sub != UPLOADER_ID or claims.tenant_id != TENANT_ID:
                raise AssertionError("Reader principal changed")
            for kind, resource, permission, expected in (
                ("tenant", TENANT_ID, "member", True),
                ("tenant", TENANT_ID, "manage", administrator),
                ("raw", source, "view", True),
                ("entity_state", f"{TENANT_ID}/{entity}", "view", True),
                ("gol_resource", _resource("__schema"), "describe", True),
                ("gol_resource", key, "owner", owns),
                ("gol_resource", key, "readers", reads),
                ("gol_resource", key, "write", owns),
                ("gol_resource", key, "read", owns or reads),
                ("gol_resource", key, "transfer", owns or reads),
            ):
                if await allowed(kind, resource, permission) != expected:
                    raise AssertionError(
                        f"Unexpected {kind} {permission} permission"
                    )

        async def view(known: str | None = None) -> dict[str, object]:
            variables = {"definition": definition}
            if known is not None:
                variables["known"] = known
            response = await scenario.gateway.request(
                scenario.uploader_token, STUDY_QUERY, variables
            )
            body = require_json_object(response.content, "study")
            if response.status_code != 200 or "errors" in body:
                raise AssertionError("Authorized study read failed")
            data = require_mapping(body.get("data"), "study data")
            return require_json_object(
                require_study_text(data.get("analyticalSnapshot")), "snapshot"
            )

        await controls(administrator=True, owns=True, reads=False)
        original = await view()
        sources = require_mapping(original["sources"], "sources")
        study = require_mapping(sources["study"], "study")
        rows = require_sequence(study.get("rows"), "rows")
        if (
            not rows
            or study.get("ids") != [entity] * len(rows)
            or not all(
                require_mapping(row, "row").get("run") == run for row in rows
            )
        ):
            raise AssertionError("Wrong study projection")
        known = json.dumps({"study": require_study_text(study.get("snapshot"))})
        delta: dict[str, object] = {
            "snapshot": require_study_text(original.get("snapshot")),
            "sources": {},
        }

        async def verify() -> None:
            for watermark, expected in ((None, original), (known, delta)):
                if json.dumps(
                    await view(watermark), sort_keys=True
                ) != json.dumps(expected, sort_keys=True):
                    raise AssertionError("Study changed during authority probe")

        async with AsyncExitStack() as restore:
            restore.push_async_callback(db.touch, admin)
            await db.delete(admin)
            await controls(administrator=False, owns=True, reads=False)
            await verify()
            print("Study reader member owner verified", flush=True)

            restore.push_async_callback(db.delete, reader)
            await db.touch(reader)
            restore.push_async_callback(db.touch, owner)
            await db.delete(owner)
            await controls(administrator=False, owns=False, reads=True)
            await verify()
            print("Study reader restricted access verified", flush=True)

            await db.delete(reader)
            await controls(administrator=False, owns=False, reads=False)
            for request in (
                {"definition": definition},
                {"definition": definition, "known": known},
            ):
                response = await scenario.gateway.request(
                    scenario.uploader_token, STUDY_QUERY, request
                )
                require_refusal(
                    response.status_code,
                    require_json_object(response.content, "refusal"),
                    readable=await allowed("gol_resource", key, "read"),
                )
            print("Study reader full and known reads refused", flush=True)

            await db.touch(reader)
            await controls(administrator=False, owns=False, reads=True)
            await verify()
            print("Study reader access restored", flush=True)

        await controls(administrator=True, owns=True, reads=False)
        await verify()
        if await _exact_instance(handoff, entity, run) != key:
            raise AssertionError("Study resource changed")
        print("Study reader baseline restored", flush=True)


if __name__ == "__main__":
    raise SystemExit(
        pytest.main(
            [__file__, "--import-mode=importlib", "--capture=no", *sys.argv[1:]]
        )
    )
