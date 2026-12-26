//! Fixed-size single-factor diagnostics for centered, standardized sensors.
use crate::Error;

/// Necessary conditions for one standardized reflective factor with
/// independent errors. No result validates those assumptions or identifies an
/// intervention.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum FactorCheck {
    /// At least one denominator cannot be separated from zero.
    Weak,
    /// Singular or numerically indistinguishable from a singular panel.
    Degenerate,
    /// A four-indicator restriction fails beyond the supplied uncertainty.
    TetradViolation,
    /// The signs or minimum loading magnitude rule out nonnegative uniqueness.
    ImpossibleLoading,
    /// The point loading implies a negative uniqueness within uncertainty.
    Unresolved,
    /// Squared point loadings using the first triple and (1,2,4) for sensor
    /// four.
    Compatible {
        /// Ordered estimates for the first three indicators.
        squares: [f64; 3],
        /// Optional fourth estimate.
        fourth: Option<f64>,
    },
}

const ROUNDING: f64 = 128.0 * f64::EPSILON;

fn determinant([x, y, z]: [f64; 3]) -> f64 {
    1.0 - x * x - y * y - z * z + 2.0 * x * y * z
}

fn minor(value: f64) -> Result<bool, Error> {
    if value < -ROUNDING {
        return Err(Error::InvalidMatrix);
    }
    Ok(value <= ROUNDING)
}

fn singular(first: [f64; 3], fourth: Option<[f64; 3]>) -> Result<bool, Error> {
    let mut singular = minor(determinant(first))?;
    if let Some([u, v, w]) = fourth {
        let [x, y, z] = first;
        for triple in [[x, u, v], [y, u, w], [z, v, w]] {
            singular |= minor(determinant(triple))?;
        }
        let (a, b, c) = (x * w, y * v, z * u);
        let full = determinant(first) - u * u - v * v - w * w +
            2.0 * (x * u * v + y * u * w + z * v * w) +
            a * a +
            b * b +
            c * c -
            2.0 * (a * b + a * c + b * c);
        singular |= minor(full)?;
    }
    Ok(singular)
}

fn violates_tetrad(
    [x, y, z]: [f64; 3],
    [u, v, w]: [f64; 3],
    radius: f64,
) -> bool {
    let interval = |a: f64, b: f64| {
        let product = a * b;
        let error =
            radius * (a.abs() + b.abs() + radius) + ROUNDING * product.abs();
        (product - error, product + error)
    };
    let products = [interval(x, w), interval(y, v), interval(z, u)];
    let lower = products
        .iter()
        .map(|p| p.0)
        .fold(f64::NEG_INFINITY, f64::max);
    let upper = products.iter().map(|p| p.1).fold(f64::INFINITY, f64::min);
    lower > upper
}

fn check_triple(
    [x, y, z]: [f64; 3],
    radius: f64,
) -> Result<[f64; 3], FactorCheck> {
    if x * y * z < 0.0 {
        return Err(FactorCheck::ImpossibleLoading);
    }
    let mut unresolved = false;
    for (a, b, c) in [(x, y, z), (x, z, y), (y, z, x)] {
        let minimum = (a.abs() - radius) * (b.abs() - radius);
        if minimum > c.abs() + radius + ROUNDING {
            return Err(FactorCheck::ImpossibleLoading);
        }
        unresolved |= (a * b / c) > 1.0;
    }
    if unresolved {
        return Err(FactorCheck::Unresolved);
    }
    Ok([x * y / z, x * z / y, y * z / x])
}

/// Screen the correlations (12,13,23) and optionally (14,24,34) from one
/// prespecified complete panel. Supply a simultaneous absolute uncertainty
/// radius in correlation units under the actual sampling design. Zero denotes
/// population moments. Tetrad acceptance means only failure to refute.
/// # Errors
/// Rejects invalid entries, invalid radii and indefinite panels.
pub fn diagnose(
    first: [f64; 3],
    fourth: Option<[f64; 3]>,
    radius: f64,
) -> Result<FactorCheck, Error> {
    let entries = first.into_iter().chain(fourth.into_iter().flatten());
    if !(0.0..=2.0).contains(&radius) ||
        entries.clone().any(|r| !(-1.0..=1.0).contains(&r))
    {
        return Err(Error::InvalidNumber);
    }
    if singular(first, fourth)? {
        return Ok(FactorCheck::Degenerate);
    }
    if entries.into_iter().any(|r| r.abs() <= radius + ROUNDING) {
        return Ok(FactorCheck::Weak);
    }
    if let Some(extra) = fourth &&
        violates_tetrad(first, extra, radius)
    {
        return Ok(FactorCheck::TetradViolation);
    }
    let fit = || {
        let squares = check_triple(first, radius)?;
        let fourth = if let Some([u, v, w]) = fourth {
            let [x, y, z] = first;
            check_triple([y, u, w], radius)?;
            check_triple([z, v, w], radius)?;
            let [_, _, last] = check_triple([x, u, v], radius)?;
            Some(last)
        } else {
            None
        };
        Ok(FactorCheck::Compatible { squares, fourth })
    };
    Ok(fit().unwrap_or_else(std::convert::identity))
}

/// Departures from a common linear calibration beyond supplied uncertainty.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Drift {
    /// Responses differ at the zero standard.
    pub offset: bool,
    /// The unit response increment differs.
    pub gain: bool,
}

// Grow a nonoverlapping expansion using TwoSum. Each low part stores the
// exact residual of one rounded addition. The last nonzero component has
// the sign of the exact sum, even after cancellation at the threshold.
fn grow<'a>(
    mut high: f64,
    parts: impl Iterator<Item = &'a mut f64>,
) -> Result<f64, Error> {
    for low in parts {
        let sum = high + *low;
        let recovered = sum - high;
        *low = (high - (sum - recovered)) + (*low - recovered);
        if !sum.is_finite() || !low.is_finite() {
            return Err(Error::InvalidNumber);
        }
        high = sum;
    }
    Ok(high)
}

fn exceeds<const N: usize>(
    terms: [f64; N],
    limit: f64,
) -> Result<bool, Error> {
    let mut parts = [0.; N];
    for (i, term) in terms.into_iter().enumerate() {
        let high = grow(term, parts.iter_mut().take(i))?;
        *parts.get_mut(i).ok_or(Error::InvalidNumber)? = high;
    }
    let negative = parts
        .iter()
        .rev()
        .copied()
        .find(|x| *x != 0.)
        .is_some_and(f64::is_sign_negative);
    let carry = grow(if negative { limit } else { -limit }, parts.iter_mut())?;
    Ok(std::iter::once(carry)
        .chain(parts.into_iter().rev())
        .find(|x| *x != 0.)
        .is_some_and(|x| x.is_sign_negative() == negative))
}

/// Compare two contexts' instrument responses to the same external standards
/// (zero, unit), with a simultaneous absolute uncertainty radius per response.
/// A negative screen cannot establish invariance or exclude nonlinear drift.
/// # Errors
/// Rejects negative uncertainty, nonfinite responses and overflow.
pub fn compare_calibration(
    [a, b]: [f64; 2],
    [c, d]: [f64; 2],
    radius: f64,
) -> Result<Drift, Error> {
    if radius < 0. ||
        ![a, b, c, d, 4. * radius].into_iter().all(f64::is_finite)
    {
        return Err(Error::InvalidNumber);
    }
    Ok(Drift {
        offset: exceeds([a, -c], 2. * radius)?,
        gain: exceeds([b, -a, -d, c], 4. * radius)?,
    })
}
