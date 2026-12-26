//! Prespecified parent adjustment for independent binary observations.
use super::*;

/// A host-authenticated, prespecified target design. Each independent unit
/// contributes once, with complete ascertainment. Outcomes are independent
/// Bernoulli draws given treatment and its DAG parents. The sampling and
/// target populations share those conditional response probabilities.
/// The target masses must be fixed independently of this sample. Selection,
/// clustering, fitted targets and adaptive stopping require other designs.
#[derive(Clone, Copy, Debug)]
pub struct IndependentTarget<'a> {
    /// Pins design, target population, sampling units and assumptions.
    pub revision: Revision,
    /// Exact treatment parents in ascending key order.
    pub parents: &'a [VariableId],
    /// Positive relative masses, last parent axis fastest. One mass if no
    /// parents.
    pub masses: &'a [u32],
    /// Prespecified minimum independent units per arm and stratum, at least
    /// two.
    pub min_arm: u32,
    /// Minimum observed arm fraction in each stratum in basis points,
    /// 1..=5000.
    pub min_share_bps: u16,
}

/// Point and simultaneous 95% confidence limits in probability units.
/// The family comprises both arm means and their difference in one report.
#[derive(Debug)]
pub struct Confidence {
    /// Target-standardized estimate.
    pub point: f64,
    /// Lower confidence limit.
    pub lower: f64,
    /// Upper confidence limit.
    pub upper: f64,
    /// Estimated conditional standard error. The interval uses a bounded
    /// concentration inequality, including when estimated variance is zero.
    pub standard_error: f64,
}

/// Arm risk and diagnostics for the independent sampling design.
#[derive(Debug)]
pub struct ArmRisk {
    /// Binary response probability under the pinned action.
    pub risk: Confidence,
    /// Inverse sum of squared normalized unit weights.
    pub effective_units: f64,
    /// Maximum normalized contribution of any one observation.
    pub largest_weight: f64,
}

/// A single fixed-target report with its verified arm queries.
#[derive(Debug)]
pub struct Standardized<'a> {
    /// Pinned observational input and intervention versions, control first.
    pub queries: [&'a Query<'a>; 2],
    /// Prespecified sampling and target design.
    pub plan: IndependentTarget<'a>,
    /// Estimate for action zero.
    pub control: ArmRisk,
    /// Estimate for action one.
    pub treatment: ArmRisk,
    /// Treatment risk minus control risk.
    pub difference: Confidence,
    /// Smallest arm count over all target strata.
    pub minimum_arm: u64,
    /// Smallest observed arm fraction over all target strata.
    pub minimum_share: f64,
    /// Full support witness in target stratum order, then arm and response.
    pub counts: Vec<[[u64; 2]; 2]>,
}

fn validate(
    c: &Query<'_>,
    t: &Query<'_>,
    plan: IndependentTarget<'_>,
) -> Result<(VariableId, VariableId), Error> {
    if c.graph.family() != Family::Dag ||
        c.interventions.len() != 1 ||
        c.outcomes.len() != 1
    {
        return Err(Error::Unsupported);
    }
    let (&action, &value) =
        c.interventions.first_key_value().ok_or(Error::Invalid)?;
    let &outcome = c.outcomes.first().ok_or(Error::Invalid)?;
    if value != 0 ||
        t.interventions.len() != 1 ||
        t.interventions.get(&action) != Some(&1) ||
        c.outcomes != t.outcomes ||
        c.graph != t.graph ||
        c.law != t.law ||
        c.premises != t.premises ||
        plan.revision.scope() != c.graph.study().scope() ||
        plan.min_arm < 2 ||
        !(1..=5000).contains(&plan.min_share_bps)
    {
        return Err(Error::Invalid);
    }
    for id in [action, outcome] {
        if c.graph.variable(id).map(|v| v.domain()) != Some(Domain::Binary) {
            return Err(Error::Unsupported);
        }
    }
    let parents: Set = c
        .graph
        .edges()
        .iter()
        .filter_map(|e| e.direction())
        .filter_map(|(u, v)| (v == action).then_some(u))
        .collect();
    if parents.contains(&outcome) {
        return Err(Error::Unsupported);
    }
    if !parents.iter().eq(plan.parents) {
        return Err(Error::Invalid);
    }
    Ok((action, outcome))
}

impl Layout {
    fn grouped(
        &self,
        action: VariableId,
        outcome: VariableId,
        plan: IndependentTarget<'_>,
        sample: Sample<'_>,
        active: &mut impl FnMut() -> bool,
    ) -> Result<Vec<[[u64; 2]; 2]>, Error> {
        let axis = |node| {
            self.axes
                .iter()
                .find(|a| a.id == node)
                .ok_or(Error::Invalid)
        };
        let treatment = axis(action)?;
        let response = axis(outcome)?;
        let parents = plan
            .parents
            .iter()
            .map(|&id| axis(id))
            .collect::<Result<Vec<_>, _>>()?;
        let width: usize = parents.iter().map(|a| a.levels).product();
        if width != plan.masses.len() || plan.masses.contains(&0) {
            return Err(Error::Invalid);
        }
        let mut counts = vec![[[0_u64; 2]; 2]; width];
        for (i, &n) in sample.counts.iter().enumerate() {
            if i % 1024 == 0 && !active() {
                return Err(Error::Interrupted);
            }
            let stratum = parents
                .iter()
                .fold(0, |slot, a| slot * a.levels + a.value(i));
            let cell = counts
                .get_mut(stratum)
                .and_then(|arms| arms.get_mut(treatment.value(i)))
                .and_then(|arm| arm.get_mut(response.value(i)))
                .ok_or(Error::Invalid)?;
            *cell += u64::from(n);
        }
        Ok(counts)
    }
}

