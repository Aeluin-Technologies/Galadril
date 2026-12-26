//! Strict response checks before staging the imported candidate.
use std::collections::{BTreeMap, BTreeSet};

use amarth_graph::{CandidateGraph, Edge, Family, Limits};

use super::*;

fn design(p: &Profile) -> Result<(), Error> {
    let a = p.assumptions;
    if [
        a.regular_sampling,
        a.stationary,
        a.sufficient,
        a.faithful,
        a.markov,
        a.within_tick_acyclic,
        a.adequate_history,
        a.valid_serial_ci,
        a.selection_free,
    ]
    .into_iter()
    .any(|v| v != Some(true)) ||
        p.variables.len() < 2 ||
        p.max_lag == 0
    {
        return Err(Error::Design);
    }
    let mut ids = BTreeSet::new();
    for variable in &p.variables {
        let id = variable.id();
        if id.study() != p.study ||
            id.tick().is_some() ||
            !ids.insert(id) ||
            variable.role() != Role::Observed ||
            variable.domain() != amarth_graph::Domain::Real
        {
            return Err(Error::Design);
        }
    }
    Ok(())
}

fn binding(p: &Profile, f: &Frame<'_>) -> Result<(), Error> {
    let width = p.variables.len();
    let count = width
        .checked_mul(width)
        .and_then(|n| n.checked_mul(usize::from(p.max_lag) + 1))
        .ok_or(Error::Budget)?;
    if count > 65_536 || f.ambiguous_triples.len() > 65_536 {
        return Err(Error::Budget);
    }
    if f.cells.len() != count || f.axes != ["source", "target", "lag"] {
        return Err(Error::Layout);
    }
    let correction = match (p.stage, p.correction) {
        (_, Correction::None) => "none",
        (Stage::Final, Correction::LaggedBh) => "fdr_bh",
        (Stage::Skeleton, Correction::LaggedBh) => return Err(Error::Binding),
    };
    if f.method != "run_pcmciplus" ||
        f.version != "5.2.10.1" ||
        f.fdr_method != correction ||
        &f.profile != p ||
        p.protocol.scope() != p.study.scope()
    {
        return Err(Error::Binding);
    }
    design(p)
}

impl Code {
    fn parse(token: &str, stage: Stage, lag: u16) -> Result<Self, Error> {
        let mark = match token {
            "" => Self::Absent,
            "-->" => Self::Forward,
            "<--" if lag == 0 => Self::Reverse,
            "o-o" if lag == 0 => Self::Unoriented,
            "x-x" if lag == 0 && stage == Stage::Final => Self::Conflict,
            "o?o" if lag == 0 && stage == Stage::Skeleton => Self::Interim,
            "-?>" if stage == Stage::Skeleton => Self::InterimForward,
            "<?-" if lag == 0 && stage == Stage::Skeleton => {
                Self::InterimReverse
            },
            _ => return Err(Error::Mark),
        };
        Ok(mark)
    }

    fn mirror(self) -> Self {
        match self {
            Self::Forward => Self::Reverse,
            Self::Reverse => Self::Forward,
            Self::InterimForward => Self::InterimReverse,
            Self::InterimReverse => Self::InterimForward,
            other => other,
        }
    }
}

fn significance(
    cell: &RawCell<'_>,
    p: &Profile,
    lag: u16,
) -> Result<Significance, Error> {
    if !(0.0..=1.0).contains(&cell.p_matrix) ||
        !(-1.0..=1.0).contains(&cell.val_matrix)
    {
        return Err(Error::Numeric);
    }
    if cell.source == cell.target {
        if !cell.mark.is_empty() ||
            cell.p_matrix != 1.0 ||
            cell.val_matrix != 0.0 ||
            !cell.separator.is_empty()
        {
            return Err(Error::Mirror);
        }
        Ok(Significance::DiagonalPlaceholder)
    } else if lag > 0 && p.correction == Correction::LaggedBh {
        Ok(Significance::AdjustedQ(cell.p_matrix))
    } else {
        Ok(Significance::RawP(cell.p_matrix))
    }
}

