//! Bounded single-use siblings of one uncommitted broker message.

use anyhow::{Context, Result, ensure};
use galadril_ingestion_bronze::adapters::spi::kafka::decode_notification;
use galadril_ingestion_bronze::domain::models::FileEvent;

#[derive(Default)]
pub(super) struct Notification {
    slots: Vec<Option<Result<FileEvent>>>,
}

impl Notification {
    pub(super) fn decode(payload: &[u8]) -> Result<Self> {
        ensure!(payload.len() <= 1024 * 1024, "Oversized notification");
        let slots = decode_notification(payload)?.map(Some).collect();
        Ok(Self { slots })
    }

    pub(super) fn len(&self) -> usize {
        self.slots.len()
    }

    pub(super) fn take(&mut self, index: usize) -> Result<FileEvent> {
        self.slots
            .get_mut(index)
            .and_then(Option::take)
            .context("Missing notification slot")?
    }
}
