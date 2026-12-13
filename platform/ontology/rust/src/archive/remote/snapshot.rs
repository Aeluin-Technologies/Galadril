//! Tenant-bound reads and authorization against one immutable snapshot.

use std::io;

#[cfg(feature = "export")]
use super::RemoteDescriptionError;
use super::contract::Artifact;
use super::s3::Source;
use super::store::{Window, within};
use super::{Generation, PublicationProvenance, RemoteError, RemoteStore};
use crate::archive::{
    ArchiveError, ArchivePin, ArchiveReader, Direction,
    InvariantContractError, Symbol,
};
use crate::authorization::{Access, PermissionProvider, TrustedRuntime};

fn map_archive(error: ArchiveError) -> RemoteError {
    if let ArchiveError::Io(error) = error {
        return match error.kind() {
            io::ErrorKind::TimedOut => RemoteError::Timeout,
            io::ErrorKind::NotFound => RemoteError::Missing,
            io::ErrorKind::InvalidData => RemoteError::Integrity,
            _ => RemoteError::Unavailable,
        };
    }
    RemoteError::Integrity
}

/// An archive handle whose generation, tenant, and use window are fixed.
pub struct RemoteArchive {
    pin: ArchivePin,
    reader: ArchiveReader<Source>,
    generation: Generation,
    tenant: Box<str>,
    lifetime: Window,
    provenance: Option<PublicationProvenance>,
}

impl RemoteArchive {
    pub(super) async fn open(
        store: &RemoteStore,
        artifact: Artifact,
        lifetime: Window,
    ) -> Result<Self, RemoteError> {
        let generation = artifact.id;
        let provenance = artifact.provenance.clone();
        let pin = ArchivePin(artifact.pin);
        let reader = ArchiveReader::open_async(
            Source::new(store, artifact, lifetime),
            pin,
        )
        .await
        .map_err(map_archive)?;
        Ok(Self {
            pin,
            reader,
            generation,
            tenant: store.tenant.clone(),
            lifetime,
            provenance,
        })
    }

    /// Returns the trusted manifest's SHA-256 pin for the GOLC header.
    #[must_use]
    pub fn archive_sha256(&self) -> [u8; 32] {
        self.pin.0
    }

    /// Reports whether the original reader window still permits operations.
    ///
    /// Hosts may reopen an active generation after expiration. Each operation
    /// also enforces the window because this observation can become stale.
    #[must_use]
    pub fn is_live(&self) -> bool {
        self.lifetime.live()
    }

    /// Borrows artifact pins for independent verification by the trusted host.
    #[must_use]
    pub fn versions(&self) -> &crate::authorization::Versions {
        self.reader.versions()
    }

    /// Loads private verified requirements for a trusted runtime resolver.
    ///
    /// # Errors
    ///
    /// Returns an error if the reader window expires or archive storage
    /// cannot supply verified route metadata for the resolver.
    pub async fn requirements(
        &self,
        route: &crate::authorization::Route,
    ) -> Result<
        std::collections::BTreeMap<
            crate::authorization::Route,
            crate::authorization::Descriptor,
        >,
        RemoteError,
    > {
        within(self.lifetime, async {
            self.reader.requirements(route).await.map_err(map_archive)
        })
        .await
    }

