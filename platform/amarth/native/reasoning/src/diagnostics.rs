//! Exact sign tests for a fixed family of paired residual comparisons.

use crate::Error;
#[cfg(test)]
mod tests;

/// Interpretation of the prespecified tests.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Status {
    /// At least one null rejected. No particular explanation follows.
    Discrepancy,
    /// No rejection and all tests could reject at their observed untied
    /// counts.
    Unresolved,
    /// At least one test cannot reject even for unanimous untied signs.
    Underpowered,
}

/// Descriptive errors on one held-out environment.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Residuals {
    /// Signed mean of observation minus prediction.
    pub bias: f64,
    /// Mean absolute error.
    pub mae: f64,
    /// Descriptive standard deviation with divisor n.
    pub deviation: f64,
    /// Two-sided conditional sign test against zero.
    pub location: SignTest,
}

/// Ties contribute to the descriptive data only.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct SignTest {
    /// Strictly positive differences.
    pub positive: u32,
    /// Strictly negative differences.
    pub negative: u32,
    /// Bonferroni-adjusted fair-sign tail probability.
    pub adjusted_p: f64,
    /// Whether unanimous untied signs could reject after family correction.
    pub can_reject: bool,
}

/// Evidence against sign balance under a frozen null.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Comparison {
    /// Complete independent blocks, including ties.
    pub pairs: u32,
    /// Original environment.
    pub reference: Residuals,
    /// Held-out environment.
    pub challenge: Residuals,
    /// Test of challenge minus reference residual.
    pub shift: SignTest,
    /// Test of challenge minus reference absolute error.
    pub magnitude: SignTest,
    /// Family-wise decision at 0.05.
    pub status: Status,
}

/// Bias envelope for one binary omitted baseline factor.
///
/// Assumes an additive, constant outcome contrast for the factor and a
/// common treatment effect. The absolute imbalance bounds the between-arm
/// difference in factor prevalence. This is a sensitivity scenario, never
/// an identified interval or a sampling confidence statement.
///
/// # Errors
/// Rejects invalid absolute bounds, nonfinite inputs and overflow.
pub fn sensitivity(
    association: f64,
    imbalance: f64,
    contrast: f64,
) -> Result<(f64, f64), Error> {
    let bias = imbalance * contrast;
    let limits = (association - bias, association + bias);
    if !(0.0..=1.0).contains(&imbalance) ||
        contrast < 0.0 ||
        !limits.0.is_finite() ||
        !limits.1.is_finite()
    {
        return Err(Error::InvalidValue);
    }
    Ok(limits)
}

#[derive(Default)]
struct Signs {
    positive: u32,
    negative: u32,
}

impl Signs {
    fn record(&mut self, value: f64) {
        self.positive += u32::from(value > 0.0);
        self.negative += u32::from(value < 0.0);
    }

    fn finish(self, factor: f64) -> SignTest {
        SignTest {
            can_reject: sign_probability(self.positive + self.negative, 0) *
                factor <=
                0.05,
            positive: self.positive,
            negative: self.negative,
            adjusted_p: (sign_probability(self.positive, self.negative) *
                factor)
                .min(1.0),
        }
    }
}

// n <= 512 keeps the initial binomial mass within normal f64 range.
fn sign_probability(positive: u32, negative: u32) -> f64 {
    let n = positive + negative;
    let mut mass = 0.5_f64.powf(f64::from(n));
    let mut tail = mass;
    for k in 1..=positive.min(negative) {
        mass *= f64::from(n - k + 1);
        mass /= f64::from(k);
        tail += mass;
    }
    (tail * 2.0).min(1.0)
}

#[derive(Default)]
struct Moments {
    mean: f64,
    mae: f64,
    m2: f64,
    signs: Signs,
}

impl Moments {
    fn record(&mut self, value: f64, n: f64) -> Result<(), Error> {
        let delta = value - self.mean;
        self.mean += delta / n;
        self.mae += (value.abs() - self.mae) / n;
        self.m2 += delta * (value - self.mean);
        if !self.m2.is_finite() || !self.mae.is_finite() {
            return Err(Error::InvalidValue);
        }
        self.signs.record(value);
        Ok(())
    }

    fn finish(self, n: u32, factor: f64) -> Residuals {
        Residuals {
            bias: self.mean,
            mae: self.mae,
            deviation: (self.m2 / f64::from(n)).sqrt(),
            location: self.signs.finish(factor),
        }
    }
}

pub(super) fn compare(
    data: impl Iterator<Item = (f64, f64)>,
    models: u32,
) -> Result<Comparison, Error> {
    let factor = family_size(models);
    let mut reference = Moments::default();
    let mut challenge = Moments::default();
    let mut shift = Signs::default();
    let mut magnitude = Signs::default();
    let mut pairs = 0;
    for (a, b) in data {
        if pairs >= 512 {
            return Err(Error::Budget);
        }
        pairs += 1;
        reference.record(a, f64::from(pairs))?;
        challenge.record(b, f64::from(pairs))?;
        shift.record(b - a);
        magnitude.record(b.abs() - a.abs());
    }
    if pairs == 0 || models == 0 {
        return Err(Error::Budget);
    }
    let reference = reference.finish(pairs, factor);
    let challenge = challenge.finish(pairs, factor);
    let shift = shift.finish(factor);
    let magnitude = magnitude.finish(factor);
    let tests = [reference.location, challenge.location, shift, magnitude];
    let status = if tests.iter().any(|t| t.adjusted_p <= 0.05) {
        Status::Discrepancy
    } else if tests.iter().any(|t| !t.can_reject) {
        Status::Underpowered
    } else {
        Status::Unresolved
    };
    Ok(Comparison {
        pairs,
        reference,
        challenge,
        shift,
        magnitude,
        status,
    })
}

// Reserve one sign test for every unordered fit pair, including nonnested
// pairs. This upper bound is fixed before any evidence-dependent comparison.
fn family_size(models: u32) -> f64 {
    let m = f64::from(models);
    4.0 * m + m * (m - 1.0) / 2.0
}

pub(super) fn gain_signs(
    differences: impl Iterator<Item = f64>,
    models: u32,
) -> SignTest {
    let mut signs = Signs::default();
    for value in differences {
        signs.record(value);
    }
    signs.finish(family_size(models))
}
