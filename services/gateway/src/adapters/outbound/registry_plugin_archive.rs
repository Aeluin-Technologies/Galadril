//! Gateway-authenticated Registry quarantine transport.

use std::collections::HashSet;
use std::time::Duration;

use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto::{
    ImportPluginArchiveRequest, ListExecutableCapabilitiesRequest,
    PluginArchiveReceipt as RegistryArchiveReceipt,
};
use tonic::Code;

use crate::application::ports::plugin_archive::{
    MAX_PENDING_ARCHIVES, PluginArchive, PluginArchiveError,
    PluginArchiveQuarantine, PluginArchiveReceipt,
};

const QUARANTINE_TIMEOUT: Duration = Duration::from_secs(30);
const INVENTORY_TIMEOUT: Duration = Duration::from_secs(10);

#[async_trait::async_trait]
impl PluginArchiveQuarantine for RegistryClient {
    async fn pending(
        &self,
        tenant: &str,
    ) -> Result<Vec<PluginArchiveReceipt>, PluginArchiveError> {
        let mut client = self.clone();
        let response = tokio::time::timeout(
            INVENTORY_TIMEOUT,
            client.list_executable_capabilities(
                ListExecutableCapabilitiesRequest {
                    tenant_id: tenant.to_owned(),
                    limit: 1,
                    page_token: None,
                },
            ),
        )
        .await
        .map_err(|_| PluginArchiveError::Unavailable)?
        .map_err(|_| PluginArchiveError::Unavailable)?
        .into_inner();
        pending_receipts(response.pending_archives)
    }

    async fn quarantine(
        &self,
        tenant: &str,
        actor: &str,
        archive: PluginArchive,
    ) -> Result<PluginArchiveReceipt, PluginArchiveError> {
        let digest = archive.sha256();
        let bytes = archive.into_bytes();
        super::inspection::inspect_package(
            crate::application::ports::upload_inspection::InspectionScope {
                tenant,
                actor,
                object: &digest,
            },
            &bytes,
        )
        .await
        .map_err(|_| PluginArchiveError::Invalid)?;
        let mut client = self.clone();
        let response = tokio::time::timeout(
            QUARANTINE_TIMEOUT,
            client.import_plugin_archive(ImportPluginArchiveRequest {
                tenant_id: tenant.to_owned(),
                actor_id: actor.to_owned(),
                archive: bytes,
            }),
        )
        .await
        .map_err(|_| PluginArchiveError::Unavailable)?
        .map_err(|error| match error.code() {
            Code::InvalidArgument => PluginArchiveError::Invalid,
            Code::ResourceExhausted => PluginArchiveError::Quota,
            _ => PluginArchiveError::Unavailable,
        })?
        .into_inner();
        PluginArchiveReceipt::confirm(
            response.plugin_id,
            response.version,
            response.sha256,
            &digest,
        )
    }
}

fn pending_receipts(
    rows: Vec<RegistryArchiveReceipt>,
) -> Result<Vec<PluginArchiveReceipt>, PluginArchiveError> {
    if rows.len() > MAX_PENDING_ARCHIVES {
        return Err(PluginArchiveError::Unavailable);
    }
    let mut digests = HashSet::with_capacity(rows.len());
    rows.into_iter()
        .map(|row| {
            let receipt = PluginArchiveReceipt::from_registry(
                row.plugin_id,
                row.version,
                row.sha256,
            )?;
            if !digests.insert(receipt.sha256.clone()) {
                return Err(PluginArchiveError::Unavailable);
            }
            Ok(receipt)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pending_inventory_rejects_malformed_and_repeated_receipts_and_excludes_file_names()
    -> anyhow::Result<()> {
        let row = || RegistryArchiveReceipt {
            plugin_id: "fixture".into(),
            version: "1.0".into(),
            sha256: "a".repeat(64),
            files: vec!["private-name.json".into()],
        };
        assert!(
            pending_receipts(vec![row(); MAX_PENDING_ARCHIVES + 1]).is_err()
        );
        assert!(pending_receipts(vec![row(), row()]).is_err());
        assert!(
            pending_receipts(vec![RegistryArchiveReceipt {
                sha256: "A".repeat(64),
                ..row()
            }])
            .is_err()
        );
        let public = pending_receipts(vec![row()])
            .map_err(|_| anyhow::anyhow!("valid receipt rejected"))?;
        assert_eq!(
            serde_json::to_value(public)?,
            serde_json::json!([{
                "pluginId": "fixture",
                "version": "1.0",
                "sha256": "a".repeat(64),
            }])
        );
        Ok(())
    }
}
