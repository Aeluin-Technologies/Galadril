//! Attenuated MCP grants never carry the parent generation capability.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, ensure};
use uuid::Uuid;

/// The approved executable release and the tenant activation that selected it.
#[derive(Clone, Debug, Eq, PartialEq)]
pub(crate) struct McpReleasePin {
    pub(crate) version: String,
    pub(crate) artifact_sha256: String,
    pub(crate) activation_revision: Uuid,
}

/// Live authority returned for an exact, previously selected MCP resource.
#[derive(Debug, Eq, PartialEq)]
pub(crate) struct McpAccess {
    pub(crate) scopes: Vec<String>,
    pub(crate) release: Option<McpReleasePin>,
}

impl McpAccess {
    /// Retains authority issued by a reviewed legacy namespace.
    pub(crate) fn unmanaged(scopes: Vec<String>) -> Self {
        Self {
            scopes,
            release: None,
        }
    }
}

/// Pins a grant to its parent, actor, generation, and approved MCP authority.
pub struct McpContext {
    pub tenant: String,
    pub user: String,
    pub generation: String,
    pub temporary: bool,
    pub capability: String,
    pub resource: String,
    pub(crate) access: McpAccess,
    pub expires: Instant,
    pub parent: String,
}

impl McpContext {
    /// Returns the grant lifetime at the point where access is released.
    ///
    /// # Errors
    ///
    /// Returns an error when the grant has reached its monotonic deadline.
    pub fn remaining_at(&self, now: Instant) -> Result<Duration> {
        self.expires
            .checked_duration_since(now)
            .filter(|remaining| !remaining.is_zero())
            .context("MCP delegation expired")
    }

    /// Returns the remaining lifetime, rounded down to whole seconds.
    ///
    /// # Errors
    ///
    /// Returns an error if no full second remains for the MCP response.
    pub(crate) fn remaining_seconds_at(&self, now: Instant) -> Result<u64> {
        let seconds = self.remaining_at(now)?.as_secs();
        ensure!(seconds > 0, "MCP delegation expired");
        Ok(seconds)
    }
}

/// A tool bearer and the remaining whole seconds of its selected grant.
pub struct IssuedMcpGrant {
    /// Opaque bearer for this grant.
    pub token: String,
    /// Remaining lifetime rounded down at issuance.
    pub expires_in: u64,
}

/// Stores bounded, in-process MCP grants for live authorization checks.
#[derive(Default)]
pub struct McpDelegations {
    grants: Mutex<HashMap<String, Arc<McpContext>>>,
}

impl McpDelegations {
    /// Issues a grant or reuses one with the same scope and a compatible
    /// deadline. The reported lifetime is measured while selecting the
    /// grant under the lock.
    ///
    /// # Errors
    ///
    /// Returns an error for an oversized scope, a lifetime outside one to
    /// ninety seconds, a full registry, or an unavailable registry lock.
    pub fn issue(&self, mut context: McpContext) -> Result<IssuedMcpGrant> {
        ensure!(
            context.capability.len() <= 128 && context.resource.len() <= 2048,
            "Invalid MCP scope"
        );
        context.access.scopes.sort_unstable();
        ensure!(
            !context.access.scopes.is_empty() &&
                context.access.scopes.len() <= 32 &&
                context.access.scopes.iter().all(|scope| {
                    !scope.is_empty() &&
                        scope.len() <= 128 &&
                        scope.bytes().all(|byte| byte.is_ascii_graphic())
                }) &&
                context.access.scopes.windows(2).all(|pair| {
                    matches!(pair, [left, right] if left != right)
                }),
            "Invalid approved MCP scopes"
        );
        let mut grants = self.grants.lock().map_err(|_| {
            anyhow::anyhow!("MCP delegation registry unavailable")
        })?;
        let now = Instant::now();
        ensure!(
            context.expires <= now + Duration::from_secs(90),
            "Invalid MCP lifetime"
        );
        let expires_in = context
            .remaining_seconds_at(now)
            .context("Invalid MCP lifetime")?;

        grants.retain(|_, entry| entry.expires > now);
        // Reuse only a grant whose lifetime fits the requested attenuation.
        if let Some((token, entry)) = grants
            .iter()
            .filter(|(_, entry)| {
                entry.expires > now + Duration::from_secs(5) &&
                    entry.expires <= context.expires &&
                    entry.parent == context.parent &&
                    entry.capability == context.capability &&
                    entry.resource == context.resource &&
                    entry.access == context.access &&
                    entry.user == context.user &&
                    entry.tenant == context.tenant &&
                    entry.generation == context.generation &&
                    entry.temporary == context.temporary
            })
            .max_by_key(|(_, entry)| entry.expires)
        {
            return Ok(IssuedMcpGrant {
                token: token.clone(),
                expires_in: entry.remaining_seconds_at(now)?,
            });
        }
        ensure!(grants.len() < 256, "MCP delegation capacity exceeded");
        let token =
            format!("{}{}", Uuid::new_v4().simple(), Uuid::new_v4().simple());
        grants.insert(token.clone(), Arc::new(context));
        Ok(IssuedMcpGrant { token, expires_in })
    }

