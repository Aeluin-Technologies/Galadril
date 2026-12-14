use anyhow::{Result, ensure};
use galadril_ontology::instance::{Instance, transition};
use sqlx::types::Json;
use sqlx::{Postgres, Transaction};

use crate::application::ports::instances::{
    Conflict, InstanceCommit, InstanceScope,
};

/// The two unique keys serialize duplicate deliveries and competing CAS
/// attempts, even if neither writer could initially see a head. On conflict
/// the next READ COMMITTED statement sees the winning immutable row.
pub(super) async fn append(
    tx: &mut Transaction<'_, Postgres>,
    scope: &InstanceScope,
    command: &InstanceCommit,
) -> Result<bool> {
    let next = &command.instance;
    let previous = command.migrate_from.as_ref().map(Json);
    let insert = sqlx::query(
        "INSERT INTO gol_instance_revisions
            (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id,
             revision,request_id,migrate_from,payload,writer_id,document_import)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12) ON CONFLICT DO NOTHING",
    )
    .bind(&scope.tenant_id)
    .bind(&scope.owner_id)
    .bind(&scope.workspace_id)
    .bind(&scope.capability_id)
    .bind(&scope.installation_id)
    .bind(&next.instance_id)
    .bind(i64::try_from(next.revision)?)
    .bind(&command.request_id)
    .bind(previous)
    .bind(Json(next))
    .bind(&command.writer_id)
    .bind(command.document_import.as_ref().map(Json))
    .execute(&mut **tx)
    .await?;

    if insert.rows_affected() == 1 {
        return Ok(true);
    }
    let identical: bool = sqlx::query_scalar(
        "SELECT EXISTS(SELECT FROM gol_instance_revisions WHERE request_id=$1
            AND migrate_from IS NOT DISTINCT FROM $2 AND payload=$3
            AND COALESCE(writer_id,owner_id)=$4 AND document_import IS NOT DISTINCT FROM $5)",
    )
    .bind(&command.request_id)
    .bind(previous)
    .bind(Json(next))
    .bind(&command.writer_id)
    .bind(command.document_import.as_ref().map(Json))
    .fetch_one(&mut **tx)
    .await?;
    ensure!(identical, Conflict);
    Ok(false)
}

pub(super) type Head = (Json<Instance>, Option<String>);

pub(super) async fn lock_head(
    tx: &mut Transaction<'_, Postgres>,
    instance_id: &str,
) -> Result<Option<Head>> {
    // A concurrent writer may finish while we wait for this lock. Read the
    // corresponding immutable revision in a fresh READ COMMITTED snapshot.
    let head: Option<(i64, Option<String>)> = sqlx::query_as(
        "SELECT revision, business_key FROM gol_instance_heads
         WHERE instance_id=$1 FOR UPDATE",
    )
    .bind(instance_id)
    .fetch_optional(&mut **tx)
    .await?;
    let Some((revision, key)) = head else {
        return Ok(None);
    };
    let row = sqlx::query_scalar(
        "SELECT payload FROM gol_instance_revisions WHERE instance_id=$1 AND revision=$2",
    )
    .bind(instance_id)
    .bind(revision)
    .fetch_one(&mut **tx)
    .await?;
    Ok(Some((row, key)))
}

pub(super) async fn advance(
    tx: &mut Transaction<'_, Postgres>,
    scope: &InstanceScope,
    command: &InstanceCommit,
    prior: Option<&Head>,
) -> Result<()> {
    let next = &command.instance;
    let previous = prior.map(|(Json(instance), _)| instance);
    transition(previous, next, command.migrate_from.is_some())
        .map_err(|_| Conflict)?;
    if let Some(pin) = &command.migrate_from {
        ensure!(previous.is_some_and(|p| p.definition == *pin), Conflict);
    } else if let Some((_, key)) = prior {
        ensure!(key == &command.validated.business_key, Conflict);
    }

    let updated = sqlx::query(
        "INSERT INTO gol_instance_heads AS h
            (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id,
             revision,ontology_id,symbol,business_key,active)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
         ON CONFLICT (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id)
         DO UPDATE SET revision=EXCLUDED.revision, business_key=EXCLUDED.business_key,
                       active=EXCLUDED.active
         WHERE h.revision=EXCLUDED.revision-1",
    )
    .bind(&scope.tenant_id)
    .bind(&scope.owner_id)
    .bind(&scope.workspace_id)
    .bind(&scope.capability_id)
    .bind(&scope.installation_id)
    .bind(&next.instance_id)
    .bind(i64::try_from(next.revision)?)
    .bind(&next.definition.ontology_id)
    .bind(&next.definition.symbol)
    .bind(&command.validated.business_key)
    .bind(next.state == "active")
    .execute(&mut **tx)
    .await
    .map_err(|error| {
        if error.as_database_error().is_some_and(|db| db.is_unique_violation()) {
            anyhow::Error::new(Conflict)
        } else {
            error.into()
        }
    })?;
    ensure!(updated.rows_affected() == 1, Conflict);
    Ok(())
}
