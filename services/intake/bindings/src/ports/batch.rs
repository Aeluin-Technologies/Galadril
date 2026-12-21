//! Single-use prepared bytes. No command supplies a frame for signing.

use anyhow::{Context, Result, ensure};
use galadril_ingestion_bronze::domain::permits::PermitPhase;
use galadril_ingestion_delivery::{DeliveryKey, Frame};

use super::{Coordinates, Signed};

pub(super) struct Batch {
    pin: Coordinates,
    topic: String,
    frames: std::vec::IntoIter<(String, Vec<u8>)>,
    remaining: usize,
}

impl Batch {
    pub(super) fn new(
        pin: Coordinates,
        topic: String,
        frames: Vec<(String, Vec<u8>)>,
    ) -> Self {
        Self {
            pin,
            topic,
            frames: frames.into_iter(),
            remaining: 0,
        }
    }

    pub(super) fn check(&self, phase: PermitPhase) -> Result<()> {
        let expected = if self.frames.len() == 0 {
            PermitPhase::Published
        } else {
            PermitPhase::Publish
        };
        ensure!(phase == expected, "Unexpected publication command");
        Ok(())
    }

    /// The Gateway reservation releases at most 32 signatures. Kotlin
    /// owns earlier renewals, including the elapsed-time check.
    pub(super) fn reserve(&mut self) {
        self.remaining = 32;
    }

    pub(super) fn sign(&mut self, signer: &DeliveryKey) -> Result<Signed> {
        self.remaining = self
            .remaining
            .checked_sub(1)
            .context("Missing publication reservation")?;
        let (key, value) = self.frames.next().context("No prepared frame")?;
        let tag = signer.sign(Frame {
            topic: &self.topic,
            key: key.as_bytes(),
            tenant: &self.pin.tenant,
            pipeline: &self.pin.pipeline,
            revision: &self.pin.revision,
            payload: &value,
        });
        Ok(Signed {
            pin: self.pin.clone(),
            topic: self.topic.clone(),
            key,
            value,
            mac: tag.as_ref().try_into()?,
        })
    }
}
