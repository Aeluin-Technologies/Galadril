//! An immutable in-memory revision store for Registry behavior tests.

use std::collections::BTreeMap;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

use anyhow::{Context, Result, ensure};
use async_trait::async_trait;
use galadril_registry::state::TenantState;
use galadril_registry::storage::{
    RevisionStore, Snapshot, TenantPage, TenantSnapshot,
};

const PLATFORM_MODELS: &str = ".platform-models";

type TenantHistories = BTreeMap<String, Vec<Snapshot>>;

#[derive(Default, Clone)]
pub struct MemoryStore {
    histories: Arc<Mutex<TenantHistories>>,
    pub pinned_reads: Arc<AtomicUsize>,
}

#[async_trait]
impl RevisionStore for MemoryStore {
    async fn has_platform_models(&self) -> Result<bool> {
        self.tenant_exists(PLATFORM_MODELS).await
    }

    async fn platform_models(
        &self,
        revision: Option<&str>,
    ) -> Result<Snapshot> {
        self.load(PLATFORM_MODELS, revision).await
    }

    async fn ensure_platform_models(&self) -> Result<()> {
        self.ensure_tenant(PLATFORM_MODELS).await?;
        Ok(())
    }

    async fn commit_platform_models(
        &self,
        expected: &str,
        state: &TenantState,
        author: &str,
    ) -> Result<String> {
        self.commit(
            PLATFORM_MODELS,
            expected,
            state,
            author,
            "Update platform model profile",
        )
        .await
    }

    async fn list_tenants(
        &self,
        limit: u32,
        page: Option<&str>,
    ) -> Result<TenantPage> {
        let tenants = self
            .histories
            .lock()
            .map_err(|_| anyhow::anyhow!("poisoned test store"))?;
        Ok(TenantPage {
            tenant_ids: tenants
                .keys()
                .filter(|key| key.as_str() != PLATFORM_MODELS)
                .filter(|key| page.is_none_or(|page| key.as_str() > page))
                .take(usize::try_from(limit)?)
                .cloned()
                .collect(),
            next_page_token: None,
        })
    }

    async fn tenant_exists(&self, tenant: &str) -> Result<bool> {
        Ok(self
            .histories
            .lock()
            .map_err(|_| anyhow::anyhow!("poisoned test store"))?
            .contains_key(tenant))
    }

    async fn ensure_tenant(&self, tenant: &str) -> Result<TenantSnapshot> {
        let mut tenants = self
            .histories
            .lock()
            .map_err(|_| anyhow::anyhow!("poisoned test store"))?;
        let snapshots = tenants.entry(tenant.into()).or_default();
        Ok(TenantSnapshot {
            revision_id: snapshots.last().map_or_else(
                || "0".repeat(20),
                |entry| entry.revision_id.clone(),
            ),
        })
    }

    async fn delete_tenant(&self, tenant: &str) -> Result<()> {
        self.histories
            .lock()
            .map_err(|_| anyhow::anyhow!("poisoned test store"))?
            .remove(tenant)
            .context("tenant unavailable")?;
        Ok(())
    }

    async fn load(
        &self,
        tenant: &str,
        revision: Option<&str>,
    ) -> Result<Snapshot> {
        if revision.is_some() {
            self.pinned_reads.fetch_add(1, Ordering::Relaxed);
        }
        let tenants = self
            .histories
            .lock()
            .map_err(|_| anyhow::anyhow!("poisoned test store"))?;
        let snapshots = tenants.get(tenant).context("tenant unavailable")?;
        let selected = if let Some(revision) = revision {
            snapshots
                .iter()
                .find(|entry| entry.revision_id == revision)
                .context("revision unavailable")?
        } else if let Some(snapshot) = snapshots.last() {
            snapshot
        } else {
            return Ok(Snapshot {
                revision_id: "0".repeat(20),
                state: TenantState::default(),
            });
        };
        Snapshot::loaded(selected.revision_id.clone(), selected.state.clone())
    }

    async fn commit(
        &self,
        tenant: &str,
        expected: &str,
        state: &TenantState,
        _author: &str,
        _message: &str,
    ) -> Result<String> {
        let mut tenants = self
            .histories
            .lock()
            .map_err(|_| anyhow::anyhow!("poisoned test store"))?;
        let snapshots =
            tenants.get_mut(tenant).context("tenant unavailable")?;
        ensure!(
            snapshots.last().map_or_else(
                || "0".repeat(20),
                |entry| entry.revision_id.clone()
            ) == expected,
            "registry revision changed"
        );
        let revision = format!("{:020}", snapshots.len() + 1);
        snapshots.push(Snapshot {
            revision_id: revision.clone(),
            state: state.clone(),
        });
        Ok(revision)
    }
}
