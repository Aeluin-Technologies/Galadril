//! Lock live endpoints before publishing reverse lookup indexes. References
//! never imply permission to read an endpoint or to use it as evidence.

use std::collections::BTreeMap;

use anyhow::{Result, ensure};
use galadril_ontology::instance::{DefinitionPin, InstanceReference};
use sqlx::types::Json;
use sqlx::{Postgres, Transaction};

use crate::application::ports::instances::{InstanceCommit, InstanceScope};

/// The source head is locked by the caller. A concurrent attachment takes
/// a shared lock on that same head before testing its generation and state.
pub(super) async fn replace(
    tx: &mut Transaction<'_, Postgres>,
    scope: &InstanceScope,
    command: &InstanceCommit,
) -> Result<()> {
    let source = &command.instance;
    detach(tx, &source.instance_id).await?;
    if source.state == "retired" ||
        command.migrate_from.as_ref().is_some_and(|pin| {
            pin.module_version != source.definition.module_version
        })
    {
        require_unreferenced(tx, &source.instance_id).await?;
    }
    attach(tx, scope, command).await
}

pub(super) async fn detach(
    tx: &mut Transaction<'_, Postgres>,
    id: &str,
) -> Result<()> {
    sqlx::query("DELETE FROM gol_instance_links WHERE instance_id=$1")
        .bind(id)
        .execute(&mut **tx)
        .await?;
    sqlx::query("DELETE FROM gol_instance_documents WHERE instance_id=$1")
        .bind(id)
        .execute(&mut **tx)
        .await?;
    Ok(())
}

pub(super) async fn require_unreferenced(
    tx: &mut Transaction<'_, Postgres>,
    id: &str,
) -> Result<()> {
    let incoming: bool = sqlx::query_scalar(
        "SELECT EXISTS(SELECT FROM gol_instance_links WHERE target_id=$1)",
    )
    .bind(id)
    .fetch_one(&mut **tx)
    .await?;
    ensure!(!incoming, "Instance still referenced");
    Ok(())
}

pub(super) async fn attach(
    tx: &mut Transaction<'_, Postgres>,
    scope: &InstanceScope,
    command: &InstanceCommit,
) -> Result<()> {
    let source = &command.instance;
    if source.state == "active" {
        if !command.validated.references.is_empty() {
            attach_instances(tx, scope, command).await?;
        }
        if !source.body.documents.is_empty() {
            attach_documents(tx, scope, command).await?;
        }
    }
    Ok(())
}

fn matches(
    source: &DefinitionPin,
    reference: &InstanceReference,
    target: &DefinitionPin,
) -> bool {
    target.kind == "entity" &&
        target.generation == source.generation &&
        target.sha256 == source.sha256 &&
        target.source_revision == source.source_revision &&
        target
            .target()
            .is_ok_and(|symbol| symbol == reference.target)
}

async fn attach_instances(
    tx: &mut Transaction<'_, Postgres>,
    scope: &InstanceScope,
    command: &InstanceCommit,
) -> Result<()> {
    let source = &command.instance;
    let refs = &command.validated.references;
    let ids = refs
        .iter()
        .map(|r| r.instance_id.as_str())
        .collect::<Vec<_>>();
    let targets: Vec<(String, Json<DefinitionPin>)> = sqlx::query_as(
        "SELECT instance_id,payload->'definition'
         FROM gol_instance_heads h JOIN gol_instance_revisions
         USING (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id,revision)
         WHERE h.active AND h.instance_id=ANY($1) ORDER BY h.instance_id FOR SHARE OF h",
    )
    .bind(&ids)
    .fetch_all(&mut **tx)
    .await?;
    let by_id: BTreeMap<_, _> = targets.into_iter().collect();
    ensure!(
        refs.iter().all(|r| by_id
            .get(&r.instance_id)
            .is_some_and(|Json(pin)| matches(&source.definition, r, pin))),
        "Invalid instance reference"
    );
    sqlx::query(
        "INSERT INTO gol_instance_links
          (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id,target_id)
         SELECT DISTINCT $1::text,$2::text,$3::text,$4::text,$5::text,$6::text,unnest($7::text[])",
    )
    .bind(&scope.tenant_id)
    .bind(&scope.owner_id)
    .bind(&scope.workspace_id)
    .bind(&scope.capability_id)
    .bind(&scope.installation_id)
    .bind(&source.instance_id)
    .bind(ids)
    .execute(&mut **tx)
    .await?;
    Ok(())
}

async fn attach_documents(
    tx: &mut Transaction<'_, Postgres>,
    scope: &InstanceScope,
    command: &InstanceCommit,
) -> Result<()> {
    let source = &command.instance;
    let documents = &source.body.documents;
    let attached = sqlx::query(
        "INSERT INTO gol_instance_documents
          (tenant_id,owner_id,workspace_id,capability_id,installation_id,instance_id,document_id)
         SELECT $1,$2,$3,$4,$5,$6,id FROM pengolo_records
         WHERE tenant_id=$1 AND kind='file' AND id=ANY($7)
           AND (($8 AND project_id=replace($3,'-',''))
                OR (NOT $8 AND owner_id=$2
                    AND (project_id IS NULL OR project_id=replace($3,'-',''))))
           AND expires_at > (extract(epoch FROM statement_timestamp())*1000)::bigint
           AND data->>'status'='ready' AND data->>'temporarySession' IS NULL
           AND data->>'compilerConfidential' IS DISTINCT FROM 'true'
         ORDER BY id FOR SHARE",
    )
    .bind(&scope.tenant_id)
    .bind(&scope.owner_id)
    .bind(&scope.workspace_id)
    .bind(&scope.capability_id)
    .bind(&scope.installation_id)
    .bind(&source.instance_id)
    .bind(documents)
    .bind(scope.owner_id.strip_prefix("project:") == Some(scope.workspace_id.as_str()))
    .execute(&mut **tx)
    .await?;
    ensure!(
        attached.rows_affected() == u64::try_from(documents.len())?,
        "Invalid document"
    );
    Ok(())
}
