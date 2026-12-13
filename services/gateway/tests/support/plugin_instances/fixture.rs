use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use anyhow::{Result, ensure};
use galadril_ontology::instance::{
    DefinitionPin, Instance, InstanceBody, InstanceReference, Validated,
};
use galadril_registry::domain::frontend::BusinessContext;
use serde_json::Value;
use uuid::Uuid;

use super::super::{Authority, Installation, InstanceService};
use crate::application::ports::instances::{
    CommitGuard, InstanceCommit, InstanceQuery, InstanceScope, InstanceStore,
};
use crate::application::usecases::authorization::QueryContext;
use crate::application::usecases::gol::instances::InstanceOperation;
use crate::application::usecases::pengolo::{
    Principal, UnavailableAttachment,
};

pub(super) struct Inventory {
    rows: Vec<Instance>,
    pub(super) revoked: AtomicBool,
    pub(super) expire_at_commit: AtomicBool,
    pub(super) committed: AtomicBool,
}

#[async_trait::async_trait]
impl InstanceStore for Inventory {
    async fn get(
        &self,
        _: &InstanceScope,
        id: &str,
    ) -> Result<Option<Instance>> {
        Ok(self.rows.iter().find(|row| row.instance_id == id).cloned())
    }

    async fn search(
        &self,
        _: &InstanceScope,
        query: &InstanceQuery,
    ) -> Result<Vec<Instance>> {
        ensure!(query.fields.is_empty(), "Filtering before authorization");
        Ok(self
            .rows
            .iter()
            .filter(|row| row.definition.symbol == query.symbol)
            .filter(|row| {
                query
                    .after
                    .as_ref()
                    .is_none_or(|cursor| &row.instance_id > cursor)
            })
            .take(usize::from(query.limit))
            .cloned()
            .collect())
    }

    async fn commit(
        &self,
        _: &InstanceScope,
        command: &InstanceCommit,
        guard: &dyn CommitGuard,
    ) -> Result<Instance> {
        if self.expire_at_commit.load(Ordering::SeqCst) {
            self.revoked.store(true, Ordering::SeqCst);
        }
        let prior = self
            .rows
            .iter()
            .find(|row| row.instance_id == command.instance.instance_id);
        guard.recheck(prior).await?;
        self.committed.store(true, Ordering::SeqCst);
        Ok(command.instance.clone())
    }
}

struct Access {
    inventory: Arc<Inventory>,
    max_nodes: u8,
    deny_model: Option<String>,
}

#[async_trait::async_trait]
impl Authority for Access {
    async fn release(
        &self,
        _: &Principal<'_>,
        _: &Installation,
    ) -> Result<BusinessContext> {
        ensure!(!self.inventory.revoked.load(Ordering::SeqCst), "Revoked");
        Ok(BusinessContext {
            version: 1,
            ontology_id: "test.inventory".into(),
            roots: vec!["Item".into()],
            relations: vec!["Link".into()],
            documents: true,
            max_nodes: self.max_nodes,
            vault: vec![],
        })
    }

    async fn describe(
        &self,
        _: &Principal<'_>,
        _: &str,
        _: &str,
    ) -> Result<(DefinitionPin, Value)> {
        anyhow::bail!("Metadata not requested")
    }

    async fn admit(
        &self,
        _: &Principal<'_>,
        row: &Instance,
        operation: InstanceOperation,
    ) -> Result<Validated> {
        ensure!(
            operation != InstanceOperation::Model ||
                self.deny_model.as_ref() != Some(&row.instance_id),
            "Transfer denied"
        );
        let mut target = row.definition.clone();
        target.symbol = "Item".into();
        target.kind = "entity".into();
        let mut references = Vec::new();
        for (role, ids) in &row.body.roles {
            for id in ids {
                references.push(InstanceReference {
                    member: role.clone(),
                    instance_id: id.clone(),
                    target: target.target()?,
                });
            }
        }
        Ok(Validated {
            business_key: None,
            references,
        })
    }

    async fn document(
        &self,
        _: &Principal<'_>,
        _: &str,
        id: &str,
    ) -> Result<()> {
        ensure!(id != "d".repeat(32), UnavailableAttachment);
        Ok(())
    }
}

pub(super) fn install() -> Installation {
    Installation {
        capability_id: "test.workflow".into(),
        version: "1.0.0".into(),
        revision: Uuid::new_v4().to_string(),
        workspace_id: Uuid::new_v4().to_string(),
    }
}

pub(super) fn item(installation: &Installation) -> Instance {
    Instance {
        instance_id: Uuid::new_v4().to_string(),
        installation_id: installation.revision.clone(),
        workspace_id: installation.workspace_id.clone(),
        tenant_id: "tenant".into(),
        actor_id: "owner".into(),
        state: "active".into(),
        revision: 1,
        body: InstanceBody::default(),
        definition: DefinitionPin {
            ontology_id: "test.inventory".into(),
            module_version: "1.0.0".into(),
            source_revision: "a".repeat(64),
            generation: "b".repeat(32),
            sha256: "c".repeat(64),
            symbol: "Item".into(),
            kind: "entity".into(),
        },
    }
}

pub(super) fn service(
    rows: Vec<Instance>,
    max_nodes: u8,
    deny_model: Option<String>,
) -> (InstanceService, Arc<Inventory>) {
    let store = Arc::new(Inventory {
        rows,
        revoked: AtomicBool::new(false),
        expire_at_commit: AtomicBool::new(false),
        committed: AtomicBool::new(false),
    });
    let authority = Box::new(Access {
        inventory: Arc::clone(&store),
        max_nodes,
        deny_model,
    });
    (
        InstanceService {
            store: Arc::clone(&store) as _,
            authority,
            embeddings: None,
        },
        store,
    )
}

pub(super) fn actor(context: &QueryContext) -> Principal<'_> {
    Principal {
        tenant: "tenant",
        user: "owner",
        context,
    }
}
