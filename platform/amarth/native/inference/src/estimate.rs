//! Dense bounded plug-in evaluation of a verified expression.
use super::*;

pub(super) mod intervals;

/// Frequency table of complete independent target observations. Counts
/// follow ascending variable IDs in row-major order, last axis fastest.
#[derive(Clone, Copy)]
pub struct Sample<'a> {
    /// Admitted law and sample manifest, authenticated by the host.
    pub revision: Revision,
    /// Explicit axes prevent silent column remapping.
    pub axes: &'a [VariableId],
    /// Full cross-product counts, including all zeros.
    pub counts: &'a [u32],
}

struct Axis {
    id: VariableId,
    stride: usize,
    levels: usize,
}
impl Axis {
    fn value(&self, index: usize) -> usize {
        (index / self.stride) % self.levels
    }
}

struct Layout {
    axes: Vec<Axis>,
    cells: usize,
}

impl Layout {
    fn new(q: &Query<'_>, sample: Sample<'_>) -> Result<Self, Error> {
        if q.law != sample.revision ||
            !q.graph
                .variables()
                .iter()
                .map(|v| v.id())
                .eq(sample.axes.iter().copied())
        {
            return Err(Error::Invalid);
        }
        let mut cells = 1_usize;
        let mut axes = Vec::new();
        for v in q.graph.variables().iter().rev() {
            let levels = usize::try_from(levels(v.domain())?)
                .map_err(|_| Error::Incomplete)?;
            axes.push(Axis {
                id: v.id(),
                stride: cells,
                levels,
            });
            cells = cells
                .checked_mul(levels)
                .filter(|&n| n <= 65536)
                .ok_or(Error::Incomplete)?;
        }
        axes.reverse();
        if cells != sample.counts.len() {
            return Err(Error::Invalid);
        }
        Ok(Self { axes, cells })
    }

    fn conditional(
        &self,
        weights: &[f64],
        node: VariableId,
        given: &Set,
    ) -> Result<Vec<f64>, Error> {
        let target = self
            .axes
            .iter()
            .find(|a| a.id == node)
            .ok_or(Error::InvalidProof)?;
        let parents: Vec<_> =
            self.axes.iter().filter(|a| given.contains(&a.id)).collect();
        let indices = |i| {
            let base: usize =
                parents.iter().map(|a| a.value(i) * a.stride).sum();
            (base + target.value(i) * target.stride, base)
        };
        let mut joint = vec![0.0; self.cells];
        let mut marginal = vec![0.0; self.cells];
        for (i, &w) in weights.iter().enumerate() {
            let (j, m) = indices(i);
            *joint.get_mut(j).ok_or(Error::InvalidProof)? += w;
            *marginal.get_mut(m).ok_or(Error::InvalidProof)? += w;
        }
        (0..self.cells)
            .map(|i| {
                let (j, m) = indices(i);
                positive(
                    *joint.get(j).ok_or(Error::InvalidProof)? /
                        positive(
                            *marginal.get(m).ok_or(Error::InvalidProof)?,
                        )?,
                )
            })
            .collect()
    }

