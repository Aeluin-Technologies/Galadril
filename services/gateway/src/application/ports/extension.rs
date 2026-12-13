//! Private operations are bound to an operator-approved capability.

use std::collections::HashSet;
use std::sync::Arc;

use anyhow::{Result, ensure};
use galadril_registry::domain::marketplace::InstallationValues;
use serde_json::Value;

/// Extension service rejections that GraphQL may communicate to the caller.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExtensionRejection {
    Forbidden,
    AuthenticationFailed,
    TlsFailed,
    ConnectionUnavailable,
}

impl ExtensionRejection {
    pub const fn code(self) -> &'static str {
        match self {
            Self::Forbidden => "FORBIDDEN",
            Self::AuthenticationFailed => "AUTHENTICATION_FAILED",
            Self::TlsFailed => "TLS_FAILED",
            Self::ConnectionUnavailable => "CONNECTION_UNAVAILABLE",
        }
    }
}

impl std::fmt::Display for ExtensionRejection {
    fn fmt(
        &self,
        formatter: &mut std::fmt::Formatter<'_>,
    ) -> std::fmt::Result {
        formatter.write_str(self.code())
    }
}

impl std::error::Error for ExtensionRejection {}

/// A private callback credential represents exactly one operator-selected
/// actor.
#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct ServiceActor {
    tenant: String,
    user: String,
}

/// Operator authorization for exactly one externally authenticated action.
/// The enclosing service binding owns the actor, workload and release.
#[derive(serde::Deserialize, PartialEq, Eq, Hash)]
#[serde(deny_unknown_fields)]
pub struct CredentialGrant {
    pub installation_id: String,
    pub workspace_id: String,
    pub resource_id: String,
    pub slot: String,
    pub operation: String,
    pub destination: String,
}

impl CredentialGrant {
    fn valid(&self) -> bool {
        let coordinate = |value: &str| {
            uuid::Uuid::parse_str(value)
                .is_ok_and(|id| !id.is_nil() && id.to_string() == value)
        };
        coordinate(&self.installation_id) &&
            coordinate(&self.workspace_id) &&
            coordinate(&self.resource_id) &&
            valid_action(&self.slot) &&
            valid_action(&self.operation) &&
            valid_destination(&self.destination)
    }
}

/// A canonical DNS name and explicit nonzero port. No URL syntax, IP literals,
/// wildcard routes or suffix matching. The transport separately pins
/// addresses.
fn valid_destination(value: &str) -> bool {
    let Some((host, port)) = value.split_once(':') else {
        return false;
    };
    (1..=253).contains(&host.len()) &&
        host.contains('.') &&
        host.rsplit('.')
            .next()
            .is_some_and(|tld| tld.bytes().any(|b| b.is_ascii_lowercase())) &&
        host.split('.').all(|label| {
            (1..=63).contains(&label.len()) &&
                !label.starts_with('-') &&
                !label.ends_with('-') &&
                label.bytes().all(|byte| {
                    byte.is_ascii_lowercase() ||
                        byte.is_ascii_digit() ||
                        byte == b'-'
                })
        }) &&
        port.parse::<u16>()
            .is_ok_and(|number| number > 0 && number.to_string() == port)
}

/// Operator pin for one private extension service. Only the host supplies the
/// issuer and destination group. The live tenant catalog controls activation.
#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ServiceBinding {
    actor: ServiceActor,
    pub protocol: u8,
    pub capability: String,
    pub version: String,
    pub resource: String,
    pub group: String,
    pub issuer: String,
    allowed_actions: Vec<String>,
    read_actions: Vec<String>,
    installation_protocol: Option<u8>,
    #[serde(default)]
    credential_grants: Vec<CredentialGrant>,
    workload_region: Option<String>,
}

impl ServiceBinding {
    /// Assembles a callback binding for a test fixture.
    ///
    /// # Errors
    ///
    /// Returns an error for malformed input or a binding that overrides the
    /// actor.
    #[cfg(test)]
    pub fn parse(json: &str, actor: &str) -> Result<Self> {
        let mut config: serde_json::Map<String, Value> =
            serde_json::from_str(json)?;
        anyhow::ensure!(
            !config.contains_key("actor"),
            "Unexpected service actor override"
        );
        config.insert("actor".into(), serde_json::from_str(actor)?);
        serde_json::from_value::<Self>(Value::Object(config))
            .map_err(Into::into)
    }