    /// Checks current obligations without granting an effect capability.
    /// The trusted host must retain its effect boundary through actual I/O.
    pub async fn authorize(
        &self,
        access: &Access,
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> crate::authorization::Decision {
        use crate::authorization::{Decision, Denial};
        match self.authorize_checked(access, runtime, provider).await {
            Ok(Decision::Allow) => Decision::Allow,
            _ => Decision::Deny(Denial::Runtime),
        }
    }

    /// Returns storage errors and policy decisions for trusted host
    /// diagnostics.
    ///
    /// Do not disclose denial categories or storage errors to callers that
    /// lack access to the underlying artifact.
    ///
    /// # Errors
    ///
    /// Returns an error if the reader window expires or policy records
    /// cannot be read or verified. Tenant and policy denials are decisions
    /// in a successful result.
    pub async fn authorize_checked(
        &self,
        access: &Access,
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> Result<crate::authorization::Decision, RemoteError> {
        use crate::authorization::{Decision, Denial};
        if !self.owns(access) {
            return Ok(Decision::Deny(Denial::Runtime));
        }
        within(self.lifetime, async {
            self.reader
                .authorization_decision(access, runtime, provider)
                .await
                .map_err(map_archive)
        })
        .await
    }

    /// Releases authorized metadata only within this generation's use window.
    #[cfg(feature = "export")]
    pub async fn describe(
        &self,
        projection: &crate::export::Projection,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
    ) -> Option<crate::export::SymbolDescription> {
        self.describe_checked(projection, runtime, provider)
            .await
            .ok()
    }

    /// Separates an expired reader from a denied or unavailable projection.
    ///
    /// # Errors
    ///
    /// Returns [`RemoteDescriptionError::Archive`] if the reader window
    /// expires, or [`RemoteDescriptionError::Projection`] if any selection
    /// has another tenant or its metadata cannot be authorized or projected.
    #[cfg(feature = "export")]
    pub async fn describe_checked(
        &self,
        projection: &crate::export::Projection,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
    ) -> Result<crate::export::SymbolDescription, RemoteDescriptionError> {
        self.describe_projection(projection, runtime, provider, false)
            .await
    }

    /// Requires the full entity or relation in this live tenant-bound reader.
    ///
    /// # Errors
    ///
    /// Rejects expired readers, foreign selections and incomplete metadata.
    #[cfg(feature = "export")]
    pub async fn describe_instance_checked(
        &self,
        projection: &crate::export::Projection,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
    ) -> Result<crate::export::SymbolDescription, RemoteDescriptionError> {
        self.describe_projection(projection, runtime, provider, true)
            .await
    }

    #[cfg(feature = "export")]
    async fn describe_projection(
        &self,
        projection: &crate::export::Projection,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
        complete: bool,
    ) -> Result<crate::export::SymbolDescription, RemoteDescriptionError> {
        if !self.owns(&projection.root.access) ||
            !projection
                .definitions
                .values()
                .all(|selection| self.owns(&selection.access))
        {
            return Err(RemoteDescriptionError::Projection(
                crate::export::ExportError::Unavailable,
            ));
        }
        within(self.lifetime, async {
            Ok(if complete {
                self.reader
                    .describe_instance_checked(projection, runtime, provider)
                    .await
            } else {
                self.reader
                    .describe_checked(projection, runtime, provider)
                    .await
            })
        })
        .await
        .map_err(RemoteDescriptionError::Archive)?
        .map_err(RemoteDescriptionError::Projection)
    }

    /// Admits an effect while this snapshot is live. Once admitted, storage
    /// work is not cancelled at expiry: its outcome must retain its label
    /// even when the backend has already committed a mutation.
    ///
    /// The host binds the callback to the authorized resource and destination
    /// and supplies the trusted input provenance.
    ///
    /// # Errors
    ///
    /// Returns a denial if the tenant or reader fails admission, the archived
    /// route cannot be resolved, or an authority or flow obligation fails.
    /// A callback failure is kept in the receipt for separately authorized
    /// observation.
    pub async fn perform<T, E, F: Future<Output = Result<T, E>>>(
        &self,
        access: &Access,
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
        effect: impl FnOnce() -> F,
    ) -> Result<
        crate::authorization::EffectReceipt<T>,
        crate::authorization::EffectError,
    > {
        use crate::authorization::{Denial, EffectError};
        if !self.owns(access) || !self.lifetime.live() {
            return Err(EffectError::Denied(Denial::Runtime));
        }
        self.reader
            .perform(access, runtime, provider, || async {
                if !self.lifetime.live() {
                    return Err(EffectError::Unavailable);
                }
                effect().await.map_err(|_| EffectError::Unavailable)
            })
            .await
    }

    /// Rechecks the receipt's tenant and live read policies before disclosure.
    ///
    /// # Errors
    ///
    /// Returns an error if this reader cannot authorize observation of the
    /// receipt, including a tenant mismatch, unavailable observation route,
    /// failed policy check, or expired reader window. The inner result is
    /// the protected outcome of the effect.
    pub async fn inspect<'a, T>(
        &self,
        receipt: &'a crate::authorization::EffectReceipt<T>,
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> Result<
        &'a Result<T, crate::authorization::EffectError>,
        crate::authorization::EffectError,
    > {
        use crate::authorization::{Denial, EffectError};
        if receipt.tenant() != self.tenant.as_ref() {
            return Err(EffectError::Denied(Denial::Runtime));
        }
        within(self.lifetime, async {
            Ok(self.reader.inspect(receipt, runtime, provider).await)
        })
        .await
        .map_err(|_| EffectError::Unavailable)?
    }

    /// Projects an authorized schema within this generation's use window.
    ///
    /// # Errors
    ///
    /// Returns [`crate::export::ExportError::Unavailable`] if the root tenant
    /// differs or the reader window expires. The projection can also fail
    /// authorization, archive reads, or schema representation checks.
    #[cfg(feature = "export")]
    pub async fn export_schema(
        &self,
        request: &crate::export::ExportRequest<'_>,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
    ) -> Result<crate::export::SchemaDocument, crate::export::ExportError>
    {
        if !self.owns(&request.projection.root.access) {
            return Err(crate::export::ExportError::Unavailable);
        }
        within(self.lifetime, async {
            Ok(self.reader.export_schema(request, runtime, provider).await)
        })
        .await
        .map_err(|_| crate::export::ExportError::Unavailable)?
    }

    /// Validates a candidate against fresh permissions and GOL obligations.
    ///
    /// # Errors
    ///
    /// Returns an error if the tenant, reader window, or permissions prevent
    /// validation, if the schema cannot be projected, or if the candidate
    /// violates the structural or host business contract.
    #[cfg(feature = "export")]
    pub async fn validate_proposal(
        &self,
        request: &crate::export::ExportRequest<'_>,
        proposal: &serde_json::Value,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
        business: &(impl crate::export::GolValidator + Sync),
    ) -> Result<(), crate::export::ExportError> {
        if !self.owns(&request.projection.root.access) {
            return Err(crate::export::ExportError::Unavailable);
        }
        within(self.lifetime, async {
            Ok(self
                .reader
                .validate_proposal(
                    request, proposal, runtime, provider, business,
                )
                .await)
        })
        .await
        .map_err(|_| crate::export::ExportError::Unavailable)?
    }

    /// Keeps schema metadata and a concrete write instance independently
    /// gated.
    ///
    /// # Errors
    ///
    /// Returns an error if either access belongs to another tenant, the
    /// reader expires, projection or concrete write authorization fails, or
    /// the candidate violates the schema or host business constraints.
    #[cfg(feature = "export")]
    pub async fn validate_proposal_for(
        &self,
        request: &crate::export::ExportRequest<'_>,
        proposal: &serde_json::Value,
        write: &Access,
        runtime: &(impl TrustedRuntime + Sync),
        provider: &(impl PermissionProvider + Sync),
        business: &(impl crate::export::GolValidator + Sync),
    ) -> Result<(), crate::export::ExportError> {
        if !self.owns(&request.projection.root.access) || !self.owns(write) {
            return Err(crate::export::ExportError::Unavailable);
        }
        within(self.lifetime, async {
            Ok(self
                .reader
                .validate_proposal_for(
                    request, proposal, write, runtime, provider, business,
                )
                .await)
        })
        .await
        .map_err(|_| crate::export::ExportError::Unavailable)?
    }

    /// Returns the immutable generation attested by the manifest.
    #[must_use]
    pub fn generation(&self) -> Generation {
        self.generation
    }

    /// Borrows private provenance pinned by this handle's exact manifest
    /// entry.
    #[must_use]
    pub fn provenance(&self) -> Option<&PublicationProvenance> {
        self.provenance.as_ref()
    }

    /// Loads bounded invariant metadata under this snapshot's live gate.
    ///
    /// The result is for trusted validation code and must not be returned to
    /// clients. Admission and a passing invariant do not authorize a mutation.
    pub async fn invariant_contract(
        &self,
        access: &Access,
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> Option<crate::validation::Contract> {
        self.invariant_contract_checked(access, runtime, provider)
            .await
            .ok()
    }

    /// Loads invariant metadata while retaining the exact policy or storage
    /// failure.
    ///
    /// Denial and archive categories are private to the trusted host.
    ///
    /// # Errors
    ///
    /// Returns a denial when the requested read or write is outside the
    /// tenant or is not authorized. Returns an archive error if the reader
    /// expires or the required invariant definition cannot be verified.
    pub async fn invariant_contract_checked(
        &self,
        access: &Access,
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> Result<crate::validation::Contract, InvariantContractError<RemoteError>>
    {
        if !self.owns(access) {
            return Err(InvariantContractError::Denied(
                crate::authorization::Denial::Runtime,
            ));
        }
        within(self.lifetime, async {
            Ok(self
                .reader
                .invariant_contract_checked(access, runtime, provider)
                .await)
        })
        .await
        .map_err(InvariantContractError::Archive)?
        .map_err(|error| match error {
            InvariantContractError::Denied(reason) => {
                InvariantContractError::Denied(reason)
            },
            InvariantContractError::Archive(error) => {
                InvariantContractError::Archive(map_archive(error))
            },
        })
    }

    /// Returns the exact record after current authorization.
    pub async fn read(
        &self,
        access: &Access,
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> Option<Symbol> {
        if !self.owns(access) {
            return None;
        }
        self.run(self.reader.read(access, runtime, provider)).await
    }

    /// Releases a projection only when every requested item is authorized.
    pub async fn project(
        &self,
        items: &[Access],
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> Option<Vec<Symbol>> {
        if !items.iter().all(|item| self.owns(item)) {
            return None;
        }
        self.run(self.reader.project(items, runtime, provider))
            .await
    }

    /// Returns only the authorized symbols from the supplied candidates.
    pub async fn discover(
        &self,
        candidates: &[Access],
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> Option<Vec<Symbol>> {
        if !candidates.iter().all(|item| self.owns(item)) {
            return None;
        }
        self.run(self.reader.discover(candidates, runtime, provider))
            .await
    }

    /// Checks the anchor and every returned endpoint on this generation.
    pub async fn links(
        &self,
        anchor: &Access,
        candidates: &[Access],
        direction: Direction,
        runtime: &impl TrustedRuntime,
        provider: &impl PermissionProvider,
    ) -> Option<Vec<Symbol>> {
        if !self.owns(anchor) || !candidates.iter().all(|item| self.owns(item))
        {
            return None;
        }
        self.run(
            self.reader
                .links(anchor, candidates, direction, runtime, provider),
        )
        .await
    }

    fn owns(&self, access: &Access) -> bool {
        access.instance.tenant.as_ref() == self.tenant.as_ref()
    }

    async fn run<T>(
        &self,
        request: impl Future<Output = Option<T>>,
    ) -> Option<T> {
        match within(self.lifetime, async { Ok(request.await) }).await {
            Ok(value) => value,
            Err(error) => {
                tracing::debug!(event.name = "gol.remote.snapshot_unavailable", reason = ?error);
                None
            },
        }
    }
}
