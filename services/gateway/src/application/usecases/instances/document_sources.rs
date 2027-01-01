//! Revalidate the exact record revisions used to prepare a private document.
//! Source pins never carry a caller-supplied tenant, workspace or authority.

use std::collections::BTreeMap;

use anyhow::{Result, ensure};
use futures::future::try_join_all;
use galadril_registry::domain::frontend::BusinessContext;
use uuid::Uuid;

use super::service::{
    Installation, InstanceService, PROJECTION_BATCH, Session, canonical_id,
};
use crate::application::usecases::pengolo::Principal;

const SOURCE_PAGE: usize = 64;
const MAX_SOURCE_PAGES: usize = 4;

/// An independent root selects the vault namespace. Other source records
/// authorize only their own contributions and can never select a vault.
pub(crate) struct DocumentOrigin {
    root: Uuid,
    pins: Vec<(Uuid, u64)>,
}

impl DocumentOrigin {
    /// Accept the root once in the reviewed set only at the same revision.
    ///
    /// # Errors
    /// Rejects ambiguous identities, zero revisions and oversized sets.
    pub(crate) fn parse(
        root: &str,
        revision: u64,
        sources: Vec<(String, u64)>,
    ) -> Result<Self> {
        ensure!(sources.len() <= SOURCE_PAGE, "Oversized source list");
        let root = canonical_id(root)?;
        let mut pins = BTreeMap::new();
        for (id, version) in sources {
            ensure!(
                version > 0 &&
                    pins.insert(canonical_id(&id)?, version).is_none(),
                "Invalid source pin"
            );
        }
        ensure!(
            revision > 0 &&
                pins.insert(root, revision)
                    .is_none_or(|pin| pin == revision) &&
                pins.len() <= SOURCE_PAGE,
            "Inconsistent document sources"
        );
        Ok(Self {
            root,
            pins: pins.into_iter().collect(),
        })
    }

    /// Keep all pages in a single lease. Only the last page may be short.
    ///
    /// # Errors
    /// Rejects missing or extra rows, repeated IDs, noncanonical order,
    /// invalid revisions and a missing or inconsistent vault root.
    pub(crate) fn paged(
        root: &str,
        revision: u64,
        count: usize,
        pages: Vec<Vec<(String, u64)>>,
    ) -> Result<Self> {
        let root = canonical_id(root)?;
        ensure!(
            count > SOURCE_PAGE &&
                count <= SOURCE_PAGE * MAX_SOURCE_PAGES &&
                pages.len() == count.div_ceil(SOURCE_PAGE),
            "Invalid source page count"
        );
        let mut pins = Vec::with_capacity(count);
        let mut anchored = false;
        for page in pages {
            ensure!(
                page.len() == (count - pins.len()).min(SOURCE_PAGE),
                "Invalid source page length"
            );
            for (id, version) in page {
                let key = canonical_id(&id)?;
                ensure!(
                    version > 0 &&
                        pins.last()
                            .is_none_or(|(previous, _)| *previous < key),
                    "Invalid ordered source pin"
                );
                if key == root {
                    anchored = version == revision;
                }
                pins.push((key, version));
            }
        }
        ensure!(anchored, "Missing document anchor");
        Ok(Self { root, pins })
    }

    pub(crate) fn root(&self) -> Uuid {
        self.root
    }
}

impl InstanceService {
    /// Use one live installation and workspace for every reviewed record.
    ///
    /// # Errors
    /// Denies stale or inaccessible records, files, endpoints or releases.
    pub(crate) async fn document_sources(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        origin: &DocumentOrigin,
        installation_id: Uuid,
    ) -> Result<BusinessContext> {
        let session = self.session(actor, installation).await?;
        ensure!(
            session.declaration.documents &&
                session.scope.installation_id ==
                    installation_id.to_string(),
            "Document origin unavailable"
        );
        for batch in origin.pins.chunks(PROJECTION_BATCH) {
            let mut checks = Vec::with_capacity(batch.len());
            for &(id, revision) in batch {
                checks.push(session.document_source(
                    id,
                    revision,
                    id == origin.root,
                ));
            }
            try_join_all(checks).await?;
        }
        session.recheck_release().await?;
        Ok(session.declaration)
    }
}

impl Session<'_> {
    async fn document_source(
        &self,
        id: Uuid,
        revision: u64,
        root: bool,
    ) -> Result<()> {
        let row = self.load(&id.to_string()).await?;
        ensure!(
            row.revision == revision &&
                row.state == "active" &&
                (!root || row.definition.kind == "entity"),
            "Unavailable document source"
        );
        self.check_document_member(&row).await
    }
}
