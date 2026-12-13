//! Recoverable private projection of committed GOL instance revisions.

use std::time::Duration;

use anyhow::{Result, ensure};
use futures::{StreamExt, stream};
use galadril_ontology::archive::instances::{ArchiveScope, InstanceArchive};

use crate::application::ports::instance_archives::{
    ArchiveObjects, ArchiveQueue, ArchiveWork, Outcome,
};

/// No active or readable pointer is stored in the object bucket.
pub(crate) struct ArchiveWorker {
    queue: Box<dyn ArchiveQueue>,
    objects: Box<dyn ArchiveObjects>,
}

impl ArchiveWorker {
    pub(crate) fn new(
        queue: Box<dyn ArchiveQueue>,
        objects: Box<dyn ArchiveObjects>,
    ) -> Self {
        Self { queue, objects }
    }

    /// The Gateway lifecycle owns this future. Dropping it leaves outstanding
    /// leases recoverable without a second process or an in-memory queue.
    pub(crate) async fn run(&self) {
        let mut ticks = tokio::time::interval(Duration::from_secs(1));
        ticks.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        loop {
            ticks.tick().await;
            let Ok(tenants) = self.queue.tenants().await else {
                tracing::warn!(
                    event.name = "gol.instance.archive.inventory_failed"
                );
                continue;
            };
            stream::iter(tenants)
                .for_each_concurrent(4, |tenant| async move {
                    let result = tokio::time::timeout(
                        Duration::from_secs(45),
                        self.process(&tenant),
                    )
                    .await;
                    if !matches!(result, Ok(Ok(()))) {
                        tracing::warn!(
                            event.name = "gol.instance.archive.deferred"
                        );
                    }
                })
                .await;
        }
    }

    #[tracing::instrument(skip_all)]
    async fn process(&self, tenant: &str) -> Result<()> {
        let Some(claim) = self.queue.claim(tenant).await? else {
            return Ok(());
        };
        ensure!(claim.scope.tenant_id == tenant, "Mismatched archive claim");
        let outcome = match &claim.work {
            ArchiveWork::Publish(instance) => {
                let scope = ArchiveScope::from(&claim.scope);
                let archive = InstanceArchive::revision(&scope, instance)?;
                self.objects.publish(claim.object, &archive).await?;
                Outcome::Verified(archive.pin())
            },
            ArchiveWork::Remove => {
                self.objects.remove(claim.object).await?;
                Outcome::Removed
            },
        };
        self.queue.finish(&claim, outcome).await?;
        tracing::debug!(event.name = "gol.instance.archive.settled");
        Ok(())
    }
}
