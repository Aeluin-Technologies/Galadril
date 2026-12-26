use super::{
    channels::weight,
    incidence::{Arc, Link, Rows},
};
use eskg_core::{Cancellation, Error, Ref};

/// Numeric and work limits pinned by the host.
#[derive(Clone, Copy, Debug)]
pub struct Profile {
    /// Restart probability in (0,1].
    pub restart: f64,
    /// Empirical residual bound divided by restart.
    pub tolerance: f64,
    /// Maximum updates. The last residual evaluation is mandatory.
    pub iterations: u32,
    /// Permit a distinctly labeled last iterate on exhaustion.
    pub approximate: bool,
    /// Combined admitted input count.
    pub max_items: usize,
    /// Maximum (vertices + edges) times residual evaluations.
    pub max_work: usize,
    /// Row mixture in Relation declaration order.
    pub coefficients: [f64; 4],
}

/// Computed native walk mass, never a confidence or identity probability.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Mass(f64);
impl Mass {
    /// Unrounded finite binary64 value.
    pub fn value(self) -> f64 {
        self.0
    }
}

/// Reason for stopping. No floating-point outcome is a certified bound.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Status {
    /// No positive channel with a retained seed.
    NoSeeds,
    /// First passing empirical test.
    Empirical,
    /// Explicitly permitted approximation at the cap.
    Approximate,
    /// Tolerance missed and approximate output forbidden.
    Exhausted,
}

/// Final finite-iterate decomposition, in reduction order per destination.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Contribution<'a> {
    /// Destination and seed mass at step zero.
    Seed(&'a Ref, Mass),
    /// Destination, restart share and dangling share.
    Reset(&'a Ref, Mass, Mass),
    /// Directed occurrence and incoming mass after continuation.
    Incoming(Link<'a>, Mass),
}

pub(crate) struct Outcome<'a> {
    pub status: Status,
    pub step: u32,
    pub residual: Option<f64>,
    pub scores: Vec<Mass>,
    pub trace: Vec<Contribution<'a>>,
}

pub(crate) fn check(cancel: &dyn Cancellation) -> Result<(), Error> {
    if cancel.cancelled() {
        Err(Error::Cancelled)
    } else {
        Ok(())
    }
}

fn incoming(arc: &Arc<'_>, x: &[f64], beta: f64) -> Result<f64, Error> {
    let source = *x.get(arc.from).ok_or(Error::InvalidTuple)?;
    weight(beta * source * arc.probability)
}

fn update<'a>(
    rows: &Rows<'a>,
    ids: &[&'a Ref],
    p: &[f64],
    alpha: f64,
    x: &[f64],
    next: &mut [f64],
    mut trace: Option<&mut Vec<Contribution<'a>>>,
) -> Result<(), Error> {
    let beta = 1. - alpha;
    let dangling = weight(
        x.iter()
            .zip(&rows.dangling)
            .filter(|(_, d)| **d)
            .map(|(mass, _)| mass)
            .sum(),
    )?;
    for ((dest, seed), id) in next.iter_mut().zip(p).zip(ids) {
        let restart = alpha * seed;
        let returned = beta * dangling * seed;
        *dest = weight(restart + returned)?;
        if let Some(output) = &mut trace {
            output.push(Contribution::Reset(
                id,
                Mass(restart),
                Mass(returned),
            ));
        }
    }
    for arc in &rows.arcs {
        let term = incoming(arc, x, beta)?;
        let dest = next.get_mut(arc.to).ok_or(Error::InvalidTuple)?;
        *dest = weight(*dest + term)?;
        if let Some(output) = &mut trace {
            output.push(Contribution::Incoming(arc.link, Mass(term)));
        }
    }
    Ok(())
}

pub(crate) fn solve<'a>(
    rows: &Rows<'a>,
    ids: &[&'a Ref],
    seeds: Option<Vec<f64>>,
    profile: Profile,
    cancel: &dyn Cancellation,
) -> Result<Outcome<'a>, Error> {
    let alpha = weight(profile.restart)?;
    if alpha > 1. || alpha == 0. || 1. - alpha == 1. {
        return Err(Error::InvalidTuple);
    }
    let threshold = weight(profile.tolerance)? * alpha;
    let Some(p) = seeds else {
        return Ok(Outcome {
            status: Status::NoSeeds,
            step: 0,
            residual: None,
            scores: vec![],
            trace: vec![],
        });
    };
    let mut x = p.clone();
    let mut next = vec![0.; x.len()];
    let mut previous = vec![0.; x.len()];
    let mut remaining = profile.max_work;
    for step in 0..=profile.iterations {
        check(cancel)?;
        remaining =
            crate::kernel::reserve(remaining, ids.len(), rows.arcs.len())
                .ok_or(Error::Budget)?;
        update(rows, ids, &p, alpha, &x, &mut next, None)?;
        let residual =
            weight(x.iter().zip(&next).map(|(a, b)| (a - b).abs()).sum())?;
        let status = if residual <= threshold {
            Status::Empirical
        } else if step < profile.iterations {
            std::mem::swap(&mut previous, &mut x);
            std::mem::swap(&mut x, &mut next);
            continue;
        } else if profile.approximate {
            Status::Approximate
        } else {
            Status::Exhausted
        };
        let mut trace = vec![];
        if status == Status::Exhausted {
            x.clear();
        } else if step == 0 {
            trace.extend(
                ids.iter()
                    .zip(&p)
                    .map(|(id, v)| Contribution::Seed(id, Mass(*v))),
            );
        } else {
            update(
                rows,
                ids,
                &p,
                alpha,
                &previous,
                &mut next,
                Some(&mut trace),
            )?;
        }
        return Ok(Outcome {
            status,
            step,
            residual: Some(residual),
            scores: x.into_iter().map(Mass).collect(),
            trace,
        });
    }
    Err(Error::Budget)
}
