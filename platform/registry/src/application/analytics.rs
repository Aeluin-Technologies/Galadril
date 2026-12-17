//! Owner-scoped dashboard revisions. The Gateway admits the actor and every
//! source independently. Stored selectors never grant access to data.

use std::collections::BTreeMap;

use anyhow::{Context, Result, ensure};
use chrono::Utc;
use serde_json::Value;
use uuid::Uuid;

use super::ports::revision::RevisionStore;
use super::registry::Registry;
use crate::domain::analytics::validate_definition;
use crate::domain::identity::{valid_revision, valid_tenant};
use crate::domain::state::AnalyticRecord;

pub(crate) const MAX_DEFINITION_BYTES: usize = 128 * 1024;
const MAX_PAGE_BYTES: usize = 2 * 1024 * 1024;
const MAX_CATALOG_BYTES: usize = 8 * 1024 * 1024;
const UNAVAILABLE: &str = "Analytic artifact unavailable";

pub(crate) struct SaveArtifact<'a> {
    pub(crate) tenant: &'a str,
    pub(crate) actor: &'a str,
    pub(crate) id: &'a str,
    pub(crate) definition: Value,
    pub(crate) shared: bool,
    pub(crate) expected: Option<&'a str>,
}

pub(crate) struct ArtifactPage {
    pub(crate) artifacts: Vec<AnalyticRecord>,
    pub(crate) next: Option<String>,
}

fn check_actor(tenant: &str, actor: &str) -> Result<()> {
    ensure!(
        valid_tenant(tenant) &&
            (1..=256).contains(&actor.len()) &&
            actor.trim() == actor &&
            !actor.chars().any(char::is_control),
        "Invalid analytics scope"
    );
    Ok(())
}

fn check_id(id: &str) -> Result<()> {
    ensure!(
        crate::domain::analytics::name(id),
        "Invalid analytic artifact identifier"
    );
    Ok(())
}

fn checked_size(definition: &Value) -> Result<usize> {
    let size = serde_json::to_vec(definition)?.len();
    ensure!(
        size <= MAX_DEFINITION_BYTES,
        "Analytic definition too large"
    );
    validate_definition(definition)
        .map_err(|_| anyhow::anyhow!("Invalid analytic definition"))?;
    Ok(size)
}

impl<S: RevisionStore> Registry<S> {
    /// Commit a validated definition with owner and artifact revision fencing.
    /// The tenant commit remains the physical compare-and-swap boundary.
    pub(crate) async fn save_artifact(
        &self,
        input: SaveArtifact<'_>,
    ) -> Result<AnalyticRecord> {
        check_actor(input.tenant, input.actor)?;
        check_id(input.id)?;
        checked_size(&input.definition)?;
        let mut snapshot = self.store.load(input.tenant, None).await?;
        let artifacts = &mut snapshot.state.analytic_artifacts;
        let mut history = BTreeMap::new();
        if let Some(record) = artifacts.remove(input.id) {
            ensure!(
                record.owner_id == input.actor &&
                    record.artifact_id == input.id,
                UNAVAILABLE
            );
            ensure!(
                Some(record.revision.as_str()) == input.expected,
                "Analytic revision changed"
            );
            history = record.history;
            ensure!(
                history
                    .insert(record.revision, snapshot.revision_id.clone())
                    .is_none(),
                "Invalid analytic history"
            );
        } else {
            ensure!(input.expected.is_none(), UNAVAILABLE);
            ensure!(artifacts.len() < 1024, "Analytic catalog full");
        }
        let record = AnalyticRecord {
            artifact_id: input.id.to_owned(),
            owner_id: input.actor.to_owned(),
            shared: input.shared,
            definition: input.definition,
            revision: Uuid::new_v4().simple().to_string(),
            previous_revision: input.expected.map(str::to_owned),
            updated_at_ms: Utc::now().timestamp_millis(),
            history,
        };
        artifacts.insert(input.id.to_owned(), record);
        ensure!(
            serde_json::to_vec(artifacts)?.len() <= MAX_CATALOG_BYTES,
            "Analytic catalog full"
        );
        self.store
            .commit(
                input.tenant,
                &snapshot.revision_id,
                &snapshot.state,
                input.actor,
                "Save analytic artifact",
            )
            .await?;
        snapshot
            .state
            .analytic_artifacts
            .remove(input.id)
            .context(UNAVAILABLE)
    }

    /// Check both current and historical visibility. Never interpret a client
    /// revision as a tenant snapshot coordinate.
    pub(crate) async fn artifact(
        &self,
        tenant: &str,
        actor: &str,
        id: &str,
        revision: Option<&str>,
    ) -> Result<AnalyticRecord> {
        check_actor(tenant, actor)?;
        check_id(id)?;
        let current = self
            .store
            .load(tenant, None)
            .await?
            .state
            .analytic_artifacts
            .remove(id)
            .filter(|item| item.artifact_id == id && item.visible_to(actor))
            .context(UNAVAILABLE)?;
        let record = if let Some(version) =
            revision.filter(|version| *version != current.revision)
        {
            let pin = current
                .history
                .get(version)
                .filter(|pin| valid_revision(pin))
                .context(UNAVAILABLE)?;
            let mut snapshot = self.store.load(tenant, Some(pin)).await?;
            ensure!(&snapshot.revision_id == pin, UNAVAILABLE);
            snapshot
                .state
                .analytic_artifacts
                .remove(id)
                .filter(|item| {
                    item.artifact_id == id &&
                        item.revision == version &&
                        item.owner_id == current.owner_id &&
                        item.visible_to(actor)
                })
                .context(UNAVAILABLE)?
        } else {
            current
        };
        checked_size(&record.definition)?;
        Ok(record)
    }

    /// Page in artifact ID order. A cursor names a visible head revision,
    /// since Gateway may still withhold that artifact and its name.
    pub(crate) async fn artifact_page(
        &self,
        tenant: &str,
        actor: &str,
        limit: u32,
        after: Option<&str>,
    ) -> Result<ArtifactPage> {
        check_actor(tenant, actor)?;
        ensure!((1..=100).contains(&limit), "Invalid analytic page limit");
        let limit = usize::try_from(limit)?;
        let snapshot = self.store.load(tenant, None).await?;
        let mut visible = snapshot
            .state
            .analytic_artifacts
            .into_iter()
            .filter(|(_, item)| item.visible_to(actor));
        if let Some(cursor) = after {
            ensure!(
                cursor.len() == 32 &&
                    cursor
                        .bytes()
                        .all(|b| b.is_ascii_hexdigit() &&
                            !b.is_ascii_uppercase()) &&
                    visible.any(|(id, item)| id == item.artifact_id &&
                        item.revision == cursor),
                "Invalid analytic page cursor"
            );
        }
        let mut page = ArtifactPage {
            artifacts: Vec::with_capacity(limit),
            next: None,
        };
        let mut bytes = 0;
        for (id, item) in visible {
            ensure!(id == item.artifact_id, UNAVAILABLE);
            bytes += checked_size(&item.definition)?;
            if page.artifacts.len() == limit || bytes > MAX_PAGE_BYTES {
                page.next = page
                    .artifacts
                    .last()
                    .map(|record| record.revision.clone());
                break;
            }
            page.artifacts.push(item);
        }
        Ok(page)
    }
}
