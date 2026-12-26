//! Finite inclusion diagnostics within an admitted sampling frame.

use amarth_graph::{Domain, VariableId};

use crate::{Discriminator, Error, Evidence, Explanation};

/// Support of an observable pair in the supplied finite frame.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum CellSupport {
    /// No eligible units in this cell.
    MissingFromFrame,
    /// Eligible units exist but none were included.
    Removed,
    /// At least one included unit.
    Retained,
}

/// Exact descriptive comparison. Neither equality nor difference of these
/// empirical laws identifies a sampling mechanism or population effect.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct InclusionComparison {
    /// Exposure, inclusion indicator and outcome in query order.
    pub variables: [VariableId; 3],
    /// Immutable study, cut, graph, assumptions and sampling-frame plan.
    pub evidence: Evidence,
    /// Support in order (X,Y) = 00, 01, 10, 11.
    pub support: [CellSupport; 4],
    /// Selected relative frequencies differ from the eligible frame.
    pub selection_shift: bool,
    /// Selected relative frequencies equal the rival observable law.
    pub matches_rival: bool,
}

fn total([a, b, c, d]: [u32; 4]) -> Result<u64, Error> {
    let sum = crate::frequencies::total(a, b, c, d);
    if sum == 0 {
        return Err(Error::InvalidDesign);
    }
    Ok(sum)
}

// Each sum is below 2^34 and each cross product below 2^66.
fn same_law(left: [u32; 4], right: [u32; 4]) -> Result<bool, Error> {
    let a = total(left)?;
    let b = total(right)?;
    Ok(left
        .into_iter()
        .zip(right)
        .all(|(x, y)| crate::frequencies::equal_fraction(x, a, y, b)))
}

fn check_design(selection: &Explanation<'_>) -> Result<(), Error> {
    let [x, d, y] = selection.variables();
    let graph = selection.graph();
    let binary = |id| {
        graph
            .variable(id)
            .is_some_and(|v| v.domain() == Domain::Binary)
    };
    if selection.discriminator() != Some(Discriminator::SamplingFrame) ||
        ![x, d, y].into_iter().all(binary) ||
        graph
            .edges()
            .iter()
            .filter_map(|edge| edge.direction())
            .any(|(parent, child)| child == d && parent != x && parent != y)
    {
        return Err(Error::InvalidDesign);
    }
    Ok(())
}

/// Compare three count tables in fixed (X,Y) order 00, 01, 10, 11.
/// The frame counts eligible units before selection. Selected counts are a
/// subset. The rival supplies observable counts on the same measurement scale.
/// The host must bind all three authorized tables and their axes to the
/// explanation's immutable assumptions manifest and sampling-frame plan.
/// No unauthorized cell may be replaced by zero.
///
/// # Errors
/// Rejects empty totals, impossible subsets, unresolved sampling plans,
/// nonbinary variables and omitted parents of the inclusion indicator.
pub fn compare_inclusion(
    selection: &Explanation<'_>,
    frame: [u32; 4],
    selected: [u32; 4],
    rival: [u32; 4],
) -> Result<InclusionComparison, Error> {
    check_design(selection)?;
    let mut support = [CellSupport::Retained; 4];
    for ((slot, eligible), included) in
        support.iter_mut().zip(frame).zip(selected)
    {
        if included > eligible {
            return Err(Error::InvalidDesign);
        }
        if eligible == 0 {
            *slot = CellSupport::MissingFromFrame;
        } else if included == 0 {
            *slot = CellSupport::Removed;
        }
    }
    Ok(InclusionComparison {
        variables: selection.variables(),
        evidence: selection.evidence(),
        support,
        selection_shift: !same_law(frame, selected)?,
        matches_rival: same_law(selected, rival)?,
    })
}
