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
        let command = session.prepare(replacement).await?;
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
    async fn prepare(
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
        self.endpoints(&instance, &validated, InstanceOperation::Read)
            .await?;
        Ok(InstanceCommit {
            instance,
            request_id: replacement.request_id,
            validated,
            migrate_from: replacement.migrate_from,
        })
    }

    async fn check_previous(
        &self,
        command: &InstanceCommit,
        prior: Option<&Instance>,
    ) -> Result<()> {
        let next = &command.instance;
        // An expired attachment must be removable. Recheck the locked record
        // without opening its old documents. All surviving links are verified
        // on the proposed revision before commit.
        // A replay of an already accepted replacement cannot overwrite the
        // current head. The store verifies exact command equality on replay.
        if let Some(previous) = prior {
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
        self.session.check_previous(self.command, prior).await?;
        let next = &self.command.instance;
        let validated =
            self.session.admit(next, InstanceOperation::Write).await?;
        ensure!(validated == self.command.validated, "Definition changed");
        self.session
            .endpoints(next, &validated, InstanceOperation::Read)
            .await?;
        self.session.admit(next, InstanceOperation::Read).await?;
        self.session.recheck_release().await
    }
}
