use super::influence::check;
use super::invariants::consolidate;
use crate::{Dependencies, INDEX_LIMIT};
use eskg_core::{
    Cancellation, ChangeBatch, Error, InfluenceKind, Record, Ref, Snapshot,
};
use std::collections::{BTreeMap, BTreeSet};

/// A proposed admitted generation, including the complete influence manifest.
/// This input confers no read or release authority.
#[derive(Debug, Eq, PartialEq)]
pub struct Cut {
    pub(crate) snapshot: Snapshot,
    pub(crate) index: Dependencies,
}

impl Cut {
    /// Pair an admitted snapshot with its proposed dependencies. Checked on use.
    pub fn new(snapshot: Snapshot, index: Dependencies) -> Self {
        Self { snapshot, index }
    }

    /// Scoped, immutable source projection.
    pub fn snapshot(&self) -> &Snapshot {
        &self.snapshot
    }

    /// Exact data and control dependencies.
    pub fn dependencies(&self) -> &Dependencies {
        &self.index
    }

    pub(crate) fn keys(&self) -> impl Iterator<Item = &Ref> {
        self.snapshot
            .records()
            .iter()
            .map(|r| &r.reference)
            .chain(self.snapshot.selectors())
    }

    pub(crate) fn validate(
        &mut self,
        cancel: &dyn Cancellation,
    ) -> Result<(), Error> {
        if self.snapshot.records().len() > INDEX_LIMIT
            || self.snapshot.selectors().len() > INDEX_LIMIT
        {
            return Err(Error::Budget);
        }
        if !self
            .index
            .subscriptions
            .reads
            .keys()
            .eq(self.snapshot.selectors())
        {
            return Err(Error::Unavailable);
        }
        let admitted: BTreeSet<_> = self.keys().collect();
        for (consumer, inputs) in &self.index.incoming {
            check(cancel)?;
            if !admitted.contains(consumer)
                || inputs.iter().any(|e| !admitted.contains(&e.input))
            {
                return Err(Error::Scope);
            }
        }
        self.index.link_producers(self.snapshot.records(), cancel)?;
        self.index.validate_order(cancel)
    }

    pub(crate) fn counts(
        &self,
        cancel: &dyn Cancellation,
    ) -> Result<BTreeMap<Ref, u64>, Error> {
        let mut counts: BTreeMap<_, _> = self
            .snapshot
            .selectors()
            .iter()
            .cloned()
            .map(|s| (s, 0))
            .collect();
        for row in self.snapshot.records() {
            check(cancel)?;
            for selector in self.index.matching(row) {
                adjust(&mut counts, selector, 0, 1)?;
            }
        }
        Ok(counts)
    }

    pub(crate) fn transition(
        &self,
        next: &Self,
        changes: &ChangeBatch,
        counts: &mut BTreeMap<Ref, u64>,
        cancel: &dyn Cancellation,
    ) -> Result<Plan, Error> {
        let mut seeds = BTreeSet::new();
        for change in changes.changes() {
            check(cancel)?;
            if let Some(row) = &change.before {
                self.update(row, &mut seeds, counts, 1, 0)?;
            }
        }
        self.replace_reads(next, &mut seeds, counts, cancel)?;
        for change in changes.changes() {
            check(cancel)?;
            if let Some(row) = &change.after {
                next.update(row, &mut seeds, counts, 0, 1)?;
            }
        }
        let old = &self.index.incoming;
        let new = &next.index.incoming;
        for consumer in old.keys().chain(new.keys()) {
            if old.get(consumer) != new.get(consumer) {
                seeds.insert(consumer.clone());
            }
        }
        let dirty = self.index.closure(&next.index, seeds, cancel)?;
        let mut operations = self.index.operations(&dirty);
        operations.extend(next.index.operations(&dirty));
        if operations.contains(&InfluenceKind::Probabilistic)
            || operations.contains(&InfluenceKind::Causal)
        {
            return Ok(Plan::rebuild(Some(self), next));
        }
        Ok(Plan {
            dirty,
            operations,
            rebuild: false,
        })
    }

    fn update(
        &self,
        row: &Record,
        seeds: &mut BTreeSet<Ref>,
        counts: &mut BTreeMap<Ref, u64>,
        removed: u64,
        added: u64,
    ) -> Result<(), Error> {
        seeds.insert(row.reference.clone());
        for selector in self.index.matching(row) {
            seeds.insert(selector.clone());
            adjust(counts, selector, removed, added)?;
        }
        Ok(())
    }

    fn replace_reads(
        &self,
        next: &Self,
        seeds: &mut BTreeSet<Ref>,
        counts: &mut BTreeMap<Ref, u64>,
        cancel: &dyn Cancellation,
    ) -> Result<(), Error> {
        let old = &self.index.subscriptions.reads;
        let new = &next.index.subscriptions.reads;
        for key in old.keys().filter(|key| !new.contains_key(*key)) {
            seeds.insert(key.clone());
            counts.remove(key);
        }
        for (key, read) in new {
            check(cancel)?;
            if let Some(prior) = old.get(key) {
                if read != prior {
                    return Err(Error::Conflict);
                }
                continue;
            }
            seeds.insert(key.clone());
            // Only exact surviving heads remain between the negative and positive phases.
            let mut retained = 0;
            for row in self.snapshot.records() {
                if read.matches(row)
                    && next.snapshot.records().binary_search(row).is_ok()
                {
                    retained =
                        consolidate(retained, 0, 1).ok_or(Error::Budget)?;
                }
            }
            counts.insert(key.clone(), retained);
        }
        Ok(())
    }
}

fn adjust(
    counts: &mut BTreeMap<Ref, u64>,
    key: &Ref,
    removed: u64,
    added: u64,
) -> Result<(), Error> {
    let value = counts.get_mut(key).ok_or(Error::Unavailable)?;
    *value = consolidate(*value, removed, added).ok_or(Error::Conflict)?;
    Ok(())
}

/// Private invalidation summary. A rebuild requires a cold run of the projection.
#[derive(Debug, Eq, PartialEq)]
pub struct Plan {
    dirty: BTreeSet<Ref>,
    operations: BTreeSet<InfluenceKind>,
    rebuild: bool,
}

impl Plan {
    /// All affected keys, including withdrawals.
    pub fn dirty(&self) -> &BTreeSet<Ref> {
        &self.dirty
    }

    /// Owners whose dependencies were reached. This is never an effect request.
    pub fn operations(&self) -> &BTreeSet<InfluenceKind> {
        &self.operations
    }

    /// Whether a local solve would rely on unverified decomposition.
    pub fn rebuild_required(&self) -> bool {
        self.rebuild
    }

    pub(crate) fn rebuild(old: Option<&Cut>, next: &Cut) -> Self {
        let dirty = old
            .into_iter()
            .flat_map(Cut::keys)
            .chain(next.keys())
            .cloned()
            .collect();
        let mut operations = next.index.operations(&dirty);
        if let Some(cut) = old {
            operations.extend(cut.index.operations(&dirty));
        }
        Self {
            dirty,
            operations,
            rebuild: true,
        }
    }
}
