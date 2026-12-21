//! GraphQL execution context tracking request invariants and domain ports.

use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use anyhow::{Context, Result};

use crate::application::usecases::authorization::QueryContext;
use crate::application::usecases::control_plane::ControlPlaneService;
use crate::application::usecases::conversations::ConversationService;
use crate::application::usecases::explore::ExploreService;
use crate::application::usecases::iam_admin::IamAdminService;
use crate::application::usecases::identity::IdentityService;
use crate::application::usecases::pipelines::PipelineService;
use crate::application::usecases::search::SearchService;
use crate::application::usecases::uploads::UploadService;

/// The context shared across all GraphQL resolvers.
pub struct AppContext {
    pub gol: Arc<crate::application::usecases::gol::GolService>,
    pub extension:
        Arc<crate::application::ports::extension::ExtensionServices>,
    pub user_id: String,
    pub tenant_id: String,
    pub authn_issuer: Option<String>,
    pub authn_expires_at: usize,
    pub authz_context: QueryContext,
    pub control_plane: Arc<ControlPlaneService>,
    pub conversations: Arc<ConversationService>,
    pub pengolo: Arc<crate::application::usecases::pengolo::PengoloService>,
    pub(crate) instances:
        Arc<crate::application::usecases::instances::InstanceService>,
    pub pipelines: Arc<PipelineService>,
    pub identity: Arc<IdentityService>,
    pub iam_admin: Arc<IamAdminService>,
    pub sso_admin:
        Option<Arc<crate::application::usecases::sso_admin::SsoAdminService>>,
    pub explore: Arc<ExploreService>,
    pub search: Arc<SearchService>,
    pub(crate) sources:
        Arc<crate::application::usecases::sources::SourceService>,
    pub uploads: Arc<UploadService>,
}

impl AppContext {
    /// Rejects work started after the JWT used for this connection expired.
    ///
    /// # Errors
    ///
    /// Returns an error when the credential is expired or the current clock
    /// cannot express a Unix timestamp.
    pub fn verify_authentication(&self) -> Result<()> {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .context("System clock is before the Unix epoch")?;
        remaining_authentication(self.authn_expires_at, now).map(|_| ())
    }
}

/// Measures the remaining validity of a signed JWT against the Unix clock.
///
/// # Errors
///
/// Returns an error when the expiration is invalid or is at or before now.
pub(super) fn remaining_authentication(
    expires_at: usize,
    now: Duration,
) -> Result<Duration> {
    let expires_at = Duration::from_secs(
        u64::try_from(expires_at)
            .context("JWT expiration does not fit the platform clock")?,
    );
    expires_at
        .checked_sub(now)
        .filter(|remaining| !remaining.is_zero())
        .context("Authentication expired")
}

impl juniper::Context for AppContext {}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn websocket_authentication_expires_fail_closed() -> Result<()> {
        let now = Duration::from_millis(100_750);
        assert_eq!(
            remaining_authentication(101, now)?,
            Duration::from_millis(250)
        );
        assert!(remaining_authentication(100, now).is_err());
        assert!(
            remaining_authentication(100, Duration::from_secs(100)).is_err()
        );
        Ok(())
    }
}
