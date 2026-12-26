//! Exact contraction and residual checks for simultaneous linear equations.

use std::collections::{BTreeMap, BTreeSet};

use crate::{
    Domain, GraphError, Limits, Revision, Study, Variable, VariableId,
};

/// A real equation with integer offset and rational matrix coefficients.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Equation {
    /// Real target variable.
    pub target: Variable,
    /// Realized additive disturbance and intercept.
    pub offset: i64,
    /// Ordered sparse row of numerators over the shared positive scale.
    pub coefficients: Vec<(VariableId, i64)>,
}

/// A matrix whose maximum absolute row sum is strictly below one.
/// Hard interventions remove rows and columns, preserving the bound.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct LinearBlock {
    revision: Revision,
    rows: BTreeMap<VariableId, Equation>,
    scale: u64,
    norm: u64,
}

/// Exact error bound for one proposed equilibrium and hard clamp set.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Residual(u128, u64);
impl Residual {
    /// Infinity norm error upper bound as numerator and positive denominator.
    pub fn error_bound(self) -> (u128, u64) {
        (self.0, self.1)
    }
}

impl LinearBlock {
    /// Certify existence and uniqueness via strict contraction on real
    /// coordinates.
    ///
    /// # Errors
    ///
    /// Rejects nonreal variables, foreign or duplicate inputs, unbounded rows
    /// and matrices without a strict contraction certificate.
    pub fn certify(
        study: Study,
        revision: Revision,
        rows: Vec<Equation>,
        scale: u64,
        limits: Limits,
    ) -> Result<Self, GraphError> {
        limits.check(rows.len(), 0)?;
        if revision.scope() != study.scope() {
            return Err(GraphError::ScopeMismatch);
        }
        if scale == 0 || rows.is_empty() {
            return Err(GraphError::InvalidValue);
        }
        let mut norm = 0;
        let mut count = 0usize;
        let mut equations = BTreeMap::new();
        for row in rows {
            if row.target.id().study() != study {
                return Err(GraphError::ScopeMismatch);
            }
            if row.target.domain() != Domain::Real ||
                row.target.id().tick().is_some()
            {
                return Err(GraphError::Incompatible);
            }
            count = count.saturating_add(row.coefficients.len());
            limits.check(0, count)?;
            norm = norm.max(row_norm(&row)?);
            if norm >= scale {
                return Err(GraphError::Incompatible);
            }
            if equations.insert(row.target.id(), row).is_some() {
                return Err(GraphError::DuplicateVertex);
            }
        }
        if equations
            .values()
            .flat_map(|row| &row.coefficients)
            .any(|(key, _)| !equations.contains_key(key))
        {
            return Err(GraphError::UnknownVertex);
        }
        Ok(Self {
            revision,
            rows: equations,
            scale,
            norm,
        })
    }

    /// Contraction factor bound as an exact fraction.
    pub fn contraction(&self) -> (u64, u64) {
        (self.norm, self.scale)
    }

    /// Manifest for equations and disturbances.
    pub fn revision(&self) -> Revision {
        self.revision
    }

    /// Check integer-valued proposals without floating-point rounding.
    ///
    /// # Errors
    ///
    /// Rejects incomplete, repeated or unknown coordinates, inconsistent
    /// clamps and any intermediate arithmetic overflow.
    pub fn verify(
        &self,
        proposal: &[(VariableId, i64)],
        clamps: &[(VariableId, i64)],
    ) -> Result<Residual, GraphError> {
        if proposal.len() != self.rows.len() || clamps.len() > proposal.len() {
            return Err(GraphError::InvalidValue);
        }
        let values: BTreeMap<_, _> = proposal.iter().copied().collect();
        if !values.keys().eq(self.rows.keys()) {
            return Err(GraphError::UnknownVertex);
        }
        let mut fixed = BTreeSet::new();
        for &(id, value) in clamps {
            if values.get(&id) != Some(&value) || !fixed.insert(id) {
                return Err(GraphError::InvalidValue);
            }
        }
        let mut residual = 0;
        for (key, row) in &self.rows {
            if !fixed.contains(key) {
                residual =
                    residual.max(row_residual(row, &values, self.scale)?)
            }
        }
        Ok(Residual(residual, self.scale - self.norm))
    }
}

fn row_norm(row: &Equation) -> Result<u64, GraphError> {
    let mut keys = BTreeSet::new();
    let mut sum = 0u64;
    for &(key, coefficient) in &row.coefficients {
        if !keys.insert(key) || coefficient == 0 {
            return Err(GraphError::InvalidValue);
        }
        sum = sum
            .checked_add(coefficient.unsigned_abs())
            .ok_or(GraphError::InvalidValue)?;
    }
    Ok(sum)
}

fn row_residual(
    row: &Equation,
    values: &BTreeMap<VariableId, i64>,
    scale: u64,
) -> Result<u128, GraphError> {
    let value = |id| {
        values
            .get(&id)
            .copied()
            .map(i128::from)
            .ok_or(GraphError::UnknownVertex)
    };
    let mut residual = (value(row.target.id())? - i128::from(row.offset))
        .checked_mul(i128::from(scale))
        .ok_or(GraphError::InvalidValue)?;
    for &(id, coefficient) in &row.coefficients {
        residual = residual
            .checked_sub(i128::from(coefficient) * value(id)?)
            .ok_or(GraphError::InvalidValue)?;
    }
    Ok(residual.unsigned_abs())
}
