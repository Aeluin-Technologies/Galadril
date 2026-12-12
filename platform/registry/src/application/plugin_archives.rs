//! Quarantine imports are inert, tenant-scoped commits for operator review.

use crate::application::ports::revision::RevisionStore;
use crate::application::registry::Registry;
use crate::domain::identity::valid_tenant;
use crate::domain::plugin_archive::{
    MAX_ARCHIVE_BYTES, PluginArchiveReceipt, PluginArchiveRecord,
};
use crate::domain::state::TenantState;

pub(crate) const MAX_TENANT_ARCHIVES: usize = 16;

pub(crate) enum ImportError {
    Invalid,
    Capacity,
    Unavailable,
}

impl<S: RevisionStore> Registry<S> {
    pub(crate) async fn import_plugin_archive(
        &self,
        tenant: &str,
        actor: &str,
        payload: Vec<u8>,
    ) -> Result<PluginArchiveReceipt, ImportError> {
        if !valid_tenant(tenant) ||
            actor.trim() != actor ||
            actor.is_empty() ||
            actor.len() > 256 ||
            actor.chars().any(char::is_control) ||
            !(1..=MAX_ARCHIVE_BYTES).contains(&payload.len())
        {
            return Err(ImportError::Invalid);
        }
        let permit = self
            .archive_import_slots
            .clone()
            .try_acquire_owned()
            .map_err(|_| ImportError::Capacity)?;
        let (receipt, payload, _permit) =
            tokio::task::spawn_blocking(move || -> Result<_, ImportError> {
                let receipt = PluginArchiveReceipt::inspect(&payload)
                    .map_err(|_| ImportError::Invalid)?;
                Ok((receipt, payload, permit))
            })
            .await
            .map_err(|_| ImportError::Unavailable)??;

        if !self
            .executable_capabilities
            .permits_archive(tenant, &receipt)
        {
            return Err(ImportError::Invalid);
        }
        self.store
            .ensure_tenant(tenant)
            .await
            .map_err(|_| ImportError::Unavailable)?;
        let snapshot = self
            .store
            .load(tenant, None)
            .await
            .map_err(|_| ImportError::Unavailable)?;
        let mut state = snapshot.state;
        if let Some(existing) = existing_archive(&state, &receipt)? {
            return Ok(existing);
        }
        if state.plugin_archives.len() >= MAX_TENANT_ARCHIVES {
            return Err(ImportError::Capacity);
        }
        state.plugin_archives.insert(
            receipt.sha256.clone(),
            PluginArchiveRecord {
                receipt: receipt.clone(),
                actor: actor.to_owned(),
                compressed_bytes: payload.len(),
                payload,
            },
        );
        let committed = self
            .store
            .commit(
                tenant,
                &snapshot.revision_id,
                &state,
                actor,
                "Quarantine plugin archive for operator review",
            )
            .await;
        if committed.is_err() {
            // A concurrent submission of the same immutable bytes may have
            // won the revision fence. Other conflicts are safe to retry.
            let current = self
                .store
                .load(tenant, None)
                .await
                .map_err(|_| ImportError::Unavailable)?;
            return existing_archive(&current.state, &receipt)?
                .ok_or(ImportError::Unavailable);
        }
        Ok(receipt)
    }
}

fn existing_archive(
    state: &TenantState,
    receipt: &PluginArchiveReceipt,
) -> Result<Option<PluginArchiveReceipt>, ImportError> {
    if state.plugin_archives.values().any(|record| {
        record.receipt.plugin_id == receipt.plugin_id &&
            record.receipt.version == receipt.version &&
            record.receipt.sha256 != receipt.sha256
    }) {
        return Err(ImportError::Invalid);
    }
    Ok(state
        .plugin_archives
        .get(&receipt.sha256)
        .map(|record| record.receipt.clone()))
}
