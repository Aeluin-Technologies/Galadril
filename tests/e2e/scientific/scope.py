"""Read-only application-role witnesses for tenant-scoped acquisition."""

from collections.abc import Sequence
from uuid import UUID

import psycopg
from clients import POSTGRES_DSN, fetch_probe_rows


def verify_view(
    tenant: str, generation: int, rows: Sequence[tuple[object, ...]]
) -> None:
    """Require one completed lease, one operator budget and one published ticket."""
    expected = (tenant, generation, "ready", True, True, 1, 1)
    if list(rows) != [expected]:
        raise AssertionError(
            "Acquisition visibility, generation or settlement mismatch"
        )


async def check_scope(tenant: str, source: str, generation: int) -> None:
    """Probe the real row policies after both tenants have the same local keys.

    Select by colliding identifiers alone. A tenant predicate here would hide
    precisely the foreign rows the test must detect. Never retrieve capabilities.
    """
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute("SET TRANSACTION READ ONLY")
        await db.execute("SET LOCAL ROLE galadril_app")
        await db.execute(
            "SELECT set_config('app.tenant_id', %s, true)", (tenant,)
        )
        cursor = await db.execute(
            """
            SELECT tenant_id, generation, phase,
                   capability IS NULL AND expires_at IS NULL AND NOT probe,
                   current_user = 'galadril_app' AND row_security_active('acquisition_leases')
                     AND row_security_active('acquisition_budgets')
                     AND row_security_active('ingestion_uploads'),
                   (SELECT count(*) FROM acquisition_budgets
                     WHERE connection_id = 'feed' AND selection_id = 'batch'),
                   (SELECT count(*) FROM ingestion_uploads
                     WHERE ticket->>'issuer' = %s AND ticket->>'state' = 'published')
            FROM acquisition_leases WHERE source_id = %s
            """,
            (f"acquisition:{source}:{generation}", source),
        )
        verify_view(tenant, generation, await fetch_probe_rows(cursor))


def reviewed_prototype(rows: Sequence[tuple[object, ...]]) -> UUID | None:
    """Require a single signed row in the disposable one-observation domain."""
    if not rows:
        return None
    if len(rows) == 1:
        scoped, signed, revision = rows[0]
        if scoped is True and signed is True and isinstance(revision, UUID):
            return revision
    raise AssertionError(
        "Unexpected identity scope, multiplicity or provenance"
    )


async def prototype_revision(tenant: str) -> UUID | None:
    """Read only the revision and binding checks. Never export receipt bytes."""
    async with await psycopg.AsyncConnection.connect(POSTGRES_DSN) as db:
        await db.execute("SET TRANSACTION READ ONLY")
        await db.execute("SET LOCAL ROLE galadril_app")
        await db.execute(
            "SELECT set_config('app.tenant_id', %s, true)", (tenant,)
        )
        cursor = await db.execute(
            """
            SELECT tenant_id = %s AND current_user = 'galadril_app'
                     AND row_security_active('identity_prototypes'),
                   NULLIF(gol_receipt, '') IS NOT NULL
                     AND gol_value->>'entity_id' = entity_id
                     AND gol_value->>'licorne_identity_id' = licorne_identity_id::text
                     AND gol_value->>'observation_key' = observation_key,
                   prototype_revision
            FROM identity_prototypes LIMIT 2
            """,
            (tenant,),
        )
        return reviewed_prototype(await fetch_probe_rows(cursor))
