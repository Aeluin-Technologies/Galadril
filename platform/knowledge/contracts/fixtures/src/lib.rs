//! Test-only synthetic direct integer calculation. No external authority.
#![forbid(unsafe_code)]
#![deny(missing_docs)]

use knowledge_contracts::*;

/// Deterministic reference profile.
pub const LIMITS: Limits = Limits {
    sites: 65_536,
    bytes: 64 * 1024 * 1024,
    roots: 65_536,
    per_writer: 65_536,
    per_route: 65_536,
    per_target: 65_536,
    per_row: 65_536,
    fan_out: 65_536,
    seed_mass: u64::MAX,
    edge_mass: u64::MAX,
    hops: 1024,
    iterations: 1024,
    comparisons: 100_000_000,
    selected: 65_536,
    draws: 65_536,
    calls: 1,
    transfers: 1,
    elapsed_micros: 60_000_000,
};

fn principal(tenant: &str, name: &str) -> Result<Principal, Refused> {
    Ok(Principal {
        tenant: Pin::new(tenant)?,
        actor: Pin::new(name)?,
        workload: Pin::new("workload")?,
        owner: Pin::new(name)?,
        installation: Pin::new(name)?,
        plugin: Pin::new("plugin-v1")?,
        workspace: Pin::new("workspace")?,
        ledger: Pin::new("ledger")?,
    })
}

/// Synthetic operation. Bind the roster using sites constructed for this
/// tenant.
///
/// # Errors
/// Returns refusal for malformed names.
pub fn context(
    purpose: Purpose,
    tenant: &str,
    scope: &str,
    profile: &str,
    operation: &str,
    cut: u64,
) -> Result<Context, Refused> {
    Ok(Context {
        tenant: Pin::new(tenant)?,
        partition: Partition::new([1; 32], [2; 32]).map_err(|_| Refused)?,
        operation: Pin::new(operation)?,
        scope: Pin::new(scope)?,
        cut,
        profile: Pin::new(profile)?,
        manifest: Pin::new("1")?,
        purpose,
        destination: "Private".parse().map_err(|_| Refused)?,
        requester: principal(tenant, "Requester")?,
        consumer: principal(tenant, "Consumer")?,
    })
}

fn symbol(name: &str) -> Result<SymbolRef, Refused> {
    Ok(ModuleVersion::new(
        "fixture".parse().map_err(|_| Refused)?,
        Version::new(1, 0, 0),
    )
    .reference(name.parse().map_err(|_| Refused)?))
}
fn endpoint(principal: Principal, name: &str) -> Result<Endpoint, Refused> {
    Ok(Endpoint {
        principal,
        deployment: Pin::new("deployment")?,
        port: symbol(name)?,
        meaning: symbol("Measure")?,
        unit: symbol("Unit")?,
        time: symbol("Time")?,
        representation: symbol("Integer")?,
        bounds: Bounds::new(i64::MIN, i64::MAX).ok_or(Refused)?,
        flow: Flow::new(Classification::Public),
    })
}
/// Create an exact synthetic occurrence in the default tenant "1".
///
/// # Errors
/// Returns refusal for unrepresentable fixture data.
pub fn site<P>(
    position: u32,
    role: Role,
    value: i64,
    payload: P,
) -> Result<Site<P>, Refused> {
    site_for("1", position, role, value, payload)
}
/// Create an occurrence in the chosen synthetic tenant.
///
/// # Errors
/// Returns refusal for malformed names.
pub fn site_for<P>(
    tenant: &str,
    position: u32,
    role: Role,
    value: i64,
    payload: P,
) -> Result<Site<P>, Refused> {
    let producer = endpoint(principal(tenant, "Producer")?, "Output")?;
    let consumer = endpoint(principal(tenant, "Consumer")?, "Input")?;
    let source = Identity::new(
        "Source".parse().map_err(|_| Refused)?,
        symbol("Input")?,
        &position.to_string(),
    )
    .map_err(|_| Refused)?;
    let target = Identity::new(
        "Target".parse().map_err(|_| Refused)?,
        symbol("Slot")?,
        &position.to_string(),
    )
    .map_err(|_| Refused)?;
    Ok(Site {
        position,
        role,
        value,
        payload,
        source: source.clone(),
        target,
        publication: Pin::new("publication")?,
        revision: Pin::new("revision")?,
        bytes: 1024,
        writers: vec![producer.principal.clone()],
        owners: vec![consumer.principal.clone()],
        roots: vec![source],
        route: Pin::new("route")?,
        producer,
        consumer,
        control: Flow::new(Classification::Public),
    })
}

struct Synthetic<'a, P> {
    context: &'a Context,
    sites: &'a [Site<P>],
    revoked: bool,
}
impl<P: Eq> Owner<P> for Synthetic<'_, P> {
    fn reserve(&self) -> Result<Manifest<'_, P>, Refused> {
        Ok(Manifest {
            context: self.context,
            sites: self.sites,
            clearance: Clearance::new(Classification::Restricted),
            ambient: Flow::new(Classification::Public),
            sink: Flow::new(Classification::Public),
            host: LIMITS,
            profile: LIMITS,
        })
    }

    fn matches_payload(&self, expected: &P, proposed: &P) -> bool {
        expected == proposed
    }

    fn approve(
        &self,
        _: &Context,
        _: &Site<P>,
        _: &Principal,
        _: Action,
    ) -> Result<Limits, Refused> {
        Ok(LIMITS)
    }

    fn fence(&self, _: &Context, _: &[Site<P>]) -> Result<(), Refused> {
        if self.revoked { Err(Refused) } else { Ok(()) }
    }
}
/// Exercise the real calculation with a synthetic owner and separate expected
/// roster.
///
/// # Errors
/// Returns refusal when admission fails.
pub fn run<P: Eq, T>(
    context: &Context,
    expected: &[Site<P>],
    proposed: &[Site<P>],
    f: impl FnOnce(&Admitted<'_, P>) -> T,
) -> Result<T, Refused> {
    calculate(
        Synthetic {
            context,
            sites: expected,
            revoked: false,
        },
        context,
        proposed,
        |admitted| Ok(f(admitted)),
    )
}
/// Withdraw permission at the final fence after the private calculation.
///
/// # Errors
/// Always refuses, dropping staged output.
pub fn run_revoked<P: Eq, T>(
    context: &Context,
    expected: &[Site<P>],
    proposed: &[Site<P>],
    f: impl FnOnce(&Admitted<'_, P>) -> T,
) -> Result<T, Refused> {
    calculate(
        Synthetic {
            context,
            sites: expected,
            revoked: true,
        },
        context,
        proposed,
        |admitted| Ok(f(admitted)),
    )
}

/// Supply independent evidence for a synthetic owner consumed by an engine
/// adapter. Setting revoked rejects the result at private acceptance.
pub fn owner<'a, P: Eq>(
    context: &'a Context,
    sites: &'a [Site<P>],
    revoked: bool,
) -> impl Owner<P> + 'a {
    Synthetic {
        context,
        sites,
        revoked,
    }
}
