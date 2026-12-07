//! Publish one overdue timer occurrence under verified GOL authority.

use std::future::Future;

use chrono::{DateTime, Utc};
use serde_json::Value;

use super::{
    CausalScheduler, ScheduleError, ScheduledAuthorization,
    ScheduledOccurrence,
};
use crate::gol::{GolPublicationGate, GolTransferScope};
use crate::ingress_kafka::AcceptedLineage;
use crate::kafka::{BrokerTarget, KafkaPublisher};
use crate::publication::PublicationCatalog;

/// Acquires an existing Gateway-signed, source-bound occurrence authorization.
pub trait ScheduledAdmissionProvider: Sync {
    /// Returns the proof for this exact command ID or a deliberate denial.
    ///
    /// The provider must present fresh authority for this publication, target,
    /// instant, and source. Publication discovery and GOL authorization are
    /// separate. An unavailable authorization service should return an
    /// error to retain the occurrence for bounded replay.
    ///
    /// # Errors
    ///
    /// Reports an unavailable authorization service or invalid response.
    fn admission(
        &self,
        occurrence: &ScheduledOccurrence<'_>,
    ) -> impl Future<
        Output = Result<Option<ScheduledAuthorization>, ScheduleError>,
    > + Send;
}

/// Outcome after polling a causal schedule once.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum ScheduledDispatch {
    /// No occurrence is due at the supplied time.
    Idle,
    /// The authority returned a deliberate denial without publishing.
    Denied,
    /// Both the addressed command and its accepted lineage reached Kafka.
    Published,
}

impl CausalScheduler {
    /// Dispatches at most one due occurrence target.
    ///
    /// The caller owns this future until both protected effects settle.
    /// A confirmed denial advances the occurrence without touching Kafka.
    /// A transient authorization, broker or permit failure retains the
    /// occurrence and delivers the same command identity on a bounded retry.
    /// The retry delays only this publication and block cursor. Retain the
    /// result until settlement and pace shutdown in the owning loop.
    ///
    /// # Errors
    ///
    /// Reports invalid configuration, a provider failure, failed live
    /// Gateway authorization, or an unconfirmed protected Kafka effect.
    pub async fn dispatch_one(
        &mut self,
        now: DateTime<Utc>,
        catalogue: &PublicationCatalog,
        admissions: &impl ScheduledAdmissionProvider,
        gate: &GolPublicationGate,
        publisher: &KafkaPublisher,
    ) -> Result<ScheduledDispatch, ScheduleError> {
        self.dispatch_next(now, async |due| {
            let Some(authority) = admissions.admission(due).await? else {
                return Ok(ScheduledDispatch::Denied);
            };
            publish(due, authority, catalogue, gate, publisher, now).await?;
            Ok(ScheduledDispatch::Published)
        })
        .await
    }
}

async fn publish(
    due: &ScheduledOccurrence<'_>,
    authority: ScheduledAuthorization,
    catalogue: &PublicationCatalog,
    gate: &GolPublicationGate,
    publisher: &KafkaPublisher,
    now: DateTime<Utc>,
) -> Result<(), ScheduleError> {
    let transfer = due
        .route(catalogue)?
        .parameters()
        .get("gol_transfer_symbol_key")
        .and_then(Value::as_str)
        .ok_or(ScheduleError::InvalidAuthorization)?;
    let command = due.command(catalogue, authority)?;
    let identity = due.publication();
    let scope = GolTransferScope::new(
        identity.tenant_id(),
        identity.pipeline_id(),
        identity.revision_id(),
        due.step(),
        command
            .storage_path()
            .ok_or(ScheduleError::InvalidAuthorization)?,
        transfer,
    )?;
    let proof = command
        .lineage()
        .ok_or(ScheduleError::InvalidAuthorization)?;
    let admission = gate
        .authorize_scheduled(scope, proof, due.event_id())
        .await?;

    gate.publish(&admission, None, |_| async {
        publisher
            .publish_scoped(
                identity,
                BrokerTarget::Command(command.resource_class()),
                due.event_id(),
                due.correlation_id(),
                &command,
            )
            .await
    })
    .await?;
    let accepted = AcceptedLineage::new(&command, now);
    gate.publish(&admission, None, |_| async {
        publisher
            .publish_scoped(
                identity,
                BrokerTarget::Lineage,
                accepted.event_id,
                due.correlation_id(),
                &accepted,
            )
            .await
    })
    .await?;

    Ok(())
}
