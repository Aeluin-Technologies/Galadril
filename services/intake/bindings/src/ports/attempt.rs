//! Constrain each operation on the binding to the current object and pin.

#[cfg(test)]
mod tests;

use anyhow::{Context, Result, bail, ensure};
use galadril_ingestion_bronze::adapters::spi::kafka::SchemaCodec;
use galadril_ingestion_bronze::adapters::spi::permits::GatewayPermits;
use galadril_ingestion_bronze::application::router::{
    PipelineRouter, ResolvedRoute,
};
use galadril_ingestion_bronze::application::{Evidence, prepare_batch};
use galadril_ingestion_bronze::domain::permits::{
    DeliveryPermit, PermitPhase,
};
use galadril_ingestion_bronze::domain::ports::{BlobStorage, InvalidRecord};

use super::{Batch, Coordinates};
use crate::gol::{Binding, authorize};

pub(super) struct Attempt {
    evidence: Evidence,
    read: Option<(DeliveryPermit, Binding)>,
    stage: Stage,
}

enum Stage {
    Inspected,
    Admitted,
    Resolved(Box<ResolvedRoute>),
    Invalid,
    Prepared(Batch),
}

impl Attempt {
    pub(super) fn new(evidence: Evidence) -> Self {
        Self {
            evidence,
            read: None,
            stage: Stage::Inspected,
        }
    }

    fn expected(&self, phase: PermitPhase) -> Result<Option<&Binding>> {
        match (&self.stage, phase) {
            (Stage::Inspected, PermitPhase::Read) => return Ok(None),
            (Stage::Invalid, PermitPhase::Rejected) => {},
            (Stage::Prepared(batch), _) => batch.check(phase)?,
            _ => bail!("Unexpected permit command"),
        }
        let (_, binding) = self.read.as_ref().context("Missing read grant")?;
        Ok(Some(binding))
    }

    pub(super) async fn permit(
        &mut self,
        permits: &GatewayPermits,
        phase: PermitPhase,
    ) -> Result<Option<Coordinates>> {
        let expected = self.expected(phase)?;
        let request = self.evidence.request(phase)?;
        let Some((permit, binding)) =
            authorize(permits, &request, expected).await?
        else {
            return Ok(None);
        };
        let tenant = request.tenant.to_owned();
        self.accept(phase, tenant, permit, binding).map(Some)
    }

    /// Apply a Gateway grant only after its GOL pin has been verified.
    fn accept(
        &mut self,
        phase: PermitPhase,
        tenant: String,
        permit: DeliveryPermit,
        binding: Binding,
    ) -> Result<Coordinates> {
        let coordinates = Coordinates {
            tenant,
            pipeline: permit.pipeline_id.clone(),
            revision: permit.revision_id.clone(),
            source: permit.source_id.clone(),
        };
        if let Some((read, _)) = &self.read {
            ensure!(read.same_route(&permit), "Mismatched permit");
            if phase == PermitPhase::Publish {
                self.batch()?.reserve();
            }
        } else {
            self.evidence.runtime(&permit.gol_admission)?;
            self.read = Some((permit, binding));
            self.stage = Stage::Admitted;
        }
        Ok(coordinates)
    }

    pub(super) async fn resolve(
        &mut self,
        router: &PipelineRouter,
        notifications: &str,
    ) -> Result<Coordinates> {
        ensure!(matches!(self.stage, Stage::Admitted), "Unexpected lookup");
        let (pin, _) = self.read.as_ref().context("Missing read grant")?;
        let request = self.evidence.request(PermitPhase::Read)?;
        let route = router
            .admitted(
                request.tenant,
                request.object_key,
                request.media_type,
                pin,
            )
            .await?;
        ensure!(route.topic != notifications, "Recursive notification");
        let coordinates = Coordinates::from(&route);
        self.stage = Stage::Resolved(Box::new(route));
        Ok(coordinates)
    }

    fn route(&self) -> Result<&ResolvedRoute> {
        let Stage::Resolved(route) = &self.stage else {
            bail!("Missing resolved source")
        };
        // Vision requires this reference even for a versioned writer.
        ensure!(
            route
                .schema_path
                .as_deref()
                .is_some_and(|s| !s.trim().is_empty()),
            "Missing Avro schema path"
        );
        Ok(route)
    }

    pub(super) async fn prepare(
        &mut self,
        storage: &dyn BlobStorage,
        codec: &SchemaCodec,
    ) -> Result<usize> {
        let route = self.route()?;
        let (pin, _) = self.read.as_ref().context("Missing read grant")?;
        let runtime = self.evidence.runtime(&pin.gol_admission)?;
        let result =
            prepare_batch(storage, codec, &self.evidence, route, &runtime)
                .await;
        self.record(result)
    }

    /// Only deterministic content errors allow the rejection phase.
    fn record(
        &mut self,
        result: Result<Vec<(String, Vec<u8>)>>,
    ) -> Result<usize> {
        let route = self.route()?;
        match result {
            Ok(frames) => {
                let count = frames.len();
                self.stage = Stage::Prepared(Batch::new(
                    Coordinates::from(route),
                    route.topic.clone(),
                    frames,
                ));
                Ok(count)
            },
            Err(error) => {
                if error.is::<InvalidRecord>() {
                    self.stage = Stage::Invalid;
                }
                Err(error)
            },
        }
    }

    pub(super) fn batch(&mut self) -> Result<&mut Batch> {
        let Stage::Prepared(batch) = &mut self.stage else {
            bail!("Missing prepared batch")
        };
        Ok(batch)
    }
}