    /// Validates a complete operator binding assembled from deployment data.
    ///
    /// # Errors
    ///
    /// Returns an error for an invalid identity, unsupported protocol,
    /// malformed release pin or inconsistent action permissions.
    pub fn validate(self) -> Result<Self> {
        let binding = self;
        let principal = &binding.actor;
        anyhow::ensure!(
            (1..=64).contains(&principal.tenant.len()) &&
                principal
                    .tenant
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() ||
                        matches!(b, b'_' | b'-')) &&
                (1..=256).contains(&principal.user.len()) &&
                principal
                    .user
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() ||
                        matches!(b, b'_' | b'@' | b'.' | b':' | b'-')),
            "Invalid extension service actor"
        );
        let segment = |s: &str| {
            (1..=128).contains(&s.len()) &&
                s.bytes().all(|b| {
                    b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-')
                })
        };
        anyhow::ensure!(
            binding.protocol == 1 &&
                binding.capability.len() <= 128 &&
                binding.capability.contains('.') &&
                binding.capability.split('.').all(|value| {
                    value
                        .as_bytes()
                        .first()
                        .is_some_and(u8::is_ascii_lowercase) &&
                        value.bytes().all(|byte| {
                            byte.is_ascii_lowercase() ||
                                byte.is_ascii_digit() ||
                                matches!(byte, b'-' | b'_')
                        })
                }) &&
                (1..=64).contains(&binding.version.len()) &&
                binding.version.bytes().all(|byte| {
                    byte.is_ascii_alphanumeric() ||
                        matches!(byte, b'.' | b'-' | b'+' | b'_')
                }) &&
                segment(&binding.resource) &&
                segment(&binding.group) &&
                binding
                    .issuer
                    .strip_prefix("service:")
                    .is_some_and(segment),
            "Invalid extension service binding"
        );
        let allowed: HashSet<_> =
            binding.allowed_actions.iter().map(String::as_str).collect();
        let read: HashSet<_> =
            binding.read_actions.iter().map(String::as_str).collect();
        ensure!(
            allowed.len() <= 64 &&
                allowed.len() == binding.allowed_actions.len() &&
                read.len() == binding.read_actions.len() &&
                read.is_subset(&allowed) &&
                allowed.into_iter().all(valid_action),
            "Invalid private extension action policy"
        );
        ensure!(
            binding
                .installation_protocol
                .is_none_or(|version| version == 1),
            "Invalid private extension installation protocol"
        );
        let grants = &binding.credential_grants;
        ensure!(
            (grants.is_empty() ||
                binding.workload_region().is_some_and(segment)) &&
                grants.len() <= 128 &&
                grants.iter().all(CredentialGrant::valid) &&
                grants.iter().collect::<HashSet<_>>().len() == grants.len(),
            "Invalid private credential grants"
        );
        Ok(binding)
    }

    /// An absent grant list disables the credential channel.
    pub fn uses_credentials(&self) -> bool {
        !self.credential_grants.is_empty()
    }

    /// Trusted workload location. A caller cannot supply this Cedar fact.
    pub fn workload_region(&self) -> Option<&str> {
        self.workload_region.as_deref()
    }

    /// Require an exact operator grant, independently of frontend actions.
    pub fn permits_credential(&self, grant: &CredentialGrant) -> bool {
        self.credential_grants.contains(grant)
    }

    /// The client may only receive operations within its assigned tenant.
    pub fn serves(&self, tenant: &str) -> bool {
        self.actor.tenant == tenant
    }

    /// Callbacks cannot select the user on whose behalf they execute.
    pub fn represents(&self, tenant: &str, user: &str) -> bool {
        self.serves(tenant) && self.actor.user == user
    }

    /// Checks the operator's action allowlist for this private destination.
    pub fn permits_action(&self, action: &str) -> bool {
        self.allowed_actions.iter().any(|name| name == action)
    }

    /// Checks whether an action may run during panel loading.
    pub fn permits_read(&self, action: &str) -> bool {
        self.read_actions.iter().any(|name| name == action)
    }

    /// Requires operator opt-in before supplying nonempty installation values.
    pub fn permits_installation(
        &self,
        installation: Option<&InstallationValues>,
    ) -> bool {
        installation.is_none_or(InstallationValues::is_empty) ||
            self.installation_protocol == Some(1)
    }
}

