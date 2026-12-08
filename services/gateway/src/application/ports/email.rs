//! Email connection authority belongs to the mail service, independently of
//! pipelines.

use anyhow::Result;
use serde_json::Value;

/// Mail service rejections that GraphQL may communicate to the caller.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum EmailRejection {
    Forbidden,
    AuthenticationFailed,
    TlsFailed,
    ConnectionUnavailable,
}

impl EmailRejection {
    pub const fn code(self) -> &'static str {
        match self {
            Self::Forbidden => "FORBIDDEN",
            Self::AuthenticationFailed => "AUTHENTICATION_FAILED",
            Self::TlsFailed => "TLS_FAILED",
            Self::ConnectionUnavailable => "CONNECTION_UNAVAILABLE",
        }
    }
}

impl std::fmt::Display for EmailRejection {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str(self.code())
    }
}

impl std::error::Error for EmailRejection {}

#[async_trait::async_trait]
pub trait EmailService: Send + Sync {
    /// Checks the credential used by the private mail bridge callback.
    fn authenticates(&self, supplied: &str) -> bool;

    /// Executes a connection operation for the authenticated tenant actor.
    async fn operation(
        &self,
        tenant: &str,
        user: &str,
        request: &Value,
    ) -> Result<Value>;
}