fn check_separator(
    cell: &RawCell<'_>,
    observed: &BTreeSet<VariableId>,
    max_lag: u16,
) -> Result<(), Error> {
    let mut seen = BTreeSet::new();
    for &id in &cell.separator {
        if !observed.contains(&id.at(0)) ||
            !id.tick()
                .is_some_and(|t| (-i64::from(max_lag)..=0).contains(&t)) ||
            id == cell.source ||
            id == cell.target ||
            !seen.insert(id)
        {
            return Err(Error::Witness);
        }
    }
    Ok(())
}

fn decode(p: &Profile, frame: &Frame<'_>) -> Result<Vec<Cell>, Error> {
    let mut rows = frame.cells.iter();
    let observed = p.variables.iter().map(|v| v.id().at(0)).collect();
    let mut cells = Vec::with_capacity(frame.cells.len());
    let mut remaining = 262_144_usize;
    for x in &p.variables {
        for y in &p.variables {
            for lag in 0..=p.max_lag {
                let c = rows.next().ok_or(Error::Layout)?;
                if c.source != x.id().at(-i64::from(lag)) ||
                    c.target != y.id().at(0)
                {
                    return Err(Error::Layout);
                }
                remaining = remaining
                    .checked_sub(c.separator.len())
                    .ok_or(Error::Budget)?;
                check_separator(c, &observed, p.max_lag)?;
                cells.push(Cell {
                    source: c.source,
                    target: c.target,
                    mark: Code::parse(c.mark, p.stage, lag)?,
                    significance: significance(c, p, lag)?,
                    statistic: c.val_matrix,
                    separator: c.separator.clone(),
                });
            }
        }
    }
    Ok(cells)
}

type Index<'a> = BTreeMap<(VariableId, VariableId), &'a Cell>;

fn contemporaneous(p: &Profile, index: &Index<'_>) -> Result<(), Error> {
    let mut edges = Vec::new();
    for (&(a, b), c) in index {
        if a.tick() != Some(0) {
            continue;
        }
        let reverse = index.get(&(b, a)).ok_or(Error::Mirror)?;
        if c.mark.mirror() != reverse.mark ||
            c.significance != reverse.significance ||
            c.statistic != reverse.statistic
        {
            return Err(Error::Mirror);
        }
        if c.mark == Code::Forward {
            edges.push(
                Edge::directed(a, b, p.protocol).map_err(|_| Error::Mirror)?,
            );
        }
    }
    let variables = p
        .variables
        .iter()
        .map(|v| Variable::new(v.id().at(0), v.domain(), v.role()))
        .collect::<Result<_, _>>()
        .map_err(|_| Error::Design)?;
    CandidateGraph::new(
        p.study,
        p.protocol,
        Family::Dag,
        variables,
        edges,
        Limits::default(),
    )
    .and_then(CandidateGraph::validate)
    .map_err(|_| Error::Cycle)?;
    Ok(())
}

fn ambiguous(frame: &Frame<'_>, index: &Index<'_>) -> Result<(), Error> {
    let adjacent = |a, b| index.get(&(a, b)).map(|c| c.mark != Code::Absent);
    for &(x, m, y) in &frame.ambiguous_triples {
        if frame.profile.stage != Stage::Final ||
            x == y ||
            adjacent(x, m) != Some(true) ||
            adjacent(m, y) != Some(true) ||
            adjacent(x, y) != Some(false)
        {
            return Err(Error::Witness);
        }
    }
    Ok(())
}

/// Decode a pinned source × target × nonnegative lag tensor into temporal
/// study occurrences. No thresholding or inference from absent values occurs.
/// # Errors
/// Refuses incompatible designs, misbound or incomplete frames, unsupported
/// marks, invalid numbers, inconsistent mirrors, cycles and invalid witnesses.
pub fn import(expected: &Profile, frame: &Frame<'_>) -> Result<Tensor, Error> {
    binding(expected, frame)?;
    let cells = decode(expected, frame)?;
    let index = cells.iter().map(|c| ((c.source, c.target), c)).collect();
    contemporaneous(expected, &index)?;
    ambiguous(frame, &index)?;
    Ok(Tensor {
        profile: expected.clone(),
        cells,
        triples: frame.ambiguous_triples.clone(),
    })
}
