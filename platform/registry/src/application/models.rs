//! Registry is the sole owner of profile selection and revision fencing.

use anyhow::{Context, Result, ensure};
use uuid::Uuid;

use super::ports::revision::{RevisionStore, Snapshot};
use super::registry::Registry;
use crate::domain::identity::{valid_revision, valid_tenant};
use crate::domain::models::{
    Capability, ModelExecution, ModelPlan, ModelProfile, Origin,
};

#[derive(Debug)]
pub(crate) struct Unconfigured;

impl std::fmt::Display for Unconfigured {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str("Model capability not configured")
    }
}

impl std::error::Error for Unconfigured {}

impl<S: RevisionStore> Registry<S> {
    /// Connect the operator-provisioned artifact store shared with Vision.
    #[must_use]
    pub fn with_model_artifacts(
        mut self,
        store: std::sync::Arc<dyn super::ports::models::ModelArtifacts>,
    ) -> Self {
        self.model_artifacts = Some(store);
        self
    }

    async fn prepare_models(
        &self,
        tenant: Option<&str>,
        profile: &ModelProfile,
    ) -> Result<()> {
        for deployment in profile.artifacts() {
            let store = self
                .model_artifacts
                .as_ref()
                .context("Model artifact storage unavailable")?;
            store.install(tenant, deployment?).await.map_err(|_| {
                anyhow::anyhow!("Model artifact admission failed")
            })?;
        }
        Ok(())
    }

    pub(crate) async fn model_profile(
        &self,
        tenant: Option<&str>,
    ) -> Result<(String, Option<ModelProfile>)> {
        let snapshot = if let Some(id) = tenant {
            ensure!(valid_tenant(id), "Invalid model tenant");
            self.store.load(id, None).await?
        } else if self.store.has_platform_models().await? {
            self.store.platform_models(None).await?
        } else {
            return Ok((String::new(), None));
        };
        let revision =
            if tenant.is_none() && snapshot.state.model_profile.is_none() {
                String::new()
            } else {
                snapshot.revision_id
            };
        Ok((revision, snapshot.state.model_profile))
    }

    /// Replace the operator defaults. Only the initial write omits a head.
    ///
    /// # Errors
    /// Rejects non-private slot overrides, stale writes and unavailable
    /// storage.
    pub async fn put_platform_models(
        &self,
        expected: Option<&str>,
        profile: ModelProfile,
        author: &str,
    ) -> Result<String> {
        ensure!(
            profile.valid_platform_bindings(),
            "Invalid platform model bindings"
        );
        ensure!(
            expected.is_none_or(valid_revision),
            "Invalid model revision"
        );
        if expected.is_none() {
            self.store.ensure_platform_models().await?;
        }
        let mut snapshot = self.store.platform_models(None).await?;
        let current = snapshot
            .state
            .model_profile
            .as_ref()
            .map(|_| snapshot.revision_id.as_str());
        ensure!(current == expected, "Platform model profile changed");
        self.prepare_models(None, &profile).await?;
        snapshot.state.model_profile_revision = None;
        snapshot.state.model_profile = Some(profile);
        self.store
            .commit_platform_models(
                &snapshot.revision_id,
                &snapshot.state,
                author,
            )
            .await
    }

    /// Replace one tenant's entire configuration at its expected head.
    ///
    /// # Errors
    /// Fails for a missing tenant, stale revision or storage failure.
    pub async fn put_tenant_models(
        &self,
        tenant: &str,
        expected: &str,
        profile: ModelProfile,
        author: &str,
    ) -> Result<String> {
        ensure!(
            valid_tenant(tenant) &&
                valid_revision(expected) &&
                profile.valid_tenant_deployments(),
            "Invalid model scope"
        );
        // The adapter's per-file transfer permit ends before the revision
        // commit. Hold the Registry admission across every file and the CAS.
        let _admission = profile
            .has_local_deployments()
            .then(|| self.tenant_artifact_write.try_lock())
            .transpose()
            .context("Tenant artifact storage busy")?;
        let mut snapshot = self.store.load(tenant, None).await?;
        ensure!(snapshot.revision_id == expected, "Model profile changed");
        self.prepare_models(Some(tenant), &profile).await?;
        snapshot.state.model_profile_revision = None;
        snapshot.state.model_profile = Some(profile);
        self.store
            .commit(
                tenant,
                expected,
                &snapshot.state,
                author,
                "Update tenant model profile",
            )
            .await
    }

    /// Resolve once at admission. Only absence can progress to a lower tier.
    ///
    /// # Errors
    /// An unavailable binding, unknown tenant, missing capability or failed
    /// lookup is terminal.
    pub async fn resolve_model(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
    ) -> Result<ModelExecution> {
        Ok(self.model_plan(tenant, capability, slot).await?.execution)
    }

    pub(crate) async fn model_plan(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
    ) -> Result<ModelPlan> {
        ensure!(valid_tenant(tenant), "Invalid model tenant");
        ensure!(crate::domain::models::name(slot), "Invalid model slot");
        let snapshot = self.store.load(tenant, None).await?;
        let id = Uuid::new_v4().to_string();
        if let Some(profile) = snapshot.state.model_profile &&
            let Some(run) = profile.resolve(
                tenant,
                capability,
                slot,
                false,
                snapshot
                    .state
                    .model_profile_revision
                    .as_deref()
                    .unwrap_or(&snapshot.revision_id),
                &id,
            )?
        {
            return Ok(run);
        }
        ensure!(self.store.has_platform_models().await?, Unconfigured);
        let snapshot = self.store.platform_models(None).await?;
        resolve_snapshot(snapshot, tenant, capability, slot, true, &id)
    }

    /// Reconstruct the primary or paired query receipt without executing it.
    /// A snapshot validates configuration only. The Gateway execution ledger
    /// is authoritative for the role actually dispatched under that UUID.
    /// The caller must independently reauthorize actual use and delivery.
    ///
    /// # Errors
    /// Fails for a foreign tenant, missing history or altered receipt.
    pub async fn replay_model(
        &self,
        tenant: &str,
        receipt: &ModelExecution,
    ) -> Result<ModelExecution> {
        ensure!(
            valid_tenant(tenant) &&
                receipt.tenant == tenant &&
                valid_revision(&receipt.profile_revision) &&
                Uuid::try_parse(&receipt.execution_id)?.to_string() ==
                    receipt.execution_id,
            "Invalid model execution"
        );
        let platform = receipt.origin() == Origin::Platform;
        let revision = Some(receipt.profile_revision.as_str());
        let snapshot = if platform {
            ensure!(
                self.store.tenant_exists(tenant).await?,
                "Model tenant unavailable"
            );
            self.store.platform_models(revision).await?
        } else {
            self.store.load(tenant, revision).await?
        };
        let observed = resolve_snapshot(
            snapshot,
            tenant,
            receipt.capability,
            &receipt.slot,
            platform,
            &receipt.execution_id,
        )?;
        if observed.execution == *receipt {
            return Ok(observed.execution);
        }
        observed
            .query
            .map(|route| route.execution)
            .filter(|query| query == receipt)
            .context("Model execution mismatch")
    }
}

fn resolve_snapshot(
    snapshot: Snapshot,
    tenant: &str,
    capability: Capability,
    slot: &str,
    platform: bool,
    id: &str,
) -> Result<ModelPlan> {
    snapshot
        .state
        .model_profile
        .context(Unconfigured)?
        .resolve(
            tenant,
            capability,
            slot,
            platform,
            snapshot
                .state
                .model_profile_revision
                .as_deref()
                .unwrap_or(&snapshot.revision_id),
            id,
        )?
        .context(Unconfigured)
}
