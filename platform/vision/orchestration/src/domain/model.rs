//! Resource, catalogue and generation invariants shared by execution backends.

use serde::{Deserialize, Serialize};
use thiserror::Error;
use uuid::{Uuid, Variant};

/// An immutable reference to one worker generation.
#[derive(Clone, Copy, Debug, Deserialize, Eq, Hash, PartialEq, Serialize)]
#[serde(try_from = "Uuid", into = "Uuid")]
pub struct WorkerId(Uuid);

impl WorkerId {
    pub(crate) fn fresh() -> Self {
        Self(Uuid::new_v4())
    }
}

impl TryFrom<Uuid> for WorkerId {
    type Error = ModelError;

    fn try_from(value: Uuid) -> Result<Self, Self::Error> {
        if value.get_version_num() == 4 &&
            value.get_variant() == Variant::RFC4122
        {
            return Ok(Self(value));
        }

        Err(ModelError::InvalidWorkerId)
    }
}

impl From<WorkerId> for Uuid {
    fn from(value: WorkerId) -> Self {
        value.0
    }
}

/// A bounded identifier in an operator-provisioned runtime catalogue.
#[derive(
    Clone, Debug, Deserialize, Eq, Hash, Ord, PartialEq, PartialOrd, Serialize,
)]
#[serde(try_from = "String", into = "String")]
pub struct RuntimeName(String);

impl RuntimeName {
    /// Borrows the validated spelling without allocating.
    #[must_use]
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl std::borrow::Borrow<str> for RuntimeName {
    fn borrow(&self) -> &str {
        self.as_str()
    }
}

impl TryFrom<String> for RuntimeName {
    type Error = ModelError;

    fn try_from(value: String) -> Result<Self, Self::Error> {
        if value.is_empty() ||
            value.len() > 128 ||
            !value.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() || b"-_./:".contains(&byte)
            })
        {
            return Err(ModelError::InvalidName);
        }

        Ok(Self(value))
    }
}

impl TryFrom<&str> for RuntimeName {
    type Error = ModelError;

    fn try_from(value: &str) -> Result<Self, Self::Error> {
        Self::try_from(value.to_owned())
    }
}

impl From<RuntimeName> for String {
    fn from(value: RuntimeName) -> Self {
        value.0
    }
}

/// CPU, host memory, accelerator and accelerator memory in integer units.
#[derive(
    Clone, Copy, Debug, Default, Deserialize, Eq, PartialEq, Serialize,
)]
#[serde(deny_unknown_fields)]
pub struct ResourceVector {
    cpu_millis: u32,
    memory_bytes: u64,
    gpu_millis: u32,
    vram_bytes: u64,
}

impl ResourceVector {
    /// Creates a capacity vector. Zero denotes unavailable capacity.
    #[must_use]
    pub const fn new(
        cpu_millis: u32,
        memory_bytes: u64,
        gpu_millis: u32,
        vram_bytes: u64,
    ) -> Self {
        Self {
            cpu_millis,
            memory_bytes,
            gpu_millis,
            vram_bytes,
        }
    }

    pub(crate) fn after_reserving(
        self,
        requirements: Requirements,
    ) -> Option<Self> {
        let reservation = requirements.0;
        Some(Self::new(
            self.cpu_millis.checked_sub(reservation.cpu_millis)?,
            self.memory_bytes.checked_sub(reservation.memory_bytes)?,
            self.gpu_millis.checked_sub(reservation.gpu_millis)?,
            self.vram_bytes.checked_sub(reservation.vram_bytes)?,
        ))
    }
}

/// The resources reserved from provisioning through confirmed termination.
#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(try_from = "ResourceVector", into = "ResourceVector")]
pub struct Requirements(ResourceVector);

impl Requirements {
    /// Return the CPU and memory ceilings for a CPU-only sealed program.
    /// An accelerator request cannot be silently reinterpreted as native work.
    #[must_use]
    pub const fn native_limits(self) -> Option<(u32, u64)> {
        if self.0.gpu_millis == 0 && self.0.vram_bytes == 0 {
            Some((self.0.cpu_millis, self.0.memory_bytes))
        } else {
            None
        }
    }

    pub(crate) fn reserves_accelerator(self) -> bool {
        self.0.gpu_millis > 0 && self.0.vram_bytes > 0
    }
}

impl TryFrom<ResourceVector> for Requirements {
    type Error = ModelError;

    fn try_from(resources: ResourceVector) -> Result<Self, Self::Error> {
        if resources.cpu_millis == 0 ||
            resources.memory_bytes == 0 ||
            resources.gpu_millis == 0 && resources.vram_bytes > 0
        {
            return Err(ModelError::InvalidResources);
        }

        Ok(Self(resources))
    }
}

