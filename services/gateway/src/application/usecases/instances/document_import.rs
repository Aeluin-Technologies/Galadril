//! An explicit transfer reuses a Library identifier. No source body or
//! authority is copied into the destination record.

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::Instance;

use super::service::{Installation, Session};
use crate::application::ports::instances::DocumentImport;
use crate::application::usecases::gol::instances::InstanceOperation;

impl Session<'_> {
    /// Admit before taking database locks and recheck under the destination
    /// and source head locks, including on replay.
    pub(super) async fn check_import(
        &self,
        source: &DocumentImport,
        target: &Instance,
    ) -> Result<String> {
        let [document] = target.body.documents.as_slice() else {
            anyhow::bail!("Expected a single document")
        };
        ensure!(
            target.revision == 1 &&
                target.state == "active" &&
                target.definition.kind == "entity" &&
                source.definition.kind == "entity" &&
                source.capability_id != self.installation.capability_id,
            "Undeclared document transfer"
        );
        let rule = self
            .declaration
            .document_imports
            .iter()
            .find(|rule| {
                rule.capability_id == source.capability_id &&
                    rule.version == source.version &&
                    rule.symbol == source.definition.symbol &&
                    rule.target == target.definition.symbol
            })
            .context("Undeclared document transfer")?;
        let installation = Installation {
            capability_id: source.capability_id.clone(),
            version: source.version.clone(),
            revision: source.revision.clone(),
            workspace_id: self.installation.workspace_id.clone(),
        };
        let session = self.service.session(self.actor, &installation).await?;
        let row = session.load(&source.instance_id).await?;
        ensure!(
            row.installation_id != target.installation_id &&
                row.state == "active" &&
                row.definition == source.definition &&
                row.revision == source.expected_revision,
            "Source unavailable"
        );
        session
            .read_checked(&row, InstanceOperation::DocumentImport)
            .await?;
        ensure!(
            row.body.documents.contains(document) &&
                session.load(&source.instance_id).await? == row,
            "Document source changed"
        );
        if let Some(field) = &rule.source_digest_field {
            let checksum = session
                .document_checksum(document)
                .await?
                .context("Missing Library checksum")?;
            let digest = sha2::digest::Output::<sha2::Sha256>::from(checksum);
            ensure!(
                row.body.assertions.iter().any(|assertion| {
                    assertion.field == *field &&
                        assertion.document == *document
                }) && row
                    .body
                    .fields
                    .get(field)
                    .and_then(serde_json::Value::as_str)
                    .is_some_and(|value| value == format!("{digest:x}")),
                "Document evidence unavailable"
            );
        }
        session.recheck_release().await?;
        Ok(row.installation_id)
    }
}