fn valid_action(value: &str) -> bool {
    value.len() <= 64 &&
        !matches!(
            value,
            "constructor" | "prototype" | "operation" | "tenant" | "user"
        ) &&
        value.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        value.bytes().all(|byte| {
            byte.is_ascii_lowercase() ||
                byte.is_ascii_digit() ||
                matches!(byte, b'_' | b'-')
        })
}

#[async_trait::async_trait]
pub trait ExtensionService: Send + Sync {
    /// Returns the operator pin for this credential.
    fn binding(&self) -> &ServiceBinding;

    /// Checks the credential used by the private extension bridge callback.
    fn authenticates(&self, supplied: &str) -> bool;

    /// Verify the signed request with the separate workload key and derive a
    /// request-specific reply key. A bridge key alone cannot call this sink.
    fn credential_reply_key(
        &self,
        body: &[u8],
        proof: &[u8],
    ) -> Option<secrecy::SecretBox<[u8; 32]>>;

    /// Executes a connection operation for the authenticated tenant actor.
    /// Installation settings come from the exact live Registry release.
    async fn operation(
        &self,
        tenant: &str,
        user: &str,
        request: &Value,
        installation: Option<&InstallationValues>,
    ) -> Result<Value>;
}

/// The immutable collection of operator-authorized private service bridges.
#[derive(Default)]
pub struct ExtensionServices {
    services: Vec<Arc<dyn ExtensionService>>,
}

impl ExtensionServices {
    pub(crate) const MAX_SERVICES: usize = 32;

    /// Rejects ambiguous outbound routes at startup.
    ///
    /// # Errors
    ///
    /// Returns an error when the service limit is exceeded or two bindings
    /// claim the same tenant, capability and version.
    pub fn new(services: Vec<Arc<dyn ExtensionService>>) -> Result<Self> {
        let mut routes = HashSet::new();
        ensure!(
            services.len() <= Self::MAX_SERVICES,
            "Private extension service limit exceeded"
        );
        for service in &services {
            let binding = service.binding();
            ensure!(
                routes.insert((
                    binding.actor.tenant.as_str(),
                    binding.capability.as_str(),
                    binding.version.as_str(),
                )),
                "Duplicate private extension service route"
            );
        }
        Ok(Self { services })
    }

    /// Looks up the operator-authorized destination for the exact release.
    pub fn for_release(
        &self,
        tenant: &str,
        capability: &str,
        version: &str,
    ) -> Option<&dyn ExtensionService> {
        self.services.iter().find_map(|service| {
            let binding = service.binding();
            (binding.serves(tenant) &&
                binding.capability == capability &&
                binding.version == version)
                .then_some(service.as_ref())
        })
    }

    /// Resolve the signed request without trusting any caller-supplied route.
    pub fn credential_route(
        &self,
        body: &[u8],
        proof: &[u8],
    ) -> Option<(&ServiceBinding, secrecy::SecretBox<[u8; 32]>)> {
        let mut selected = None;
        for service in &self.services {
            if let Some(key) = service.credential_reply_key(body, proof) {
                if selected.is_some() {
                    return None;
                }
                selected = Some((service.binding(), key));
            }
        }
        selected
    }

    /// Chooses a unique callback service by its credential. Identity fields
    /// supplied by the service never select the route.
    pub fn by_credential(
        &self,
        credential: &str,
    ) -> Option<&dyn ExtensionService> {
        let mut selected = None;
        let mut ambiguous = false;
        for service in &self.services {
            if service.authenticates(credential) {
                ambiguous |= selected.replace(service.as_ref()).is_some();
            }
        }
        if ambiguous { None } else { selected }
    }
}
