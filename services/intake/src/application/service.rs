//! Galadril application logic linking multi-tenant routing, transformation and
//! streaming.

use std::time::{Duration, Instant};

use anyhow::{Context, Result};
use async_trait::async_trait;
use tracing::Instrument as _;

use super::router::PipelineRouter;
use super::{Evidence, prepare_batch};
use crate::domain::models::FileEvent;
use crate::domain::permits::{IngestionPermit, PermitPhase};
use crate::domain::ports::{
    BlobStorage, EventProducer, IngestionServicePort, InvalidRecord,
    RetiredObject,
};

/// Standard event processor wrapping I/O bridges and dynamic tenant routing.
pub struct IngestionService {
    storage: Box<dyn BlobStorage>,
    producer: Box<dyn EventProducer>,
    router: PipelineRouter,
    permits: Box<dyn IngestionPermit>,
}

impl IngestionService {
    /// Create a new [`IngestionService`].
    pub fn new(
        storage: Box<dyn BlobStorage>,
        producer: Box<dyn EventProducer>,
        router: PipelineRouter,
        permits: Box<dyn IngestionPermit>,
    ) -> Self {
        Self {
            storage,
            producer,
            router,
            permits,
        }
    }
}

#[async_trait]
impl IngestionServicePort for IngestionService {
    async fn process(&self, event: FileEvent) -> Result<()> {
        let span = tracing::info_span!(
            "intake.process_object",
            pipeline = "intake",
            step = "validate_and_route",
            trace_id = tracing::field::Empty,
            span_id = tracing::field::Empty,
        );
        self.ingest(event).instrument(span).await
    }
}

impl IngestionService {
    async fn ingest(&self, event: FileEvent) -> Result<()> {
        crate::telemetry::record_current_trace_identifiers();

        let metadata = match self
            .storage
            .object_metadata(&event.bucket, &event.key)
            .await
        {
            Ok(metadata) => metadata,
            Err(error) if error.is::<RetiredObject>() => {
                tracing::info!(
                    event.name = "ingestion.notification.retired",
                    "Confirmed absent object skipped"
                );
                return Ok(());
            },
            Err(error) => {
                return Err(error)
                    .context("Failed to inspect finalized object");
            },
        };
        let evidence = Evidence::bind(event, metadata)?;
        let mut request = evidence.request(PermitPhase::Read)?;
        let Some(pin) = self.permits.authorize(&request).await? else {
            tracing::info!(
                event.name = "ingestion.admission.skipped",
                "No authorized delivery"
            );
            return Ok(());
        };
        let runtime = evidence.runtime(&pin.gol_admission)?;
        let route = self
            .router
            .admitted(
                request.tenant,
                request.object_key,
                request.media_type,
                &pin,
            )
            .await?;
        let records = match prepare_batch(
            self.storage.as_ref(),
            self.producer.as_ref(),
            &evidence,
            &route,
            &runtime,
        )
        .await
        {
            Ok(records) => records,
            Err(error) if error.is::<InvalidRecord>() => {
                request.phase = PermitPhase::Rejected;
                if let Some(receipt) = self.permits.authorize(&request).await?
                {
                    anyhow::ensure!(
                        pin.same_route(&receipt),
                        "Mismatched rejection route"
                    );
                }
                tracing::warn!(
                    event.name = "intake.records.rejected",
                    "Object violates its delivery contract"
                );
                return Ok(());
            },
            Err(error) => return Err(error),
        };
        request.phase = PermitPhase::Publish;
        let mut checked = Instant::now();
        let count = records.len();
        for (ordinal, (observation_id, encoded)) in
            records.into_iter().enumerate()
        {
            if ordinal % 32 == 0 || checked.elapsed() >= Duration::from_secs(1)
            {
                let Some(grant) = self.permits.authorize(&request).await?
                else {
                    tracing::info!(
                        event.name = "ingestion.admission.revoked",
                        "Delivery revoked"
                    );
                    return Ok(());
                };
                anyhow::ensure!(
                    pin.same_route(&grant),
                    "Admitted deployment changed"
                );
                checked = Instant::now();
            }
            let published = self
                .producer
                .deliver(
                    &route.topic,
                    &observation_id,
                    &encoded,
                    &route.identity,
                )
                .await;
            published.with_context(|| {
                format!(
                    "Broker publication failure for pipeline {}",
                    route.identity.execution_identity()
                )
            })?;
        }
        request.phase = PermitPhase::Published;
        if let Some(receipt) = self.permits.authorize(&request).await? {
            anyhow::ensure!(
                pin.same_route(&receipt),
                "Mismatched completion route"
            );
        }
        tracing::info!(
            event.name = "intake.records.published",
            records = count,
            "validated observations published"
        );
        Ok(())
    }
}
