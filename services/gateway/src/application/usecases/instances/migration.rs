//! Reviewed aggregate migrations stay inside one installation, workspace
//! and new GOL publication. A stale generation is never a read capability.

use std::collections::BTreeSet;

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::Instance;
use serde::Deserialize;

use super::Conflict;
use super::service::{Installation, InstanceService, Replacement, Session};
use crate::application::ports::instances::{CommitGuard, InstanceCommit};
use crate::application::usecases::gol::instances::InstanceOperation;
use crate::application::usecases::pengolo::Principal;

/// Each member has a distinct replay identity and a full reviewed body.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Migration {
    replacements: Vec<Replacement>,
}

impl Migration {
    fn validate(&self, max_nodes: u8) -> Result<()> {
        let first = &self
            .replacements
            .first()
            .context("Empty migration")?
            .definition;
        ensure!(
            self.replacements.len() <= usize::from(max_nodes),
            "Migration too large"
        );
        let mut ids = BTreeSet::new();
        let mut requests = BTreeSet::new();
        for row in &self.replacements {
            ensure!(
                row.expected_revision > 0 &&
                    row.state == "active" &&
                    row.migrate_from.is_some() &&
                    row.document_import.is_none() &&
                    row.definition.generation == first.generation &&
                    row.definition.sha256 == first.sha256 &&
                    row.definition.source_revision == first.source_revision &&
                    row.definition.module_version == first.module_version &&
                    ids.insert(&row.instance_id) &&
                    requests.insert(&row.request_id),
                "Invalid migration group"
            );
        }
        Ok(())
    }
}

impl InstanceService {
    pub(crate) async fn migrate(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        migration: Migration,
    ) -> Result<Vec<Instance>> {
        let session = self.session(actor, installation).await?;
        migration.validate(session.declaration.max_nodes)?;
        let mut commands = Vec::with_capacity(migration.replacements.len());
        for replacement in migration.replacements {
            commands.push(session.prepare(replacement).await?);
        }
        for command in &commands {
            session
                .endpoints(
                    &command.instance,
                    &command.validated,
                    InstanceOperation::Read,
                    &commands,
                )
                .await?;
        }
        let guard = MigrationGuard {
            session: &session,
            commands: &commands,
        };
        self.store
            .migrate(&session.scope, &commands, &guard)
            .await?;

        for command in &commands {
            session
                .read_checked(&command.instance, InstanceOperation::Read)
                .await?;
        }
        session.recheck_release().await?;
        Ok(commands
            .into_iter()
            .map(|command| command.instance)
            .collect())
    }
}

struct MigrationGuard<'a> {
    session: &'a Session<'a>,
    commands: &'a [InstanceCommit],
}

#[async_trait::async_trait]
impl CommitGuard for MigrationGuard<'_> {
    async fn recheck(&self, prior: Option<&Instance>) -> Result<()> {
        let previous = prior.context(Conflict)?;
        let command = self
            .commands
            .iter()
            .find(|candidate| {
                candidate.instance.instance_id == previous.instance_id
            })
            .context(Conflict)?;
        self.session
            .check_replacement(command, prior, self.commands)
            .await
    }
}
