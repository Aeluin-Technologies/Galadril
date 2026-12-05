//! Identity verification use cases.

use std::sync::Arc;

use anyhow::Result;

use crate::application::ports::user_directory::{UserDirectory, UserStatus};

/// The directory could not establish an active tenant identity.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum IdentityUnavailable {
    Disabled,
    NotFound,
}

impl std::fmt::Display for IdentityUnavailable {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str(match self {
            Self::Disabled => "User account is disabled",
            Self::NotFound => "User account not found",
        })
    }
}

impl std::error::Error for IdentityUnavailable {}

pub struct IdentityService {
    users: Arc<dyn UserDirectory>,
}

impl IdentityService {
    /// Create a new [`IdentityService`].
    pub fn new(users: Arc<dyn UserDirectory>) -> Self {
        Self { users }
    }

    /// Requires an active directory entry within the authenticated tenant.
    ///
    /// # Errors
    ///
    /// Returns a typed identity error for a disabled or absent user and
    /// propagates directory lookup failures.
    pub async fn verify_user(
        &self,
        tenant_id: &str,
        user_id: &str,
    ) -> Result<()> {
        match self.users.get_user_status(tenant_id, user_id).await? {
            UserStatus::Active => Ok(()),
            UserStatus::Disabled => Err(IdentityUnavailable::Disabled.into()),
            UserStatus::NotFound => Err(IdentityUnavailable::NotFound.into()),
        }
    }
}

#[cfg(test)]
mod tests {
    use anyhow::Result;

    use super::*;

    struct FakeDir {
        status: UserStatus,
    }

    #[async_trait::async_trait]
    impl UserDirectory for FakeDir {
        async fn get_user_status(
            &self,
            _tenant_id: &str,
            _user_id: &str,
        ) -> Result<UserStatus> {
            Ok(self.status)
        }
    }

    #[tokio::test]
    async fn verify_user_active_ok() {
        let svc = IdentityService::new(Arc::new(FakeDir {
            status: UserStatus::Active,
        }));
        assert!(svc.verify_user("t1", "u1").await.is_ok());
    }

    #[tokio::test]
    async fn verify_user_disabled_err() {
        let svc = IdentityService::new(Arc::new(FakeDir {
            status: UserStatus::Disabled,
        }));
        let error = svc.verify_user("t1", "u1").await.err();
        assert_eq!(
            error
                .as_ref()
                .and_then(|error| error.downcast_ref::<IdentityUnavailable>()),
            Some(&IdentityUnavailable::Disabled)
        );
    }
}
