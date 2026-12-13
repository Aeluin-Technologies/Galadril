//! Recheck the actor and every dependency while the store holds the CAS lock.

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::Instance;

use super::Conflict;
use super::service::{
    Installation, InstanceService, Replacement, Session, canonical_id,
};
use crate::application::ports::instances::{CommitGuard, InstanceCommit};
use crate::application::usecases::gol::instances::InstanceOperation;
use crate::application::usecases::pengolo::Principal;

impl InstanceService {
    pub(crate) async fn commit(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        replacement: Replacement,
    ) -> Result<Instance> {
        let session = self.session(actor, installation).await?;
        ensure!(
            replacement.document_import.is_none() ||
                replacement.migrate_from.is_none(),
            "Incompatible operations"
        );
        let command = session.prepare(replacement).await?;
        session
            .endpoints(
                &command.instance,
                &command.validated,
                InstanceOperation::Read,
                &[],
            )
            .await?;
        let guard = WriteGuard {
            session: &session,
            command: &command,
        };
        let saved =
            self.store.commit(&session.scope, &command, &guard).await?;
        ensure!(saved == command.instance, "Unexpected revision");
        session
            .read_checked(&saved, InstanceOperation::Read)
            .await?;
        session.recheck_release().await?;
        Ok(saved)
    }
}

impl Session<'_> {
    pub(super) async fn prepare(
        &self,
        replacement: Replacement,
    ) -> Result<InstanceCommit> {
        canonical_id(&replacement.request_id)?;
        canonical_id(&replacement.instance_id)?;
        let instance = Instance {
            tenant_id: self.scope.tenant_id.clone(),
            actor_id: self.scope.owner_id.clone(),
            installation_id: self.scope.installation_id.clone(),
            workspace_id: self.scope.workspace_id.clone(),
            instance_id: replacement.instance_id,
            revision: replacement
                .expected_revision
                .checked_add(1)
                .context("Revision overflow")?,
            definition: replacement.definition,
            state: replacement.state,
            body: replacement.body,
        };
        let validated =
            self.admit(&instance, InstanceOperation::Write).await?;
        let document_import =
            if let Some(selection) = replacement.document_import {
                let installation_id =
                    self.check_import(&selection, &instance).await?;
                Some(crate::application::ports::instances::ImportReceipt {
                    selection,
                    installation_id,
                })
            } else {
                None
            };
        Ok(InstanceCommit {
            writer_id: self.actor.user.into(),
            instance,
            request_id: replacement.request_id,
            validated,
            migrate_from: replacement.migrate_from,
            document_import,
        })
    }

    pub(super) async fn check_replacement(
        &self,
        command: &InstanceCommit,
        prior: Option<&Instance>,
        staged: &[InstanceCommit],
    ) -> Result<()> {
        self.check_previous(command, prior).await?;
        let next = &command.instance;
        let validated = self.admit(next, InstanceOperation::Write).await?;
        ensure!(validated == command.validated, "Definition changed");
        self.endpoints(next, &validated, InstanceOperation::Read, staged)
            .await?;
        self.admit(next, InstanceOperation::Read).await?;
        self.recheck_release().await
    }

    async fn check_previous(
        &self,
        command: &InstanceCommit,
        prior: Option<&Instance>,
    ) -> Result<()> {
        let next = &command.instance;
        // The sole personal owner can remove expired files. Project changes
        // additionally require authority over the previous attachments.
        // A replay of an already accepted replacement cannot overwrite the
        // current head. The store verifies exact command equality on replay.
        if let Some(previous) = prior {
            // A project editor must not detach another writer's private
            // evidence by submitting a blind replacement.
            if self.scope.owner_id != self.actor.user {
                for id in &previous.body.documents {
                    self.document(id).await?;
                }
            }
            if previous.revision >= next.revision {
                self.admit_record(previous, InstanceOperation::Read).await?;
            } else if let Some(pin) = &command.migrate_from {
                ensure!(
                    &previous.definition == pin &&
                        next.definition.sha256 != pin.sha256,
                    Conflict
                );
                self.admit_record(previous, InstanceOperation::MigrateFrom)
                    .await?;
            } else {
                self.admit_record(previous, InstanceOperation::Write)
                    .await?;
            }
        }
        Ok(())
    }
}

struct WriteGuard<'a> {
    session: &'a Session<'a>,
    command: &'a InstanceCommit,
}

#[async_trait::async_trait]
impl CommitGuard for WriteGuard<'_> {
    async fn recheck(&self, prior: Option<&Instance>) -> Result<()> {
        if let Some(source) = &self.command.document_import {
            let installation = self
                .session
                .check_import(&source.selection, &self.command.instance)
                .await?;
            ensure!(
                installation == source.installation_id,
                "Source installation changed"
            );
        }
        self.session
            .check_replacement(self.command, prior, &[])
            .await
    }
}
