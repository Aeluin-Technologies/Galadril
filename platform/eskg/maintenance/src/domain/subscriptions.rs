use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{Error, Extent, Key, Kind, Record, Ref};

/// One versioned read of an admitted issuer and kind, even when empty.
/// A temporal subscription intersects known times only. Use the full
/// partition for definitions with unknown or non-indexable predicates.
#[derive(Clone, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub struct Subscription {
    pub(crate) selector: Ref,
    issuer: Key,
    kind: Kind,
    window: Option<Extent>,
}

impl Subscription {
    /// Subscribe to a point, half-open interval or open-ended window.
    ///
    /// # Errors
    /// Rejects unknown windows, malformed issuer names and non-selector
    /// references.
    pub fn new(
        selector: Ref,
        issuer: &str,
        kind: Kind,
        window: Extent,
    ) -> Result<Self, Error> {
        if window == Extent::Unknown {
            return Err(Error::InvalidTime);
        }
        let mut read = Self::partition(selector, issuer, kind)?;
        read.window = Some(window);
        Ok(read)
    }

    /// Subscribe to all occurrences, including undated ones.
    ///
    /// # Errors
    /// Rejects malformed issuer names and non-selector references.
    pub fn partition(
        selector: Ref,
        issuer: &str,
        kind: Kind,
    ) -> Result<Self, Error> {
        if selector.kind() != Kind::Selector || kind == Kind::Selector {
            return Err(Error::InvalidTuple);
        }
        Ok(Self {
            selector,
            issuer: Key::new(issuer)?,
            kind,
            window: None,
        })
    }

    /// Pinned definition identity to authenticate during admission.
    pub fn selector(&self) -> &Ref {
        &self.selector
    }

    /// Target partition issuer.
    pub fn issuer(&self) -> &str {
        self.issuer.as_str()
    }

    /// Target structural kind.
    pub fn kind(&self) -> Kind {
        self.kind
    }

    /// Authorized time range. None means the entire partition.
    pub fn window(&self) -> Option<Extent> {
        self.window
    }

    fn matches(&self, record: &Record) -> bool {
        self.selector.tenant() == record.reference.tenant() &&
            self.kind == record.reference.kind() &&
            self.issuer.as_str() == record.reference.issuer() &&
            self.window.is_none_or(|w| w.overlaps(record.extent))
    }
}

#[derive(Default, Debug, Eq, PartialEq)]
pub(crate) struct Subscriptions {
    pub(crate) reads: BTreeMap<Ref, Subscription>,
    partitions: BTreeMap<Kind, BTreeMap<String, BTreeSet<Subscription>>>,
}

impl Subscriptions {
    pub(crate) fn insert(&mut self, read: Subscription) -> Result<(), Error> {
        if self
            .reads
            .insert(read.selector.clone(), read.clone())
            .is_some()
        {
            return Err(Error::Conflict);
        }
        self.partitions
            .entry(read.kind)
            .or_default()
            .entry(read.issuer.as_str().to_owned())
            .or_default()
            .insert(read);
        Ok(())
    }

    pub(crate) fn candidates(
        &self,
        record: &Record,
    ) -> impl Iterator<Item = &Subscription> {
        self.partitions
            .get(&record.reference.kind())
            .and_then(|by_issuer| by_issuer.get(record.reference.issuer()))
            .into_iter()
            .flatten()
    }
}

/// Maximum row versus predicate comparisons per build or repair, including
/// old and new images, implicit producer edges and zero-hit lookups.
pub const SCAN_LIMIT: usize = 1_048_576;

pub(crate) struct Scan<'a> {
    pub(crate) cancel: &'a dyn eskg_core::Cancellation,
    remaining: usize,
}

impl<'a> Scan<'a> {
    pub(crate) fn new(cancel: &'a dyn eskg_core::Cancellation) -> Self {
        Self {
            cancel,
            remaining: SCAN_LIMIT,
        }
    }

    pub(crate) fn matches(
        &mut self,
        read: &Subscription,
        row: &Record,
    ) -> Result<bool, Error> {
        super::influence::check(self.cancel)?;
        self.remaining = self.remaining.checked_sub(1).ok_or(Error::Budget)?;
        Ok(read.matches(row))
    }
}
