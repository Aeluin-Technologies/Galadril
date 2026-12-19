//! Storage contract for immutable tenant revisions and optimistic commits.

use anyhow::{Context, Result, ensure};
use async_trait::async_trait;

use crate::domain::gol::{GolFile, validate_files};
use crate::domain::state::TenantState;

#[derive(Debug)]
/// Tenant state reconstructed from one immutable revision.
pub struct Snapshot {
    /// Opaque immutable tenant revision ID.
    pub revision_id: String,
    /// Deserialized tenant artifact at the commit.
    pub state: TenantState,
}

impl Snapshot {
    /// Resolve a newly saved profile's commit once. The ID is only available
    /// after persistence, so later non-model writes must retain this marker.
    ///
    /// # Errors
    /// Rejects inconsistent or malformed historical model references.
    pub fn loaded(
        revision_id: String,
        mut state: TenantState,
    ) -> Result<Self> {
        if state.model_profile.is_some() {
            let origin = state
                .model_profile_revision
                .get_or_insert_with(|| revision_id.clone());
            ensure!(
                crate::domain::identity::valid_revision(origin),
                "Invalid model profile origin"
            );
        } else {
            ensure!(
                state.model_profile_revision.is_none(),
                "Orphan model profile revision"
            );
        }
        Ok(Self { revision_id, state })
    }
}

#[derive(Debug)]
/// Minimal tenant projection that never exposes repositories or object paths.
pub struct TenantSnapshot {
    /// Immutable current branch head.
    pub revision_id: String,
}

#[derive(Debug)]
/// Bounded discovery projection without repository or object locations.
pub struct TenantPage {
    /// Initialized tenant identities suitable for runtime artifact reads.
    pub tenant_ids: Vec<String>,
    /// Opaque cursor that does not expose repository or object locations.
    pub next_page_token: Option<String>,
}

pub(crate) fn validate_discovery_page(
    limit: u32,
    token: Option<&str>,
) -> Result<()> {
    ensure!((1..=100).contains(&limit), "invalid tenant discovery limit");
    ensure!(
        token.is_none_or(|value| !value.is_empty() &&
            value.len() <= 4096 &&
            value.bytes().all(|byte| byte.is_ascii_graphic())),
        "invalid tenant discovery cursor"
    );
    Ok(())
}

#[async_trait]
/// Versioned tenant storage and compare-and-swap contract.
pub trait RevisionStore: Send + Sync {
    /// Detect the platform namespace without initializing it.
    ///
    /// # Errors
    /// Returns storage errors separately from an absent profile.
    async fn has_platform_models(&self) -> Result<bool> {
        Ok(false)
    }

    /// Read the operator-owned namespace outside tenant discovery.
    ///
    /// # Errors
    /// Fails if this store has no platform support or the snapshot is absent.
    async fn platform_models(
        &self,
        _revision: Option<&str>,
    ) -> Result<Snapshot> {
        anyhow::bail!("Platform models unavailable")
    }

    /// Idempotently open the operator namespace for its first write.
    ///
    /// # Errors
    /// Fails if provisioning is unsupported or unavailable.
    async fn ensure_platform_models(&self) -> Result<()> {
        anyhow::bail!("Platform models unavailable")
    }

    /// Compare and swap the operator configuration independently of tenants.
    ///
    /// # Errors
    /// Rejects missing support, stale revisions and unsuccessful commits.
    async fn commit_platform_models(
        &self,
        _expected: &str,
        _state: &TenantState,
        _author: &str,
    ) -> Result<String> {
        anyhow::bail!("Platform models unavailable")
    }

    /// Enumerates initialized tenants within this Registry's storage
    /// namespace.
    ///
    /// # Errors
    ///
    /// Returns an error if the cursor is invalid or discovery is unavailable.
    async fn list_tenants(
        &self,
        limit: u32,
        page_token: Option<&str>,
    ) -> Result<TenantPage>;

    /// Verifies that the tenant has been initialized.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant identity is invalid or lookup fails.
    async fn tenant_exists(&self, tenant_id: &str) -> Result<bool>;

    /// Idempotently initializes the tenant and its revision history.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant identity is invalid or initialization
    /// fails.
    async fn ensure_tenant(&self, tenant_id: &str) -> Result<TenantSnapshot>;

    /// Irreversibly removes the tenant and its persisted revision history.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant identity is invalid or erasure fails.
    async fn delete_tenant(&self, tenant_id: &str) -> Result<()>;

    /// Loads catalog metadata at an immutable revision without opening `.gol`
    /// objects. An absent revision selects the current head.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant or selected revision cannot be loaded.
    async fn load(
        &self,
        tenant_id: &str,
        revision_id: Option<&str>,
    ) -> Result<Snapshot>;

    /// Opens the matching source record at one immutable tenant revision.
    /// Callers must admit disclosure for the package before opening it.
    ///
    /// # Errors
    /// Returns an error when the revision or package is unavailable, the
    /// record is fenced for deletion, or its source fails validation.
    async fn load_gol_sources(
        &self,
        tenant_id: &str,
        revision_id: &str,
        ontology_id: &str,
    ) -> Result<Vec<GolFile>> {
        let mut snapshot = self.load(tenant_id, Some(revision_id)).await?;
        let record = snapshot
            .state
            .ontologies
            .remove(ontology_id)
            .filter(|record| {
                record.ontology_id == ontology_id &&
                    record.deletion_base.is_none()
            })
            .context("ontology unavailable")?;
        validate_files(&record.files)?;
        Ok(record.files)
    }

    /// Atomically commits validated state when the expected head still
    /// matches.
    ///
    /// # Errors
    ///
    /// Returns an error if the expected revision is stale or the write fails.
    async fn commit(
        &self,
        tenant_id: &str,
        expected_revision_id: &str,
        state: &TenantState,
        author: &str,
        message: &str,
    ) -> Result<String>;
}
