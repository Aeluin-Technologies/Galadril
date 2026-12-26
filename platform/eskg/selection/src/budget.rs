use std::time::{Duration, Instant};

use eskg_associative::Profile;
use eskg_core::{Cancellation, Error};
use knowledge_contracts::Limits;

/// The host provides an isolated wall-clock allocation. A local timeout
/// burns this attempt, including all staging work already performed.
pub(crate) struct Guard<'a> {
    caller: &'a dyn Cancellation,
    start: Instant,
    duration: Duration,
}

impl<'a> Guard<'a> {
    pub fn new(caller: &'a dyn Cancellation, limits: Limits) -> Self {
        Self {
            caller,
            start: Instant::now(),
            duration: Duration::from_micros(limits.elapsed_micros),
        }
    }

    pub fn check(&self) -> Result<(), Error> {
        if self.cancelled() {
            Err(Error::Cancelled)
        } else {
            Ok(())
        }
    }
}
impl Cancellation for Guard<'_> {
    fn cancelled(&self) -> bool {
        self.caller.cancelled() || self.start.elapsed() >= self.duration
    }
}

const UPDATES: u32 = 200;
const EVALUATIONS: u64 = UPDATES as u64 + 1;

/// Reserve the entire fixed computation. Comparison units charge 32
/// complete site-pair passes for preparation and ordering, plus one pass
/// over vertices and links per evaluation and final witness construction.
pub(crate) fn profile(sites: usize, limits: Limits) -> Result<Profile, Error> {
    let n = u64::try_from(sites).map_err(|_| Error::Budget)?;
    if n == 0
        || n > limits.sites
        || EVALUATIONS > limits.iterations
        || EVALUATIONS > limits.hops
    {
        return Err(Error::Budget);
    }
    let work = n.checked_mul(EVALUATIONS).ok_or(Error::Budget)?;
    let total = n
        .checked_mul(n)
        .and_then(|pairs| pairs.checked_mul(32))
        .and_then(|prep| prep.checked_add(work))
        .and_then(|cost| cost.checked_add(n))
        .ok_or(Error::Budget)?;
    if total > limits.comparisons {
        return Err(Error::Budget);
    }
    Ok(Profile {
        restart: 0.15,
        tolerance: 1e-11,
        iterations: UPDATES,
        approximate: false,
        max_items: sites.checked_add(1).ok_or(Error::Budget)?,
        max_work: usize::try_from(work).map_err(|_| Error::Budget)?,
        coefficients: [0., 0., 1., 0.],
    })
}

/// Enforce graph-local fan-out and destination ceilings in addition to
/// the contract's GOL source and target ceilings. Independent port slots
/// can resolve to the same graph occurrence.
pub(crate) fn endpoints(
    sites: &[knowledge_contracts::Site<crate::Input>],
    limits: Limits,
) -> Result<(), Error> {
    use std::collections::BTreeMap;
    let mut rows = BTreeMap::new();
    let mut targets = BTreeMap::new();
    for site in sites {
        if let crate::Input::Mention { from, to, .. } = &site.payload {
            debit(
                rows.entry(from).or_insert(0),
                limits.fan_out.min(limits.per_row),
            )?;
            debit(targets.entry(to).or_insert(0), limits.per_target)?;
        }
    }
    Ok(())
}

fn debit(used: &mut u64, limit: u64) -> Result<(), Error> {
    *used = used
        .checked_add(1)
        .filter(|n| *n <= limit)
        .ok_or(Error::Budget)?;
    Ok(())
}
