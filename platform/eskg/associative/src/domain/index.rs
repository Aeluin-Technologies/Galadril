use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{Cancellation, ChangeBatch, Error, Key, Kind, Ref, Snapshot};

use super::channels::{Hit, Signal, weight};
use super::walk::check;

/// Immutable admitted passage data. The profile pins one tokenizer, embedding
/// space, dimension, query role and Euclidean distance.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Segment<'a> {
    /// Exact occurrence address.
    pub id: &'a Ref,
    /// Tokens in document order.
    pub tokens: &'a [Key],
    /// Finite coordinates in the pinned space.
    pub vector: &'a [f64],
}

/// Private per-projection postings and exact vector segments. The host must
/// reauthorize the complete manifest before reuse. Rebuild on scope changes.
#[derive(Debug, PartialEq)]
pub struct Index<'a> {
    snapshot: &'a Snapshot,
    dimensions: usize,
    limit: usize,
    tokens: usize,
    documents: BTreeMap<&'a Ref, Segment<'a>>,
    postings: BTreeMap<Key, BTreeMap<&'a Ref, u32>>,
}

fn count(value: usize) -> Result<f64, Error> {
    u32::try_from(value)
        .map(f64::from)
        .map_err(|_| Error::Budget)
}

impl<'a> Index<'a> {
    /// Build a complete cold index. The combined document, token and
    /// coordinate count is bounded by limit.
    ///
    /// # Errors
    /// Rejects missing or extra passages, invalid dimensions, malformed
    /// vectors, budget exhaustion and cancellation.
    pub fn build(
        snapshot: &'a Snapshot,
        segments: &[Segment<'a>],
        dimensions: usize,
        limit: usize,
        cancel: &dyn Cancellation,
    ) -> Result<Self, Error> {
        check(cancel)?;
        if dimensions == 0 || snapshot.selectors().is_empty() {
            return Err(Error::InvalidTuple);
        }
        Self {
            snapshot,
            dimensions,
            limit,
            tokens: 0,
            documents: BTreeMap::new(),
            postings: BTreeMap::new(),
        }
        .insert(segments, cancel)
    }

    fn insert(
        mut self,
        segments: &[Segment<'a>],
        cancel: &dyn Cancellation,
    ) -> Result<Self, Error> {
        if self.snapshot.records().len() > self.limit ||
            segments.len() > self.limit
        {
            return Err(Error::Budget);
        }
        let mut missing = BTreeSet::new();
        for row in self.snapshot.records() {
            if row.reference.kind() == Kind::Passage &&
                !self.documents.contains_key(&row.reference)
            {
                missing.insert(&row.reference);
            }
        }
        let count = self
            .documents
            .len()
            .checked_add(segments.len())
            .ok_or(Error::Budget)?;
        let occupied = self
            .dimensions
            .checked_add(1)
            .and_then(|n| n.checked_mul(count))
            .ok_or(Error::Budget)?;
        let available =
            self.limit.checked_sub(occupied).ok_or(Error::Budget)?;
        for &segment in segments {
            check(cancel)?;
            if !missing.remove(segment.id) {
                return Err(Error::Denied);
            }
            self.tokens = self
                .tokens
                .checked_add(segment.tokens.len())
                .ok_or(Error::Budget)?;
            if self.tokens > available {
                return Err(Error::Budget);
            }
            if segment.vector.len() != self.dimensions ||
                segment.vector.iter().any(|v| !v.is_finite())
            {
                return Err(Error::InvalidTuple);
            }
            for token in segment.tokens {
                let bucket = self.postings.entry(token.clone()).or_default();
                let frequency = bucket.entry(segment.id).or_default();
                *frequency = frequency.checked_add(1).ok_or(Error::Budget)?;
            }
            self.documents.insert(segment.id, segment);
        }
        if !missing.is_empty() {
            return Err(Error::Unavailable);
        }
        check(cancel)?;
        Ok(self)
    }

    /// Consume the previous generation and install exactly the passage
    /// replacements for a consecutive, independently recomputed delta.
    /// On any failure discard the staged generation and rebuild cold.
    ///
    /// # Errors
    /// Rejects scope changes, skipped frontiers, incomplete or stale deltas,
    /// invalid segment data, exhausted budgets and cancellation.
    pub fn advance(
        mut self,
        next: &'a Snapshot,
        delta: &ChangeBatch,
        replacements: &[Segment<'a>],
        cancel: &dyn Cancellation,
    ) -> Result<Self, Error> {
        check(cancel)?;
        if next.records().len() > self.limit {
            return Err(Error::Budget);
        }
        if next.selectors().is_empty() ||
            &self.snapshot.changes_to(next, delta.key().clone())? != delta
        {
            return Err(Error::Conflict);
        }
        for change in delta.changes() {
            check(cancel)?;
            if let Some(old) = &change.before &&
                let Some(segment) = self.documents.remove(&old.reference)
            {
                self.tokens = self
                    .tokens
                    .checked_sub(segment.tokens.len())
                    .ok_or(Error::Conflict)?;
                for token in segment.tokens {
                    if let Some(bucket) = self.postings.get_mut(token) {
                        bucket.remove(segment.id);
                        if bucket.is_empty() {
                            self.postings.remove(token);
                        }
                    }
                }
            }
        }
        self.snapshot = next;
        self.insert(replacements, cancel)
    }

    /// Exact admitted BM25, one contribution per distinct query term.
    ///
    /// # Errors
    /// Rejects invalid parameters, nonfinite totals, unrepresentable counts,
    /// oversized queries and cancellation.
    pub fn lexical(
        &self,
        query: &[Key],
        k1: f64,
        b: f64,
        cancel: &dyn Cancellation,
    ) -> Result<Vec<Hit<'a>>, Error> {
        check(cancel)?;
        if weight(k1)? == 0. || weight(b)? > 1. {
            return Err(Error::InvalidTuple);
        }
        if query.len() > self.limit {
            return Err(Error::Budget);
        }
        if self.tokens == 0 {
            return Ok(vec![]);
        }
        let n = count(self.documents.len())?;
        let average = count(self.tokens)? / n;
        let mut scores = BTreeMap::new();
        for term in query.iter().collect::<BTreeSet<_>>() {
            check(cancel)?;
            let Some(bucket) = self.postings.get(term) else {
                continue;
            };
            let df = count(bucket.len())?;
            let idf = inverse_frequency(n, df);
            for (&id, &frequency) in bucket {
                let doc = self.documents.get(id).ok_or(Error::Conflict)?;
                let length = count(doc.tokens.len())?;
                let tf = f64::from(frequency);
                let score = scores.entry(id).or_insert(0.);
                *score = bm25(*score, idf, tf, length, average, k1, b)?;
            }
        }
        let hits = scores
            .into_iter()
            .map(|(target, value)| Hit {
                target,
                signal: Signal::Bm25(value),
            })
            .collect();
        check(cancel)?;
        Ok(hits)
    }

    /// Exact Euclidean distances, returned in stable occurrence order.
    ///
    /// # Errors
    /// Rejects incompatible dimensions, invalid coordinates, arithmetic
    /// overflow and cancellation.
    pub fn distances(
        &self,
        query: &[f64],
        cancel: &dyn Cancellation,
    ) -> Result<Vec<Hit<'a>>, Error> {
        check(cancel)?;
        if query.len() != self.dimensions ||
            query.iter().any(|v| !v.is_finite())
        {
            return Err(Error::InvalidTuple);
        }
        let mut hits = Vec::with_capacity(self.documents.len());
        for doc in self.documents.values() {
            check(cancel)?;
            let distance = euclidean(doc.vector, query)?;
            hits.push(Hit {
                target: doc.id,
                signal: Signal::Distance(distance),
            });
        }
        check(cancel)?;
        Ok(hits)
    }
}

pub(crate) fn inverse_frequency(n: f64, df: f64) -> f64 {
    ((n - df + 0.5) / (df + 0.5)).ln_1p()
}

pub(crate) fn bm25(
    score: f64,
    idf: f64,
    tf: f64,
    length: f64,
    average: f64,
    k1: f64,
    b: f64,
) -> Result<f64, Error> {
    let denominator = weight(tf + k1 * (1. - b + b * length / average))?;
    weight(score + idf * tf * (k1 + 1.) / denominator)
}

pub(crate) fn euclidean(left: &[f64], right: &[f64]) -> Result<f64, Error> {
    if left.len() != right.len() {
        return Err(Error::InvalidTuple);
    }
    let mut distance = 0_f64;
    for (a, b) in left.iter().zip(right) {
        distance = weight(distance.hypot(a - b))?;
    }
    Ok(distance)
}
