use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{Error, Ref};

/// Raw units before any seed transform. None is a posterior or proof.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Signal {
    /// Lexical relevance, descending.
    Bm25(f64),
    /// Nonnegative metric distance, ascending.
    Distance(f64),
    /// Model-specific recognition relevance, descending.
    Recognition(f64),
    /// Passage prior score, descending.
    Prior(f64),
    /// Pinned reranker score, descending.
    Reranker(f64),
    /// Reciprocal rank fusion score, descending.
    Fusion(f64),
}

/// One offered occurrence and its unmodified signal.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Hit<'a> {
    /// Exact occurrence address.
    pub target: &'a Ref,
    /// Signal in the declared model space.
    pub signal: Signal,
}

/// One homogeneous signal space per type in the compact profile.
pub struct Channel<'a> {
    /// All offered hits including eventual discards.
    pub hits: &'a [Hit<'a>],
    /// Nonnegative relative mass.
    pub coefficient: f64,
    /// Maximum ranked seed count.
    pub cap: u32,
    /// Positive reciprocal rank offset.
    pub offset: f64,
}

pub(crate) fn weight(value: f64) -> Result<f64, Error> {
    if value.is_finite() && value >= 0. {
        Ok(value.max(0.))
    } else {
        Err(Error::InvalidTuple)
    }
}

impl Signal {
    fn order(self) -> Result<(u8, f64), Error> {
        let (kind, key) = match self {
            Self::Bm25(v) => (0, -weight(v)?),
            Self::Distance(v) => (1, weight(v)?),
            Self::Recognition(v) => (2, -v),
            Self::Prior(v) => (3, -v),
            Self::Reranker(v) => (4, -v),
            Self::Fusion(v) => (5, -weight(v)?),
        };
        if !key.is_finite() {
            return Err(Error::InvalidTuple);
        }
        Ok((kind, if key == 0. { 0. } else { key }))
    }
}

pub(crate) type Positions<'a> = BTreeMap<&'a Ref, usize>;

fn ranked(
    channel: &Channel<'_>,
    positions: &Positions<'_>,
) -> Result<(u8, Vec<(usize, f64)>), Error> {
    let mut seen = BTreeSet::new();
    let mut hits = Vec::new();
    let mut kind = None;
    for hit in channel.hits {
        let index = *positions.get(hit.target).ok_or(Error::Denied)?;
        let (tag, key) = hit.signal.order()?;
        if kind.replace(tag).is_some_and(|old| old != tag) ||
            !seen.insert(index)
        {
            return Err(Error::InvalidTuple);
        }
        hits.push((index, key));
    }
    hits.sort_unstable_by(|(i, a), (j, b)| a.total_cmp(b).then(i.cmp(j)));
    hits.truncate(usize::try_from(channel.cap).map_err(|_| Error::Budget)?);
    for ((_, value), rank) in hits.iter_mut().zip(1_u32..=u32::MAX) {
        *value = 1. / weight(channel.offset + f64::from(rank))?;
    }
    Ok((kind.unwrap_or(u8::MAX), hits))
}

type Active = BTreeMap<u8, (f64, Vec<(usize, f64)>)>;

fn available(
    channels: &[Channel<'_>],
    positions: &Positions<'_>,
) -> Result<Active, Error> {
    let mut active = BTreeMap::new();
    for channel in channels {
        let coefficient = weight(channel.coefficient)?;
        if weight(channel.offset)? == 0. {
            return Err(Error::InvalidTuple);
        }
        let (tag, hits) = ranked(channel, positions)?;
        if coefficient > 0. &&
            !hits.is_empty() &&
            active.insert(tag, (coefficient, hits)).is_some()
        {
            return Err(Error::InvalidTuple);
        }
    }
    Ok(active)
}

pub(crate) fn seeds(
    channels: &[Channel<'_>],
    positions: &Positions<'_>,
) -> Result<Option<Vec<f64>>, Error> {
    let active = available(channels, positions)?;
    let total = weight(active.values().map(|(c, _)| c).sum())?;
    if total == 0. {
        return Ok(None);
    }
    let mut p = vec![0.; positions.len()];
    for (coefficient, hits) in active.into_values() {
        let sum = weight(hits.iter().map(|(_, value)| value).sum())?;
        for (index, value) in hits {
            let target = p.get_mut(index).ok_or(Error::InvalidTuple)?;
            *target = weight(*target + (coefficient / total) * (value / sum))?;
        }
    }
    Ok(Some(p))
}

pub(crate) fn reciprocal_ranks(
    channels: &[Channel<'_>],
    positions: &Positions<'_>,
) -> Result<BTreeMap<usize, f64>, Error> {
    let mut scores = BTreeMap::new();
    let active = available(channels, positions)?;
    if active.is_empty() {
        return Err(Error::Unavailable);
    }
    for (coefficient, hits) in active.into_values() {
        for (index, value) in hits {
            let score = scores.entry(index).or_insert(0.);
            *score = weight(*score + coefficient * value)?;
        }
    }
    Ok(scores)
}