#[derive(Default)]
struct Moments {
    mean: f64,
    variance: f64,
    squared_weights: f64,
    largest: f64,
}

impl Moments {
    fn add(&mut self, n: u64, successes: u64, weight: f64) {
        // At most 65536 u32 cells make all counts exactly representable.
        let units = n as f64;
        let p = successes as f64 / units;
        self.mean += weight * p;
        self.variance += weight * weight * p * (1.0 - p) / (units - 1.0);
        self.squared_weights += weight * weight / units;
        self.largest = self.largest.max(weight / units);
    }

    fn arm(&self) -> Result<ArmRisk, Error> {
        Ok(ArmRisk {
            risk: interval(
                self.mean,
                self.variance,
                self.squared_weights,
                0.0,
            )?,
            effective_units: self.squared_weights.recip(),
            largest_weight: self.largest,
        })
    }
}

fn interval(
    point: f64,
    variance: f64,
    squared: f64,
    minimum: f64,
) -> Result<Confidence, Error> {
    // Hoeffding plus union over three two-sided comparisons. 2.4 exceeds
    // ln(120)/2. The same bound applies to the signed difference weights.
    let radius = (2.4 * squared).sqrt();
    let standard_error = variance.sqrt();
    if !radius.is_finite() ||
        radius <= 0.0 ||
        !standard_error.is_finite() ||
        !(minimum - 1e-10..=1.0 + 1e-10).contains(&point)
    {
        return Err(Error::Numerical);
    }
    let point = point.clamp(minimum, 1.0);
    Ok(Confidence {
        point,
        lower: (point - radius).max(minimum),
        upper: (point + radius).min(1.0),
        standard_error,
    })
}

/// Estimate a fixed-target risk difference by verified parent adjustment.
/// Conditional on the fixed design and realized treatment-parent counts,
/// all three confidence intervals jointly cover with probability at least
/// 95% under [IndependentTarget]. Zero response counts are informative.
/// Empty or insufficiently supported treatment arms never yield estimates.
/// # Errors
/// Rejects unmatched arms or sample, unsupported graph, invalid target,
/// insufficient within-stratum support and invalid numerical results.
pub fn standardize<'a>(
    control: &'a Functional<'_, '_>,
    treatment: &'a Functional<'_, '_>,
    plan: IndependentTarget<'a>,
    sample: Sample<'_>,
) -> Result<Standardized<'a>, Error> {
    standardize_while(control, treatment, plan, sample, || true)
}

/// Evaluate [standardize] with cooperative cancellation before access,
/// during accumulation and before returning the private report.
/// # Errors
/// Returns [Error::Interrupted] on cancellation or any [standardize] error.
pub fn standardize_while<'a>(
    control: &'a Functional<'_, '_>,
    treatment: &'a Functional<'_, '_>,
    plan: IndependentTarget<'a>,
    sample: Sample<'_>,
    mut active: impl FnMut() -> bool,
) -> Result<Standardized<'a>, Error> {
    if !active() {
        return Err(Error::Interrupted);
    }
    let c = control.query();
    let t = treatment.query();
    let (a, y) = validate(c, t, plan)?;
    let layout = Layout::new(c, sample)?;
    let counts = layout.grouped(a, y, plan, sample, &mut active)?;
    let total = plan.masses.iter().map(|&w| f64::from(w)).sum::<f64>();
    let mut minimum_arm = u64::MAX;
    let mut minimum_share = 1.0_f64;
    let mut control = Moments::default();
    let mut treatment = Moments::default();
    for (i, (&[[c0, c1], [t0, t1]], &mass)) in
        counts.iter().zip(plan.masses).enumerate()
    {
        if i % 1024 == 0 && !active() {
            return Err(Error::Interrupted);
        }
        let nc = c0 + c1;
        let nt = t0 + t1;
        let least = nc.min(nt);
        if least < u64::from(plan.min_arm) ||
            least * 10_000 < (nc + nt) * u64::from(plan.min_share_bps)
        {
            return Err(Error::NoSupport);
        }
        minimum_arm = minimum_arm.min(least);
        minimum_share = minimum_share.min(least as f64 / (nc + nt) as f64);
        let weight = f64::from(mass) / total;
        control.add(nc, c1, weight);
        treatment.add(nt, t1, weight);
    }
    let difference = interval(
        treatment.mean - control.mean,
        treatment.variance + control.variance,
        treatment.squared_weights + control.squared_weights,
        -1.0,
    )?;
    if !active() {
        return Err(Error::Interrupted);
    }
    Ok(Standardized {
        queries: [c, t],
        plan,
        control: control.arm()?,
        treatment: treatment.arm()?,
        difference,
        minimum_arm,
        minimum_share,
        counts,
    })
}
