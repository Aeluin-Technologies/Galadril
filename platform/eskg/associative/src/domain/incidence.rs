use eskg_core::{Error, Ref};

use super::channels::{Positions, weight};

/// Direction-specific channels. An absent direction never creates a reverse
/// link.
#[derive(Clone, Copy, Debug, Eq, PartialEq, Ord, PartialOrd)]
pub enum Relation {
    /// Participant to reified assertion.
    IntoAssertion,
    /// Assertion to named participant.
    OutOfAssertion,
    /// Explicit mention or membership.
    Mention,
    /// Explicit similarity with its own evidence.
    Similarity,
}

/// One authorized directed incidence. Repeated participants retain ordinals.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Link<'a> {
    /// Admitted source.
    pub from: &'a Ref,
    /// Admitted destination.
    pub to: &'a Ref,
    /// Admitted dependency pin for this extraction or assertion.
    pub evidence: &'a Ref,
    /// Unique site within source, channel and evidence.
    pub ordinal: u32,
    /// Contribution family.
    pub channel: Relation,
    /// Nonnegative pre-normalization contribution.
    pub weight: f64,
}

impl Link<'_> {
    fn key(&self) -> (&Ref, Relation, &Ref, u32) {
        (self.from, self.channel, self.evidence, self.ordinal)
    }
}

pub(crate) struct Arc<'a> {
    pub from: usize,
    pub to: usize,
    pub link: Link<'a>,
    pub probability: f64,
}

pub(crate) struct Rows<'a> {
    pub arcs: Vec<Arc<'a>>,
    pub dangling: Vec<bool>,
}

fn normalize(
    row: &mut [Arc<'_>],
    coefficients: &[f64; 4],
) -> Result<bool, Error> {
    let mut active = 0.;
    for group in row.chunk_by_mut(|a, b| a.link.channel == b.link.channel) {
        let first = group.first().ok_or(Error::InvalidTuple)?;
        let coefficient = *coefficients
            .get(first.link.channel as usize)
            .ok_or(Error::InvalidTuple)?;
        let sum = weight(group.iter().map(|a| a.link.weight).sum())?;
        if sum > 0. && coefficient > 0. {
            active = weight(active + coefficient)?;
            for arc in group {
                arc.probability = weight(arc.link.weight / sum)?;
            }
        }
    }
    if active == 0. {
        return Ok(true);
    }
    for arc in row.iter_mut().filter(|arc| arc.probability > 0.) {
        arc.probability = weight(
            arc.probability *
                (coefficients
                    .get(arc.link.channel as usize)
                    .ok_or(Error::InvalidTuple)? /
                    active),
        )?;
    }
    Ok(false)
}

pub(crate) fn transitions<'a>(
    links: &[Link<'a>],
    positions: &Positions<'_>,
    coefficients: [f64; 4],
) -> Result<Rows<'a>, Error> {
    for coefficient in coefficients {
        weight(coefficient)?;
    }
    let mut arcs = Vec::with_capacity(links.len());
    for &link in links {
        weight(link.weight)?;
        let n = positions.len();
        let position = |id: &Ref| positions.get(id).copied().unwrap_or(n);
        let from = position(link.from);
        let to = position(link.to);
        if !crate::kernel::admitted(from, to, position(link.evidence), n) {
            return Err(Error::Denied);
        }
        arcs.push(Arc {
            from,
            to,
            link,
            probability: 0.,
        });
    }
    arcs.sort_unstable_by(|a, b| a.link.key().cmp(&b.link.key()));
    if arcs
        .chunk_by(|a, b| a.link.key() == b.link.key())
        .any(|chunk| chunk.len() > 1)
    {
        return Err(Error::Conflict);
    }
    let mut dangling = vec![true; positions.len()];
    for row in arcs.chunk_by_mut(|a, b| a.from == b.from) {
        let source = row.first().ok_or(Error::InvalidTuple)?.from;
        *dangling.get_mut(source).ok_or(Error::InvalidTuple)? =
            normalize(row, &coefficients)?;
    }
    Ok(Rows { arcs, dangling })
}
