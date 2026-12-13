//! Live, approved presentation and Marketplace release views.

use galadril_ontology::archive::remote::Generation;
use galadril_registry::domain::frontend::{
    FrontendDescriptor, FrontendPermission,
};
use galadril_registry::domain::marketplace::{
    InstallationValues, MarketplaceDescriptor,
};
use serde::Serialize;
use uuid::Uuid;

use crate::application::usecases::authorization::Permission;

impl From<FrontendPermission> for Permission {
    fn from(permission: FrontendPermission) -> Self {
        match permission {
            FrontendPermission::View => Self::View,
            FrontendPermission::Ingest => Self::Ingest,
            FrontendPermission::Manage => Self::Manage,
        }
    }
}

/// The live, exact Registry release and its approved frontend descriptor.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct FrontendRelease {
    pub(crate) capability_id: String,
    pub(crate) version: String,
    #[serde(serialize_with = "serialize_revision")]
    pub(crate) revision: Uuid,
    #[serde(serialize_with = "serialize_revision")]
    pub(crate) installation_id: Uuid,
    pub(crate) installation_version: String,
    #[serde(skip)]
    pub(crate) ontology_generation: Option<Generation>,
    pub(crate) frontend: FrontendDescriptor,
    #[serde(skip)]
    pub(crate) installation: Option<InstallationValues>,
}

/// Tenant activation state for one operator-approved Marketplace entry.
#[derive(Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum MarketplaceState {
    Available,
    Active,
    Disabled,
    Unapproved,
}

/// One version published by the deployment's operator-approved catalog.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct MarketplaceRelease {
    pub(crate) capability_id: String,
    pub(crate) version: String,
    #[serde(
        serialize_with = "serialize_optional_revision",
        skip_serializing_if = "Option::is_none"
    )]
    pub(crate) revision: Option<Uuid>,
    #[serde(
        serialize_with = "serialize_optional_revision",
        skip_serializing_if = "Option::is_none"
    )]
    pub(crate) installation_id: Option<Uuid>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) installation_version: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) release_sha256: Option<String>,
    pub(crate) state: MarketplaceState,
    pub(crate) marketplace: MarketplaceDescriptor,
    #[serde(skip)]
    pub(crate) installation: Option<InstallationValues>,
}

/// A Marketplace release and the caller's authority to manage its activation.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct MarketplaceEntry {
    #[serde(flatten)]
    pub(crate) release: MarketplaceRelease,
    pub(crate) can_manage: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub(crate) parameters: Option<InstallationValues>,
}

impl MarketplaceRelease {
    /// Projects configuration only to a live tenant administrator.
    pub(crate) fn for_actor(mut self, can_manage: bool) -> MarketplaceEntry {
        let can_manage =
            can_manage && self.state != MarketplaceState::Unapproved;
        let parameters = if can_manage {
            self.installation.take()
        } else {
            None
        };
        MarketplaceEntry {
            can_manage,
            release: self,
            parameters,
        }
    }
}

fn serialize_revision<S: serde::Serializer>(
    revision: &Uuid,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    serializer.collect_str(revision)
}

fn serialize_optional_revision<S: serde::Serializer>(
    revision: &Option<Uuid>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    match revision {
        Some(revision) => serialize_revision(revision, serializer),
        None => serializer.serialize_none(),
    }
}