    /// Returns a shared grant snapshot without holding the registry lock.
    ///
    /// # Errors
    ///
    /// Returns an error if the lock is unavailable or the token is unknown,
    /// expired, or scoped to a different capability or resource.
    pub fn resolve(
        &self,
        token: &str,
        capability: &str,
        resource: &str,
    ) -> Result<Arc<McpContext>> {
        let grants = self.grants.lock().map_err(|_| {
            anyhow::anyhow!("MCP delegation registry unavailable")
        })?;
        let grant = grants
            .get(token)
            .filter(|entry| {
                entry.expires > Instant::now() &&
                    entry.capability == capability &&
                    entry.resource == resource
            })
            .context("MCP delegation denied")?;
        Ok(Arc::clone(grant))
    }
}

#[cfg(test)]
mod tests {
    use std::time::{Duration, Instant};

    use anyhow::Result;

    use super::{McpAccess, McpContext, McpDelegations};

    #[test]
    fn repeated_tools_reuse_live_authority_instead_of_exhausting_the_registry()
    -> Result<()> {
        let grants = McpDelegations::default();
        let scope = || McpContext {
            tenant: "tenant".into(),
            user: "user".into(),
            generation: "run".into(),
            temporary: false,
            capability: "core.mcp.workspace".into(),
            resource: "https://mcp.example/workspace/mcp".into(),
            access: McpAccess::unmanaged(vec!["fixture:read".into()]),
            expires: Instant::now() + Duration::from_secs(60),
            parent: "parent".into(),
        };
        let token = grants.issue(scope())?;
        for _ in 0..512 {
            assert_eq!(grants.issue(scope())?.token, token.token);
        }
        Ok(())
    }

    #[test]
    fn changed_scope_requires_a_new_grant() -> Result<()> {
        let grants = McpDelegations::default();
        let now = Instant::now();
        let scope = |scopes: &[&str]| McpContext {
            tenant: "tenant".into(),
            user: "user".into(),
            generation: "run".into(),
            temporary: false,
            capability: "signalprobe.mcp.find".into(),
            resource: "https://mcp.example/signalprobe/mcp".into(),
            access: McpAccess::unmanaged(
                scopes.iter().map(|value| (*value).to_owned()).collect(),
            ),
            expires: now + Duration::from_secs(60),
            parent: "parent".into(),
        };
        let initial = grants.issue(scope(&["find:read", "find:list"]))?;
        let reordered = grants.issue(scope(&["find:list", "find:read"]))?;
        let attenuated = grants.issue(scope(&["find:read"]))?;

        assert_eq!(initial.token, reordered.token);
        assert_ne!(initial.token, attenuated.token);
        assert!(grants.issue(scope(&["find:read", "find:read"])).is_err());
        Ok(())
    }

    #[test]
    fn reissuing_a_grant_cannot_extend_the_requested_deadline() -> Result<()> {
        let grants = McpDelegations::default();
        let now = Instant::now();
        let scope = |seconds| McpContext {
            tenant: "tenant".into(),
            user: "user".into(),
            generation: "run".into(),
            temporary: false,
            capability: "fixture".into(),
            resource: "https://mcp.example".into(),
            access: McpAccess::unmanaged(vec!["fixture:read".into()]),
            expires: now + Duration::from_secs(seconds),
            parent: "parent".into(),
        };
        let long = grants.issue(scope(60))?;
        let short = grants.issue(scope(15))?;
        assert_ne!(short.token, long.token);
        assert_eq!(
            grants
                .resolve(&short.token, "fixture", "https://mcp.example")?
                .expires,
            scope(15).expires
        );
        let reused = grants.issue(scope(60))?;
        assert_eq!(reused.token, long.token);
        assert!(reused.expires_in <= long.expires_in);
        assert!(reused.expires_in > short.expires_in);
        Ok(())
    }

    #[test]
    fn issuance_requires_a_full_wire_second() {
        let grants = McpDelegations::default();
        let result = grants.issue(McpContext {
            tenant: "tenant".into(),
            user: "user".into(),
            generation: "run".into(),
            temporary: false,
            capability: "fixture".into(),
            resource: "https://mcp.example".into(),
            access: McpAccess::unmanaged(vec!["fixture:read".into()]),
            expires: Instant::now() + Duration::from_millis(999),
            parent: "parent".into(),
        });
        assert!(result.is_err());
    }

    #[test]
    fn delegated_token_is_bound_to_user_mcp_resource_and_expiration()
    -> Result<()> {
        let grants = McpDelegations::default();
        let token = grants.issue(McpContext {
            tenant: "tenant_a".into(),
            user: "user_a".into(),
            generation: "generation_a".into(),
            temporary: false,
            capability: "fixture.mcp.research".into(),
            resource: "https://mcp.example/research".into(),
            access: McpAccess::unmanaged(vec!["fixture:read".into()]),
            expires: Instant::now() + Duration::from_secs(30),
            parent: "generation-only-authority".into(),
        })?;
        let context = grants.resolve(
            &token.token,
            "fixture.mcp.research",
            "https://mcp.example/research",
        )?;
        assert_eq!(context.tenant, "tenant_a");
        assert_eq!(context.user, "user_a");
        assert!(
            grants
                .resolve(
                    &token.token,
                    "foreign.mcp.research",
                    "https://mcp.example/research"
                )
                .is_err()
        );
        assert!(
            grants
                .resolve(
                    &token.token,
                    "fixture.mcp.research",
                    "https://foreign.example"
                )
                .is_err()
        );
        assert!(
            grants
                .resolve(
                    "forged",
                    "fixture.mcp.research",
                    "https://mcp.example/research"
                )
                .is_err()
        );
        Ok(())
    }
}
