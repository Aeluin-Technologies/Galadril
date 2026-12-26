use std::collections::{BTreeMap, BTreeSet};

use crate::{Refused, Role, Site};

/// Finite cumulative ceilings. The engine must also enforce its runtime and
/// lower limits.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Limits {
    /// Total sites including controls.
    pub sites: u64,
    /// Canonical encoded input bytes.
    pub bytes: u64,
    /// Distinct root identities.
    pub roots: u64,
    /// Occurrences for each writer.
    pub per_writer: u64,
    /// Occurrences for each direct route.
    pub per_route: u64,
    /// Contributions per target.
    pub per_target: u64,
    /// Contributions per source.
    pub per_row: u64,
    /// Outgoing directed incidences per source.
    pub fan_out: u64,
    /// Total unnormalized integer seed mass.
    pub seed_mass: u64,
    /// Total unnormalized integer link mass.
    pub edge_mass: u64,
    /// Propagation hops.
    pub hops: u64,
    /// Iterations including residual evaluations.
    pub iterations: u64,
    /// Work comparisons.
    pub comparisons: u64,
    /// Eligible candidates or selected rows.
    pub selected: u64,
    /// Joint draws.
    pub draws: u64,
    /// Model calls.
    pub calls: u64,
    /// Private handoffs.
    pub transfers: u64,
    /// Elapsed microseconds.
    pub elapsed_micros: u64,
}

impl Limits {
    /// Intersect host, profile, principal and route caps without widening.
    #[must_use]
    pub fn intersect(self, other: Self) -> Self {
        Self {
            sites: self.sites.min(other.sites),
            bytes: self.bytes.min(other.bytes),
            roots: self.roots.min(other.roots),
            per_writer: self.per_writer.min(other.per_writer),
            per_route: self.per_route.min(other.per_route),
            per_target: self.per_target.min(other.per_target),
            per_row: self.per_row.min(other.per_row),
            fan_out: self.fan_out.min(other.fan_out),
            seed_mass: self.seed_mass.min(other.seed_mass),
            edge_mass: self.edge_mass.min(other.edge_mass),
            hops: self.hops.min(other.hops),
            iterations: self.iterations.min(other.iterations),
            comparisons: self.comparisons.min(other.comparisons),
            selected: self.selected.min(other.selected),
            draws: self.draws.min(other.draws),
            calls: self.calls.min(other.calls),
            transfers: self.transfers.min(other.transfers),
            elapsed_micros: self.elapsed_micros.min(other.elapsed_micros),
        }
    }
}

fn charge(total: &mut u64, cost: u64, cap: u64) -> Result<(), Refused> {
    *total = total
        .checked_add(cost)
        .filter(|n| *n <= cap)
        .ok_or(Refused)?;
    Ok(())
}

pub(crate) fn account<P>(
    sites: &[Site<P>],
    limits: Limits,
) -> Result<(), Refused> {
    let mut roots = BTreeSet::new();
    let mut writers = BTreeMap::new();
    let mut targets = BTreeMap::new();
    let mut routes = BTreeMap::new();
    let mut rows = BTreeMap::new();
    let mut fan_out = BTreeMap::new();
    let (mut bytes, mut seeds, mut edges, mut candidates, mut draws) =
        (0, 0, 0, 0, 0);
    if u64::try_from(sites.len()).map_err(|_| Refused)? > limits.sites ||
        limits.transfers == 0 ||
        limits.elapsed_micros == 0
    {
        return Err(Refused);
    }
    for site in sites {
        charge(&mut bytes, site.bytes, limits.bytes)?;
        for root in &site.roots {
            roots.insert(root);
            if u64::try_from(roots.len()).map_err(|_| Refused)? > limits.roots
            {
                return Err(Refused);
            }
        }
        for writer in &site.writers {
            charge(writers.entry(writer).or_default(), 1, limits.per_writer)?;
        }
        charge(routes.entry(&site.route).or_default(), 1, limits.per_route)?;
        charge(
            targets.entry(&site.target).or_default(),
            1,
            limits.per_target,
        )?;
        charge(rows.entry(&site.source).or_default(), 1, limits.per_row)?;
        match site.role {
            Role::Candidate => charge(&mut candidates, 1, limits.selected)?,
            Role::Seed => charge(
                &mut seeds,
                u64::try_from(site.value).map_err(|_| Refused)?,
                limits.seed_mass,
            )?,
            Role::Link => {
                charge(
                    &mut edges,
                    u64::try_from(site.value).map_err(|_| Refused)?,
                    limits.edge_mass,
                )?;
                charge(
                    fan_out.entry(&site.source).or_default(),
                    1,
                    limits.fan_out,
                )?;
            },
            Role::Cohort(crate::CohortRole::Draw) => {
                charge(&mut draws, 1, limits.draws)?
            },
            _ => {},
        }
    }
    Ok(())
}
