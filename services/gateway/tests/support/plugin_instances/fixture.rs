use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, OnceLock};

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
use crate::application::usecases::gol::instances::{
    InstanceOperation, Question,
};
use crate::application::usecases::pengolo::{
    Principal, UnavailableAttachment,
};

pub(super) struct Inventory {
    rows: Vec<Instance>,
    reading: AtomicUsize,
    pub(super) concurrent_reads: AtomicUsize,
    pub(super) admissions: AtomicUsize,
    documents_in_flight: AtomicUsize,
    pub(super) document_peak: AtomicUsize,
    pub(super) document_reads: AtomicUsize,
    pub(super) deny_document_at: AtomicUsize,
    pub(super) change_on_reload: OnceLock<String>,
    observed: AtomicBool,
    pub(super) revoked: AtomicBool,
    pub(super) revoked_read: OnceLock<String>,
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
        let n = self.reading.fetch_add(1, Ordering::SeqCst) + 1;
        self.concurrent_reads.fetch_max(n, Ordering::SeqCst);
        tokio::task::yield_now().await;
        self.reading.fetch_sub(1, Ordering::SeqCst);
        let mut item =
            self.rows.iter().find(|row| row.instance_id == id).cloned();
        if self
            .change_on_reload
            .get()
            .is_some_and(|target| target == id) &&
            self.observed.swap(true, Ordering::SeqCst) &&
            let Some(row) = &mut item
        {
            row.revision += 1;
        }
        Ok(item)
    }

    async fn revisions(
        &self,
        _: &InstanceScope,
        id: &str,
        first: u64,
        last: u64,
    ) -> Result<Vec<Instance>> {
        Ok(self
            .rows
            .iter()
            .filter(|row| {
                row.instance_id == id && (first..=last).contains(&row.revision)
            })
            .cloned()
            .collect())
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
                    .instance_id
                    .as_ref()
                    .is_none_or(|id| id == &row.instance_id)
            })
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

    async fn migrate(
        &self,
        _: &InstanceScope,
        commands: &[InstanceCommit],
        guard: &dyn CommitGuard,
    ) -> Result<()> {
        if self.expire_at_commit.load(Ordering::SeqCst) {
            self.revoked.store(true, Ordering::SeqCst);
        }
        for command in commands {
            let previous = self
                .rows
                .iter()
                .find(|row| row.instance_id == command.instance.instance_id);
            guard.recheck(previous).await?;
        }
        self.committed.store(true, Ordering::SeqCst);
        Ok(())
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
    async fn knowledge(
        &self,
        _: &Principal<'_>,
        _: &Installation,
        _: &InstanceScope,
        _: &dyn InstanceStore,
        row: &Instance,
        _: &Question,
    ) -> Result<Value> {
        ensure!(
            self.inventory.revoked_read.get() != Some(&row.instance_id),
            "Denied"
        );
        Ok(Value::String("authorized".into()))
    }

    async fn reserve(
        &self,
        _: &Principal<'_>,
        _: &InstanceScope,
        _: &DefinitionPin,
    ) -> Result<Uuid> {
        anyhow::bail!("No authoring permission")
    }

    async fn project_access(&self, _: &Principal<'_>, _: Uuid) -> Result<()> {
        anyhow::bail!("No project grant")
    }

    async fn release(
        &self,
        _: &Principal<'_>,
        selection: &Installation,
    ) -> Result<(
        BusinessContext,
        Uuid,
        Option<galadril_ontology::archive::remote::Generation>,
    )> {
        ensure!(!self.inventory.revoked.load(Ordering::SeqCst), "Revoked");
        Ok((
            BusinessContext {
                version: 1,
                ontology_id: "test.inventory".into(),
                roots: vec!["Item".into()],
                relations: vec!["Link".into()],
                documents: true,
                model_questions: Vec::new(),
                model_fields: std::collections::BTreeMap::from([(
                    "Item".into(),
                    vec!["title".into()],
                )]),
                document_imports: vec![
                    galadril_registry::domain::frontend::DocumentImportRule {
                        capability_id: "input.collect".into(),
                        version: "1.0.0".into(),
                        symbol: "Item".into(),
                        target: "Item".into(),
                        source_digest_field: Some("sha256".into()),
                    },
                ],
                max_nodes: self.max_nodes,
                vault: vec![],
            },
            Uuid::parse_str(&selection.revision)?,
            None,
        ))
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
        self.inventory.admissions.fetch_add(1, Ordering::SeqCst);
        ensure!(
            operation != InstanceOperation::Read ||
                self.inventory.revoked_read.get() != Some(&row.instance_id),
            "Source read revoked"
        );
        ensure!(
            !matches!(
                operation,
                InstanceOperation::Model | InstanceOperation::DocumentImport
            ) || self.deny_model.as_ref() != Some(&row.instance_id),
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
        _: crate::domain::instance_workspace::Workspace,
        id: &str,
    ) -> Result<Option<[u8; 32]>> {
        let store = &self.inventory;
        let visit = store.document_reads.fetch_add(1, Ordering::SeqCst) + 1;
        let number =
            store.documents_in_flight.fetch_add(1, Ordering::SeqCst) + 1;
        store.document_peak.fetch_max(number, Ordering::SeqCst);
        tokio::task::yield_now().await;
        store.documents_in_flight.fetch_sub(1, Ordering::SeqCst);
        ensure!(
            visit != store.deny_document_at.load(Ordering::SeqCst),
            UnavailableAttachment
        );
        ensure!(id != "d".repeat(32), UnavailableAttachment);
        Ok((id == "a".repeat(32)).then_some([0xab; 32]))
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
        reading: AtomicUsize::new(0),
        concurrent_reads: AtomicUsize::new(0),
        admissions: AtomicUsize::new(0),
        documents_in_flight: AtomicUsize::new(0),
        document_peak: AtomicUsize::new(0),
        document_reads: AtomicUsize::new(0),
        deny_document_at: AtomicUsize::new(0),
        change_on_reload: OnceLock::new(),
        observed: AtomicBool::new(false),
        revoked: AtomicBool::new(false),
        revoked_read: OnceLock::new(),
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
