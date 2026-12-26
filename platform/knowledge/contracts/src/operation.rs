use galadril_ontology::authorization::Computation;
use galadril_ontology::connection::Connection;

use crate::invariants::{advance, seal, settle, start};
use crate::limits::account;
use crate::{
    Bounds, Clearance, Context, Flow, Limits, Principal, Purpose, Refused,
    Role, Site,
};

/// Independently established, authenticated roster. An owner must resolve
/// it without consulting the caller-supplied proposal as a completeness
/// oracle.
pub struct Manifest<'a, P> {
    /// Authenticated canonical operation and deployment commitments.
    pub context: &'a Context,
    /// Exact canonical roster, complete even for negative membership.
    pub sites: &'a [Site<P>],
    /// Authenticated subject ceiling.
    pub clearance: Clearance,
    /// Partition, model, prior state, query, cache and selector labels.
    pub ambient: Flow,
    /// Actual private output label.
    pub sink: Flow,
    /// Reserved host-wide capacity.
    pub host: Limits,
    /// Approved calculation limits.
    pub profile: Limits,
}

/// Each decision is independent and bound to the exact site and context.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub enum Action {
    /// Read source under current permissions.
    Read,
    /// Producer approves this direct export.
    Export,
    /// Consumer approves this direct import.
    Import,
    /// Permit this exact transformation.
    Transform,
    /// Original writer may influence this role.
    Influence,
    /// Affected owner endorses this use.
    Endorse,
    /// Permit this private handoff.
    Handoff,
}

/// A trusted single-use host attempt. No callback grants external authority.
/// Reserve the entire operation once under a scoped journal. Cancellation,
/// refusal or unwinding must burn the reservation and discard staged work.
pub trait Owner<P> {
    /// Authenticate an independently established context, including exact
    /// mappings between typed payloads, integer values and GOL identities.
    /// Reserve quotas before reading, reject retries and unsupported mappings.
    /// Bound every roster and payload allocation before constructing the
    /// manifest.
    ///
    /// # Errors
    /// Deny incomplete, stale, unsupported or previously consumed operations.
    fn reserve(&self) -> Result<Manifest<'_, P>, Refused>;
    /// Verify canonical, immutable equality covering every discriminator,
    /// including direction, ordinals and value commitments. Identity-only
    /// equality is insufficient. Neither payload may use interior mutation.
    fn matches_payload(&self, expected: &P, proposed: &P) -> bool;
    /// Require a current, independently verified decision for this exact
    /// subject, action, role, direction, deployment, value and context.
    /// Include validity, revocation domain, route and principal limits.
    ///
    /// # Errors
    /// Missing or ambiguous decisions and cancellation are terminal.
    fn approve(
        &self,
        context: &Context,
        site: &Site<P>,
        subject: &Principal,
        action: Action,
    ) -> Result<Limits, Refused>;
    /// Serialize private acceptance with all authority mutations. Recheck
    /// the complete operation, including controls and discarded competitors.
    ///
    /// # Errors
    /// Fail on cancellation, stale or indeterminate rights, or no common
    /// fence.
    fn fence(
        &self,
        context: &Context,
        sites: &[Site<P>],
    ) -> Result<(), Refused>;
}

/// Borrowed private input to one trusted calculation. Never a release token.
pub struct Admitted<'a, P> {
    context: &'a Context,
    sites: &'a [Site<P>],
    limits: Limits,
}
impl<P> Admitted<'_, P> {
    /// Exact binding for use inside the operation.
    pub fn context(&self) -> &Context {
        self.context
    }

    /// Admitted operation.
    pub fn purpose(&self) -> Purpose {
        self.context.purpose
    }

    /// Full roster in contiguous positional order.
    pub fn sites(&self) -> &[Site<P>] {
        self.sites
    }

    /// Cumulative ceilings after all decisions.
    pub fn limits(&self) -> Limits {
        self.limits
    }
}

pub(crate) fn check_scalar(
    value: i64,
    producer: Bounds,
    consumer: Bounds,
) -> Result<(), Refused> {
    if !producer.contains(value) || !consumer.contains(value) {
        return Err(Refused);
    }
    Ok(())
}

fn unique<T: Ord>(values: &[T]) -> bool {
    !values.is_empty() &&
        values.windows(2).all(|pair| matches!(pair,[a,b] if a<b))
}

fn check_site<P>(context: &Context, site: &Site<P>) -> Result<(), Refused> {
    let allowed = match site.role {
        Role::Control => true,
        Role::Cohort(_) => context.purpose == Purpose::Cohort,
        _ => context.purpose == Purpose::Ranking,
    };
    if !allowed ||
        site.bytes == 0 ||
        !unique(&site.writers) ||
        !unique(&site.roots) ||
        !unique(&site.owners) ||
        site.consumer.principal != context.consumer
    {
        return Err(Refused);
    }
    if site.producer.principal.tenant != context.tenant ||
        site.writers
            .iter()
            .chain(&site.owners)
            .any(|p| p.tenant != context.tenant)
    {
        return Err(Refused);
    }
    check_scalar(site.value, site.producer.bounds, site.consumer.bounds)
}

