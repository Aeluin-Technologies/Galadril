//! Protect the boundary between private host decisions and structural checks.

use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{BindingContext, Error, Key, Kind, Ref};
use galadril_ontology::instance::{
    DefinitionPin, Instance, InstanceReference, valid_instance_id,
    validate_with_definitions,
};

use crate::Model;

/// Host-resolved immutable definition and decision scope. The issuer binds
/// the installation, workspace, owner and collection injectively.
pub struct Manifest {
    /// Pinned proposition namespace supplied by the approved host model.
    pub model: galadril_ontology::SymbolRef,
    /// Exact host manifest reference keyed by the local canonical symbol.
    pub definition: Ref,
    /// Independently authenticated GOL publication for this definition.
    pub pin: DefinitionPin,
    /// Owner workspace.
    pub workspace: Key,
    /// Owner installation.
    pub installation: Key,
    /// Current authority context, approved profile and closed cut.
    pub context: BindingContext,
}

/// An active endpoint resolved in the same authenticated transaction.
pub struct Target {
    /// Exact endpoint at the requested cut.
    pub address: Ref,
    /// Endpoint's independently established definition.
    pub pin: DefinitionPin,
}

/// Live host operations over an authenticated model. No permission is
/// implied by a matching name, digest, manifest or previous decision.
pub trait Host {
    /// Check the exact proposal, complete manifest, cut, publication,
    /// capabilities, current rights and external obligations. The first call
    /// (None) precedes validation. The second includes every endpoint in GOL
    /// reference order. Check value, control, document and absence obligations
    /// even when the endpoint set is empty.
    ///
    /// # Errors
    /// Refuse unresolved handles, incomplete partitions and stale authority.
    fn check(
        &self,
        manifest: &Manifest,
        address: &Ref,
        instance: &Instance,
        resolved: Option<&[Target]>,
    ) -> Result<(), Error>;

    /// Resolve an exact, admitted, active target at the manifest cut.
    ///
    /// # Errors
    /// Refuse foreign, stale, unavailable, unauthorized or ambiguous targets.
    fn resolve(
        &self,
        manifest: &Manifest,
        link: &InstanceReference,
    ) -> Result<Target, Error>;
}

/// A complete checked input for private reasoning. Recheck authority before
/// any subsequent effect, including output, persistence and cache reuse.
pub struct Checked<'a> {
    manifest: &'a Manifest,
    address: &'a Ref,
    instance: &'a Instance,
    links: Vec<(InstanceReference, Ref)>,
}

impl Checked<'_> {
    /// Exact object address.
    pub fn address(&self) -> &Ref {
        self.address
    }

    /// Scoped publication and decision context used for this check.
    pub fn manifest(&self) -> &Manifest {
        self.manifest
    }

    /// Original protected values, including qualifiers and evidence.
    pub fn instance(&self) -> &Instance {
        self.instance
    }

    /// Named occurrences and resolved revisions in GOL reference order.
    pub fn links(&self) -> &[(InstanceReference, Ref)] {
        &self.links
    }
}

impl Model {
    /// Check one complete active row against the bundled GOL schema,
    /// approved host manifest and independently resolved typed endpoints.
    /// This read adapter performs no lifecycle transition or publication.
    ///
    /// # Errors
    /// Refuse invalid values, wrong scope, missing rights, partial tuples
    /// and stale or substituted definition and endpoint bindings.
    pub fn admit<'a>(
        &self,
        manifest: &'a Manifest,
        address: &'a Ref,
        instance: &'a Instance,
        host: &impl Host,
    ) -> Result<Checked<'a>, Error> {
        host.check(manifest, address, instance, None)?;
        verify_scope(manifest, address, instance)?;
        let owner = manifest.pin.target().map_err(|_| Error::InvalidTuple)?;
        let schema = self.schema(&owner)?;
        if manifest.pin.sha256 != self.digest() ||
            address.kind() != schema.kind
        {
            return Err(Error::Conflict);
        }
        manifest
            .pin
            .check(&schema.description)
            .map_err(|_| Error::InvalidTuple)?;
        let checked = validate_with_definitions(
            &instance.body,
            &schema.description,
            &schema.contract,
            &self.definitions,
        )
        .map_err(|_| Error::InvalidTuple)?;
        check_handles(address, instance)?;
        // GOL limits reference occurrences. The host separately bounds the
        // number of distinct identities before resolving any endpoint.
        let identities = checked
            .references
            .iter()
            .map(|link| &link.instance_id)
            .collect::<BTreeSet<_>>();
        if identities.len() > 64 {
            return Err(Error::Budget);
        }
        let mut targets = Vec::with_capacity(checked.references.len());
        let mut resolved = BTreeMap::new();
        for link in &checked.references {
            let target = host.resolve(manifest, link)?;
            self.check_endpoint(manifest, link, &target)?;
            if resolved
                .insert(&link.instance_id, target.address.clone())
                .is_some_and(|prior| prior != target.address)
            {
                return Err(Error::Conflict);
            }
            targets.push(target);
        }
        host.check(manifest, address, instance, Some(&targets))?;
        let links = checked
            .references
            .into_iter()
            .zip(targets.into_iter().map(|target| target.address))
            .collect();
        Ok(Checked {
            manifest,
            address,
            instance,
            links,
        })
    }

    fn check_endpoint(
        &self,
        manifest: &Manifest,
        link: &InstanceReference,
        target: &Target,
    ) -> Result<(), Error> {
        let address = &target.address;
        let pin = &target.pin;
        let schema = self.schema(&link.target)?;
        pin.check(&schema.description)
            .map_err(|_| Error::InvalidTuple)?;
        if address.tenant() != manifest.definition.tenant() ||
            address.issuer() != manifest.definition.issuer() ||
            address.kind() != schema.kind ||
            address.key() != link.instance_id ||
            !address.revision().parse::<u64>().is_ok_and(|n| {
                n != 0 && n.to_string() == address.revision()
            }) ||
            pin.source_revision != manifest.pin.source_revision ||
            pin.generation != manifest.pin.generation ||
            pin.sha256 != self.digest()
        {
            return Err(Error::Scope);
        }
        Ok(())
    }
}