impl From<Requirements> for ResourceVector {
    fn from(value: Requirements) -> Self {
        value.0
    }
}

/// The concrete Ray actor and the cluster and job that created it.
#[derive(Clone, Debug, Deserialize, Eq, PartialEq, Serialize)]
#[serde(deny_unknown_fields)]
pub struct RayActorIdentity {
    session: RaySessionId,
    job: RayJobId,
    actor: RayActorId,
}

impl RayActorIdentity {
    /// Binds the three identity components reported by Ray.
    #[must_use]
    pub const fn new(
        session: RaySessionId,
        job: RayJobId,
        actor: RayActorId,
    ) -> Self {
        Self {
            session,
            job,
            actor,
        }
    }

    /// Returns the original Ray cluster session.
    #[must_use]
    pub const fn session(&self) -> &RaySessionId {
        &self.session
    }

    /// Returns the actor's original Ray job.
    #[must_use]
    pub const fn job(&self) -> &RayJobId {
        &self.job
    }

    /// Returns the assigned Ray actor ID.
    #[must_use]
    pub const fn actor(&self) -> &RayActorId {
        &self.actor
    }
}

macro_rules! affinity_identity {
    ($type:ident, $description:literal) => {
        #[doc = $description]
        #[derive(
            Clone,
            Debug,
            Deserialize,
            Eq,
            Hash,
            Ord,
            PartialEq,
            PartialOrd,
            Serialize,
        )]
        #[serde(transparent)]
        pub struct $type(RuntimeName);

        impl $type {
            /// Borrows the validated spelling used by deployment adapters.
            #[must_use]
            pub fn as_str(&self) -> &str {
                self.0.as_str()
            }
        }

        impl TryFrom<String> for $type {
            type Error = ModelError;

            fn try_from(value: String) -> Result<Self, Self::Error> {
                RuntimeName::try_from(value).map(Self)
            }
        }

        impl TryFrom<&str> for $type {
            type Error = ModelError;

            fn try_from(value: &str) -> Result<Self, Self::Error> {
                RuntimeName::try_from(value).map(Self)
            }
        }

        impl From<$type> for RuntimeName {
            fn from(identifier: $type) -> Self {
                identifier.0
            }
        }
    };
}

affinity_identity!(TenantId, "Tenant that owns an execution reservation.");
affinity_identity!(BindingId, "Immutable execution binding within a tenant.");
affinity_identity!(
    ProfileId,
    "Profile selected from the trusted deployment catalogue."
);
affinity_identity!(ModelId, "Model selected by an admitted runtime binding.");

affinity_identity!(RaySessionId, "A Ray cluster session identity.");
affinity_identity!(RayJobId, "A Ray job within a cluster session.");
affinity_identity!(RayActorId, "A Ray actor assigned to a specific job.");

/// A model can be reused only inside the same tenant and immutable binding.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Affinity {
    tenant: TenantId,
    binding: BindingId,
    profile: ProfileId,
    model: ModelId,
}

impl Affinity {
    /// Creates an affinity from trusted application and runtime catalogue
    /// identities.
    #[must_use]
    pub const fn new(
        tenant: TenantId,
        binding: BindingId,
        profile: ProfileId,
        model: ModelId,
    ) -> Self {
        Self {
            tenant,
            binding,
            profile,
            model,
        }
    }

    /// Returns the tenant that owns each reservation with this affinity.
    #[must_use]
    pub const fn tenant(&self) -> &TenantId {
        &self.tenant
    }

    /// Returns the immutable application binding.
    #[must_use]
    pub const fn binding(&self) -> &BindingId {
        &self.binding
    }

    /// Returns the configured worker profile.
    #[must_use]
    pub const fn profile(&self) -> &ProfileId {
        &self.profile
    }

    /// Returns the configured model.
    #[must_use]
    pub const fn model(&self) -> &ModelId {
        &self.model
    }
}

/// A runtime value that could not satisfy its domain invariants.
#[derive(Clone, Copy, Debug, Eq, Error, PartialEq)]
pub enum ModelError {
    /// A catalogue name was empty, too long or used forbidden characters.
    #[error("invalid runtime name")]
    InvalidName,
    /// The generation identifier was not a version 4 UUID.
    #[error("invalid worker generation")]
    InvalidWorkerId,
    /// A reservation requires host CPU and memory, and VRAM requires a GPU.
    #[error("invalid resource requirements")]
    InvalidResources,
}

affinity_identity!(
    RayJournalScope,
    "The deployment scope owning a Ray actor journal."
);