fn compatible<P>(
    context: &Context,
    sites: &[Site<P>],
    flow: &Computation,
    sink: &Flow,
) -> Result<(), Refused> {
    let connection = Connection {
        purpose: match context.purpose {
            Purpose::Ranking => "Ranking",
            Purpose::Cohort => "Cohort",
        }
        .parse()
        .map_err(|_| Refused)?,
        destination: context.destination.clone(),
    };
    for site in sites {
        check_site(context, site)?;
        if !connection.accepts(
            &site.producer.gol(),
            &site.consumer.gol(),
            flow.current_label().map_err(|_| Refused)?,
        ) {
            return Err(Refused);
        }
    }
    flow.check_write(sink, &connection.destination, &connection.purpose)
        .map_err(|_| Refused)?;
    Ok(())
}

fn decisions<P>(
    owner: &impl Owner<P>,
    context: &Context,
    sites: &[Site<P>],
    mut limits: Limits,
) -> Result<Limits, Refused> {
    for site in sites {
        let mut require = |principal: &Principal,
                           action|
         -> Result<(), Refused> {
            limits = limits
                .intersect(owner.approve(context, site, principal, action)?);
            Ok(())
        };
        require(&context.requester, Action::Read)?;
        if context.consumer != context.requester {
            require(&context.consumer, Action::Read)?;
        }
        require(&site.producer.principal, Action::Export)?;
        require(&site.consumer.principal, Action::Import)?;
        require(&context.consumer, Action::Transform)?;
        for writer in &site.writers {
            require(writer, Action::Influence)?;
        }
        for target in &site.owners {
            require(target, Action::Endorse)?;
        }
        require(&context.consumer, Action::Handoff)?;
    }
    Ok(limits)
}

/// Consume an owner attempt and stage exactly one trusted private operation.
/// No callback may perform effects, persist data or retain protected inputs.
/// The host enforces cumulative runtime accounting and authenticates all
/// proposals before calling this structural comparison.
///
/// # Errors
/// Return a uniform refusal on any mismatch, failed decision, failed flow
/// check, incomplete calculation, exceeded ceiling or failed final fence.
pub fn calculate<P: Eq, T>(
    owner: impl Owner<P>,
    context: &Context,
    sites: &[Site<P>],
    stage: impl FnOnce(&Admitted<'_, P>) -> Result<T, Refused>,
) -> Result<T, Refused> {
    let manifest = owner.reserve()?;
    let expected = manifest.sites;
    let pinned = manifest.context;
    let limits = manifest.host.intersect(manifest.profile);
    let mut flow =
        Computation::from_inputs(manifest.clearance, manifest.ambient)
            .map_err(|_| Refused)?;
    preflight(expected, limits)?;
    preflight(sites, limits)?;
    for site in expected {
        for label in [&site.control, &site.producer.flow, &site.consumer.flow]
        {
            flow.observe(label).map_err(|_| Refused)?;
        }
    }
    if context != pinned ||
        pinned.requester.tenant != pinned.tenant ||
        pinned.consumer.tenant != pinned.tenant ||
        expected.len() != sites.len() ||
        !expected.iter().any(|s| s.role == Role::Control)
    {
        return Err(Refused);
    }
    let limits = decisions(&owner, pinned, expected, limits)?;
    let mut progress = start();
    for (approved, proposal) in expected.iter().zip(sites) {
        let exact = approved == proposal &&
            owner.matches_payload(&approved.payload, &proposal.payload);
        if !advance(
            &mut progress,
            approved.position,
            exact,
            approved.role == Role::Control,
        ) {
            return Err(Refused);
        }
    }
    let required = u32::try_from(expected.len()).map_err(|_| Refused)?;
    let writable = compatible(pinned, expected, &flow, &manifest.sink).is_ok();
    let accounted = writable && account(expected, limits).is_ok();
    if !seal(&mut progress, required, writable, accounted) {
        return Err(Refused);
    }
    let output = stage(&Admitted {
        context: pinned,
        sites: expected,
        limits,
    })?;
    if !settle(&mut progress, owner.fence(pinned, expected).is_ok()) {
        return Err(Refused);
    }
    drop(owner);
    Ok(output)
}

fn preflight<P>(sites: &[Site<P>], limits: Limits) -> Result<(), Refused> {
    const MAX_SITES: usize = 65_536;
    if sites.len() > MAX_SITES ||
        u64::try_from(sites.len()).map_err(|_| Refused)? > limits.sites
    {
        return Err(Refused);
    }
    let mut remaining = 3 * MAX_SITES;
    let mut bytes = limits.bytes;
    for site in sites {
        bytes = bytes.checked_sub(site.bytes).ok_or(Refused)?;
        for count in [site.writers.len(), site.owners.len(), site.roots.len()]
        {
            remaining = remaining.checked_sub(count).ok_or(Refused)?;
        }
    }
    Ok(())
}