fn verify_scope(
    manifest: &Manifest,
    address: &Ref,
    row: &Instance,
) -> Result<(), Error> {
    let owner = &manifest.definition;
    if owner.kind() != Kind::Definition ||
        owner.key() != manifest.pin.symbol ||
        owner.tenant() != manifest.context.tenant.as_str() ||
        owner.tenant() != address.tenant() ||
        owner.issuer() != address.issuer() ||
        address.tenant() != row.tenant_id ||
        address.key() != row.instance_id ||
        address.revision() != row.revision.to_string() ||
        row.revision == 0 ||
        row.state != "active" ||
        row.actor_id.trim().is_empty() ||
        !valid_instance_id(&row.instance_id) ||
        manifest.workspace.as_str() != row.workspace_id ||
        manifest.installation.as_str() != row.installation_id ||
        manifest.pin != row.definition
    {
        return Err(Error::Scope);
    }
    Ok(())
}

fn check_handles(address: &Ref, row: &Instance) -> Result<(), Error> {
    let fields = &row.body.fields;
    if fields.get("objectId").and_then(serde_json::Value::as_str) !=
        Some(address.key())
    {
        return Err(Error::Conflict);
    }
    match address.kind() {
        Kind::Assertion
            if !matches!(
                fields.get("attitude").and_then(serde_json::Value::as_str),
                Some("Support" | "Refute")
            ) =>
        {
            Err(Error::InvalidTuple)
        },
        Kind::Event | Kind::DerivedKnowledge => {
            let name = if address.kind() == Kind::Event {
                "participants"
            } else {
                "premises"
            };
            if fields
                .get(name)
                .and_then(serde_json::Value::as_array)
                .is_none_or(Vec::is_empty)
            {
                return Err(Error::InvalidTuple);
            }
            Ok(())
        },
        _ => Ok(()),
    }
}

impl Checked<'_> {
    /// Compare an independently admitted standard EvidenceRevision with this
    /// assertion or hypothesis. GOL owns the revision decoder, sequencing and
    /// assessment. This correspondence check grants no origin or proof status.
    ///
    /// # Errors
    /// Rejects different models, propositions, intervals and attitudes.
    pub fn check_contribution(
        &self,
        contribution: &galadril_ontology::knowledge::Revision,
    ) -> Result<(), Error> {
        use galadril_ontology::knowledge::Attitude;

        let fields = &self.instance.body.fields;
        let text =
            |name: &str| fields.get(name).and_then(serde_json::Value::as_str);
        let sign = match (self.address.kind(), text("attitude")) {
            (Kind::Assertion, Some("Support")) => Attitude::Support,
            (Kind::Assertion, Some("Refute")) => Attitude::Refute,
            (Kind::Hypothesis, None) => Attitude::Hypothesis,
            _ => return Err(Error::InvalidTuple),
        };
        let row = contribution.assertion();
        let (start, end) = row.validity().bounds();
        let statement = contribution.statement();
        if statement.model() != &self.manifest.model ||
            text("statementId") != Some(statement.id().to_string().as_str()) ||
            text("startMicros") != Some(start.0.to_string().as_str()) ||
            text("endMicros") != Some(end.0.to_string().as_str()) ||
            row.attitude() != sign
        {
            return Err(Error::Conflict);
        }
        Ok(())
    }
}
