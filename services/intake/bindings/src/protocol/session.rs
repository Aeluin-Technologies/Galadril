//! Operations available to a single, serial binding connection.

use anyhow::Result;
use galadril_ingestion_bronze::domain::permits::PermitPhase;

use crate::ports::{Coordinates, Ports, Signed};

/// Every call borrows the same lane. The peer can only select a slot or
/// request the next prepared frame, never provide coordinates to sign.
pub(crate) trait Session {
    fn connection(&self) -> (&str, &str, &str);
    fn clear(&mut self);
    fn open(&mut self, data: &[u8]) -> Result<usize>;
    async fn inspect(&mut self, index: usize) -> Result<Option<String>>;
    async fn permit(
        &mut self,
        phase: PermitPhase,
    ) -> Result<Option<Coordinates>>;
    async fn resolve(&mut self) -> Result<Coordinates>;
    async fn prepare(&mut self) -> Result<usize>;
    fn next(&mut self) -> Result<Signed>;
}

impl Session for Ports {
    fn connection(&self) -> (&str, &str, &str) {
        Ports::connection(self)
    }

    fn clear(&mut self) {
        Ports::clear(self);
    }

    fn open(&mut self, data: &[u8]) -> Result<usize> {
        Ports::open(self, data)
    }

    async fn inspect(&mut self, index: usize) -> Result<Option<String>> {
        Ports::inspect(self, index).await
    }

    async fn permit(
        &mut self,
        phase: PermitPhase,
    ) -> Result<Option<Coordinates>> {
        Ports::permit(self, phase).await
    }

    async fn resolve(&mut self) -> Result<Coordinates> {
        Ports::resolve(self).await
    }

    async fn prepare(&mut self) -> Result<usize> {
        Ports::prepare(self).await
    }

    fn next(&mut self) -> Result<Signed> {
        Ports::next(self)
    }
}
