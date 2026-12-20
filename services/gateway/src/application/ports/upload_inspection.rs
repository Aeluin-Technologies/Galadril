//! File controls consume only a pinned, bounded byte sequence.

use anyhow::Result;

/// Identity of the already authorized immutable staging operation.
#[derive(Clone, Copy)]
pub struct InspectionScope<'a> {
    pub tenant: &'a str,
    pub actor: &'a str,
    pub object: &'a str,
}

/// Independent checks must authorize the same bytes before storage promotion.
#[async_trait::async_trait]
pub trait UploadInspection: Send + Sync {
    /// Accept only a complete, unambiguous clean verdict from both mandatory
    /// controls.
    async fn verify(
        &self,
        scope: InspectionScope<'_>,
        mime: &str,
        content: &[u8],
    ) -> Result<()>;
}
