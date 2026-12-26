use std::collections::BTreeMap;

use eskg_core::{Cancellation, Error, Key, Ref};

use super::limits::{DIM, ITEMS, SLOT, TOKENS};
use crate::domain::walk::check;

pub(super) type Terms = BTreeMap<Key, u32>;

/// One immutable, already admitted occurrence in snapshot order.
#[derive(Clone, Copy)]
pub struct Session<'a> {
    /// Exact occurrence address.
    pub id: &'a Ref,
    /// Single normalized, bounded UTF-8 session line.
    pub text: &'a str,
}

/// Trusted, pinned, deterministic adapter. It must remain pure across
/// replays, bound scratch allocations and never perform external effects.
pub trait SessionFeatures {
    /// Emit one validated token at a time in source order without a token
    /// list.
    ///
    /// # Errors
    /// Propagate emission failures immediately and reject malformed input.
    fn tokens(
        &self,
        text: &str,
        emit: &mut dyn FnMut(&str) -> Result<(), Error>,
    ) -> Result<(), Error>;

    /// Write 1024 coordinates into a zeroed buffer. None identifies the
    /// separately admitted query. All document frequencies are global.
    ///
    /// # Errors
    /// Reject missing pins, incompatible representations or invalid
    /// arithmetic.
    fn vector(
        &self,
        id: Option<&Ref>,
        tf: &BTreeMap<Key, u32>,
        df: &BTreeMap<Key, u32>,
        documents: u32,
        out: &mut [f64],
    ) -> Result<(), Error>;
}

pub(super) struct Counts {
    pub terms: Terms,
    pub length: usize,
}

impl Counts {
    pub fn read(
        features: &dyn SessionFeatures,
        text: &str,
        limit: usize,
        cancel: &dyn Cancellation,
    ) -> Result<Self, Error> {
        check(cancel)?;
        let mut terms = Terms::new();
        let mut length = 0;
        let mut accept = |term: &str| {
            if length >= limit {
                return Err(Error::Budget);
            }
            if length % 1024 == 0 {
                check(cancel)?;
            }
            let key = Key::new(term)?;
            length += 1;
            *terms.entry(key).or_default() += 1;
            Ok(())
        };
        let mut status = Ok(());
        features.tokens(text, &mut |term| {
            status = status.and_then(|()| accept(term));
            status
        })?;
        status?;
        Ok(Self { terms, length })
    }
}

pub(super) struct Corpus<'a> {
    pub docs: &'a [Session<'a>],
    pub features: &'a dyn SessionFeatures,
    pub df: Terms,
    pub total: usize,
    pub longest: usize,
    pub n: u32,
    lengths: Vec<usize>,
}

impl<'a> Corpus<'a> {
    pub fn collect(
        docs: &'a [Session<'a>],
        features: &'a dyn SessionFeatures,
        cancel: &dyn Cancellation,
    ) -> Result<Self, Error> {
        let mut df = Terms::new();
        let mut total = 0;
        let mut longest = 0;
        let mut lengths = Vec::with_capacity(docs.len());
        for doc in docs {
            let limit =
                (ITEMS - df.len()).min(ITEMS - SLOT).min(TOKENS - total);
            let counts = Counts::read(features, doc.text, limit, cancel)?;
            total += counts.length;
            longest = longest.max(counts.length);
            lengths.push(counts.length);
            for term in counts.terms.into_keys() {
                if df.len() + longest >= ITEMS && !df.contains_key(&term) {
                    return Err(Error::Budget);
                }
                *df.entry(term).or_default() += 1;
            }
        }
        let n = u32::try_from(docs.len()).map_err(|_| Error::Budget)?;
        Ok(Self {
            docs,
            features,
            df,
            total,
            longest,
            n,
            lengths,
        })
    }

    pub fn encode(
        &self,
        id: Option<&Ref>,
        tf: &Terms,
        vector: &mut [f64],
    ) -> Result<(), Error> {
        if vector.len() != DIM {
            return Err(Error::InvalidTuple);
        }
        vector.fill(0.);
        self.features.vector(id, tf, &self.df, self.n, vector)?;
        if vector.iter().any(|x| !x.is_finite()) {
            return Err(Error::InvalidTuple);
        }
        Ok(())
    }

    pub fn replay(
        &self,
        index: usize,
        vector: &mut [f64],
        cancel: &dyn Cancellation,
    ) -> Result<Counts, Error> {
        let doc = self.docs.get(index).ok_or(Error::Conflict)?;
        let length = *self.lengths.get(index).ok_or(Error::Conflict)?;
        let counts = Counts::read(self.features, doc.text, length, cancel)?;
        if counts.length != length ||
            counts.terms.keys().any(|k| !self.df.contains_key(k))
        {
            return Err(Error::Conflict);
        }
        self.encode(Some(doc.id), &counts.terms, vector)?;
        Ok(counts)
    }
}
