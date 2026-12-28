//! Binary intention-to-treat contrasts for fixed independent randomized
//! strata.

/// Predeclared single-stage allocation for a baseline subgroup.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Assignment {
    /// Assign control.
    Control,
    /// Assign treatment.
    Treat,
}

/// Independent, completely randomized stratum with complete follow-up.
pub struct Stratum {
    /// Relative size in the predeclared target, independent of realized
    /// counts.
    pub target_mass: u32,
    /// Independent units indexed by `[assigned arm][binary outcome]`.
    pub arms: [[u32; 2]; 2],
    /// Assignment for evaluating a frozen policy, without deployment.
    pub policy: Assignment,
}

/// Target-weighted differences in binary risk by assignment.
#[derive(PartialEq, Debug)]
pub struct Contrast {
    /// Intention-to-treat difference in the target population.
    pub difference: f64,
    /// Neyman standard error of the difference for fixed strata.
    pub standard_error: f64,
    /// Estimated probability of success under the frozen rule.
    pub policy_mean: f64,
    /// Point differences in input order without simultaneous inference.
    pub subgroup_differences: Vec<f64>,
}

fn arm([failures, successes]: [u32; 2]) -> Option<(f64, f64)> {
    let n = f64::from(failures) + f64::from(successes);
    if n < 2.0 {
        return None;
    }
    let p = f64::from(successes) / n;
    Some((p, p * (1.0 - p) / (n - 1.0)))
}

/// Standardize independent randomized contrasts over fixed target masses.
/// The caller must establish randomization, consistency, no interference
/// and transport of stratum arm risks. Returns None for an empty target,
/// zero target mass, insufficient independent units or over 65536 strata.
pub fn randomized(strata: &[Stratum]) -> Option<Contrast> {
    if strata.is_empty() || strata.len() > 65536 {
        return None;
    }
    let total = strata.iter().map(|s| f64::from(s.target_mass)).sum::<f64>();
    let mut difference = 0.0;
    let mut variance = 0.0;
    let mut policy_mean = 0.0;
    let mut subgroup_differences = Vec::with_capacity(strata.len());
    for s in strata {
        if s.target_mass == 0 {
            return None;
        }
        let weight = f64::from(s.target_mass) / total;
        let [control, treatment] = s.arms;
        let (p0, v0) = arm(control)?;
        let (p1, v1) = arm(treatment)?;
        difference += weight * (p1 - p0);
        variance += weight * weight * (v0 + v1);
        policy_mean += weight *
            match s.policy {
                Assignment::Treat => p1,
                Assignment::Control => p0,
            };
        subgroup_differences.push(p1 - p0);
    }
    Some(Contrast {
        difference,
        standard_error: variance.sqrt(),
        policy_mean,
        subgroup_differences,
    })
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_nonoverlap_and_unsupported_variance() {
        for arm in [[0, 0], [1, 0], [0, 1]] {
            let study = [Stratum {
                target_mass: 1,
                arms: [arm, [1, 1]],
                policy: Assignment::Treat,
            }];
            assert_eq!(randomized(&study), None);
        }
        assert_eq!(randomized(&[]), None);
    }

    #[test]
    fn external_population_and_frozen_assignment_rule() {
        let study = [
            Stratum {
                target_mass: 3,
                arms: [[2, 0], [0, 2]],
                policy: Assignment::Treat,
            },
            Stratum {
                target_mass: 1,
                arms: [[0, 2], [2, 0]],
                policy: Assignment::Control,
            },
        ];
        let result = randomized(&study);
        assert_eq!(
            result,
            Some(Contrast {
                difference: 0.5,
                standard_error: 0.0,
                policy_mean: 1.0,
                subgroup_differences: vec![1.0, -1.0]
            })
        );
    }
}
