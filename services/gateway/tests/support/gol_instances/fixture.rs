use anyhow::{Result, ensure};
use galadril_ontology::instance::{DefinitionPin, InstanceBody, Validated};
use serde_json::json;
use uuid::Uuid;

use super::super::{
    CommitGuard, Instance, InstanceCommit, InstanceScope, PgInstanceStore,
};

pub(super) struct Guard(pub(super) bool);

pub(super) struct ExpectedPrevious<'a>(pub(super) &'a Instance);

#[async_trait::async_trait]
impl CommitGuard for ExpectedPrevious<'_> {
    async fn recheck(&self, previous: Option<&Instance>) -> Result<()> {
        ensure!(previous == Some(self.0));
        Ok(())
    }
}

#[async_trait::async_trait]
impl CommitGuard for Guard {
    async fn recheck(&self, _previous: Option<&Instance>) -> Result<()> {
        ensure!(self.0, "Authority revoked");
        Ok(())
    }
}

pub(super) fn id() -> String {
    Uuid::new_v4().to_string()
}

pub(super) fn sample_scope() -> InstanceScope {
    InstanceScope {
        tenant_id: "tenant_a".into(),
        owner_id: "alice".into(),
        capability_id: "fixture.inventory".into(),
        workspace_id: id(),
        installation_id: id(),
    }
}

pub(super) fn create(scope: &InstanceScope) -> InstanceCommit {
    InstanceCommit {
        request_id: id(),
        writer_id: scope.owner_id.clone(),
        instance: Instance {
            tenant_id: scope.tenant_id.clone(),
            actor_id: scope.owner_id.clone(),
            workspace_id: scope.workspace_id.clone(),
            installation_id: scope.installation_id.clone(),
            instance_id: id(),
            revision: 1,
            definition: DefinitionPin {
                kind: "entity".into(),
                ontology_id: "fixture.inventory".into(),
                module_version: "1.0.0".into(),
                source_revision: "commit1".into(),
                generation: "a".repeat(32),
                sha256: "b".repeat(64),
                symbol: "Item".into(),
            },
            state: "active".into(),
            body: InstanceBody {
                fields: [("tags".into(), json!(["A", "B"]))].into(),
                ..InstanceBody::default()
            },
        },
        migrate_from: None,
        document_import: None,
        validated: Validated {
            business_key: Some("c".repeat(64)),
            references: Vec::new(),
        },
    }
}

pub(super) fn update(original: &Instance) -> InstanceCommit {
    let mut next = original.clone();
    next.revision += 1;
    InstanceCommit {
        request_id: id(),
        writer_id: original.actor_id.clone(),
        instance: next,
        migrate_from: None,
        document_import: None,
        validated: Validated {
            business_key: Some("c".repeat(64)),
            references: Vec::new(),
        },
    }
}

/// Create an authorized, durable Library file before exercising link
/// permissions.
pub(super) async fn ready_file(
    store: &PgInstanceStore,
    scope: &InstanceScope,
    document: &str,
) -> Result<()> {
    let mut tx = store.database.tenant(&scope.tenant_id).await?;
    sqlx::query(
        "INSERT INTO pengolo_records
        (tenant_id,kind,id,owner_id,expires_at,updated_at,data)
        VALUES ($1,'file',$2,$3,4102444800000,1,'{\"status\":\"ready\"}')",
    )
    .bind(&scope.tenant_id)
    .bind(document)
    .bind(&scope.owner_id)
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    Ok(())
}
