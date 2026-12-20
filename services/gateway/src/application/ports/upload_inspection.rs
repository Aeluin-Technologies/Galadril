//! File controls consume only a pinned, bounded byte sequence.

use anyhow::Result;

/// Independent checks must authorize the same bytes before storage promotion.
#[async_trait::async_trait]
pub trait UploadInspection: Send + Sync {
    /// Accept only a complete, unambiguous clean verdict from both local
    /// controls.
    async fn verify(&self, mime: &str, content: &[u8]) -> Result<()>;
}