    fn marginal(
        &self,
        weights: &[f64],
        q: &Query<'_>,
        ancestors: Option<&Set>,
    ) -> Result<Vec<f64>, Error> {
        let width = self
            .axes
            .iter()
            .filter(|a| q.outcomes.contains(&a.id))
            .map(|a| a.levels)
            .product();
        let mut result = vec![0.0; width];
        // Pooled kernels are constant along every axis outside H and X.
        // Each remaining assignment occurs once per redundant grid cell.
        let mut copies = 1.0;
        if let Some(h) = ancestors {
            for axis in &self.axes {
                if !h.contains(&axis.id) &&
                    !q.interventions.contains_key(&axis.id)
                {
                    copies *= f64::from(
                        u32::try_from(axis.levels)
                            .map_err(|_| Error::Incomplete)?,
                    );
                }
            }
        }
        'rows: for (i, &weight) in weights.iter().enumerate() {
            let mut slot = 0;
            for a in &self.axes {
                let value = a.value(i);
                if let Some(&level) = q.interventions.get(&a.id) {
                    if usize::try_from(level) != Ok(value) {
                        continue 'rows;
                    }
                } else if q.outcomes.contains(&a.id) {
                    slot = slot * a.levels + value;
                }
            }
            *result.get_mut(slot).ok_or(Error::InvalidProof)? +=
                weight / copies;
        }
        if (result.iter().sum::<f64>() - 1.0).abs() > 1e-9 ||
            result
                .iter()
                .any(|&v| !v.is_finite() || v <= 0.0 || v > 1.0)
        {
            return Err(Error::Numerical);
        }
        Ok(result)
    }

    fn kernel(
        &self,
        law: &[f64],
        graph: &CheckedGraph,
        block: &Block,
        checkpoint: &mut impl FnMut() -> Result<(), Error>,
    ) -> Result<Vec<f64>, Error> {
        let mut kernel = law.to_vec();
        let mut fixed = Set::new();
        for fix in &block.steps {
            checkpoint()?;
            let denominator =
                self.conditional(&kernel, fix.node, &(&fix.given | &fixed))?;
            for (w, p) in kernel.iter_mut().zip(denominator) {
                *w = positive(*w / p)?;
            }
            fixed.insert(fix.node);
        }
        let parents: Set = graph
            .edges()
            .iter()
            .filter_map(|edge| edge.direction())
            .filter_map(|(u, v)| {
                (fixed.contains(&u) && block.district.contains(&v))
                    .then_some(u)
            })
            .collect();
        if parents != fixed {
            checkpoint()?;
            self.pool(&mut kernel, law, &block.district, &parents)?;
        }
        Ok(kernel)
    }

    // At the population law an intrinsic district D depends only on external
    // parents P. Pool empirical deviations over E = V minus (D union P)
    // using observed p(E | P). Summing D out before weighting preserves a
    // common mixing distribution for every response in the joint kernel.
    fn pool(
        &self,
        kernel: &mut [f64],
        law: &[f64],
        district: &Set,
        parents: &Set,
    ) -> Result<(), Error> {
        let fixed: Vec<_> = self
            .axes
            .iter()
            .filter(|a| !district.contains(&a.id))
            .collect();
        let scope: Vec<_> = self
            .axes
            .iter()
            .filter(|a| district.contains(&a.id) || parents.contains(&a.id))
            .collect();
        let project = |i: usize, axes: &[&Axis]| -> usize {
            axes.iter().map(|a| a.value(i) * a.stride).sum()
        };
        let mut support = vec![0.0; self.cells];
        for (i, &mass) in law.iter().enumerate() {
            *support
                .get_mut(project(i, &fixed))
                .ok_or(Error::InvalidProof)? += mass;
        }
        let mut sums = vec![(0.0, 0.0); self.cells];
        for (i, &risk) in kernel.iter().enumerate() {
            let weight =
                *support.get(project(i, &fixed)).ok_or(Error::InvalidProof)?;
            let (total, mass) = sums
                .get_mut(project(i, &scope))
                .ok_or(Error::InvalidProof)?;
            *total += weight * risk;
            *mass += weight;
        }
        for (i, risk) in kernel.iter_mut().enumerate() {
            let &(total, mass) =
                sums.get(project(i, &scope)).ok_or(Error::InvalidProof)?;
            *risk = positive(total / positive(mass)?)?;
        }
        Ok(())
    }
}

fn positive(v: f64) -> Result<f64, Error> {
    if v.is_finite() && v > 0.0 {
        Ok(v)
    } else {
        Err(Error::Numerical)
    }
}

impl Functional<'_, '_> {
    /// Evaluate the plug-in intervention distribution in canonical row-major
    /// outcome order. This returns point risks only, without intervals. Use
    /// the attached query for provenance. Exact structural validity remains
    /// conditional on the admitted population premises. Each mixed district
    /// pools redundant fixed levels by their empirical frequency conditional
    /// on the district's external parents.
    /// # Errors
    /// Rejects wrong pins, misordered axes, missing support, dense tables over
    /// 65536 cells, more than 8 million kernel cells and numerical failure.
    pub fn estimate(&self, sample: Sample<'_>) -> Result<Vec<f64>, Error> {
        self.estimate_while(sample, || true)
    }

    /// As [Self::estimate], with cooperative cancellation before access,
    /// between factors or fixing divisions, and before returning.
    /// The caller still owns live admission and an atomic release fence.
    /// # Errors
    /// Propagates [Self::estimate] errors and returns [Error::Interrupted]
    /// if the callback withdraws permission to continue.
    pub fn estimate_while(
        &self,
        sample: Sample<'_>,
        mut active: impl FnMut() -> bool,
    ) -> Result<Vec<f64>, Error> {
        let mut checkpoint =
            || active().then_some(()).ok_or(Error::Interrupted);
        checkpoint()?;
        let q = self.query();
        let layout = Layout::new(q, sample)?;
        if sample.counts.contains(&0) {
            return Err(Error::NoSupport);
        }
        let total = sample.counts.iter().map(|&c| f64::from(c)).sum::<f64>();
        let law: Vec<_> = sample
            .counts
            .iter()
            .map(|&c| f64::from(c) / total)
            .collect();
        let mut product = vec![1.0; layout.cells];
        let mut multiply = |factor: Vec<f64>| -> Result<(), Error> {
            for (w, p) in product.iter_mut().zip(factor) {
                *w = positive(*w * p)?;
            }
            Ok(())
        };
        let ancestors = match &self.0.expression {
            Expression::Dag(factors) => {
                for (&node, given) in factors {
                    checkpoint()?;
                    multiply(layout.conditional(&law, node, given)?)?;
                }
                None
            },
            Expression::Product { ancestors, blocks } => {
                let steps: usize =
                    blocks.iter().map(|b| 1 + b.steps.len()).sum();
                if steps * layout.cells > 8_000_000 {
                    return Err(Error::Incomplete);
                }
                for block in blocks {
                    multiply(layout.kernel(
                        &law,
                        q.graph,
                        block,
                        &mut checkpoint,
                    )?)?;
                }
                Some(ancestors)
            },
            Expression::Stuck { .. } => return Err(Error::InvalidProof),
        };
        let results = layout.marginal(&product, q, ancestors)?;
        checkpoint()?;
        Ok(results)
    }
}
