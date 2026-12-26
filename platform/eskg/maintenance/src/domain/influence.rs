use std::collections::{BTreeMap, BTreeSet, VecDeque};

use eskg_core::{Cancellation, Error, Influence, InfluenceKind, Record, Ref};

use super::subscriptions::{Scan, Subscription, Subscriptions};

/// Complete, private dependencies of one admitted cut. Incoming edges
/// retain exact groups and ordinals. Reverse traversal visits each key once.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Dependencies {
    pub(crate) incoming: BTreeMap<Ref, BTreeSet<Influence>>,
    reverse: BTreeMap<Ref, BTreeSet<Ref>>,
    derived_members: BTreeMap<Ref, BTreeSet<Ref>>,
    pub(crate) subscriptions: Subscriptions,
}

/// Upper bound on entries in one in-memory dependency manifest.
pub const INDEX_LIMIT: usize = 65_536;

impl Dependencies {
    /// Index all contributors, including competitors and negative reads.
    ///
    /// # Errors
    /// Rejects cross-tenant edges, duplicate entries and excessive fan-out.
    pub fn new(
        edges: impl IntoIterator<Item = Influence>,
        reads: impl IntoIterator<Item = Subscription>,
    ) -> Result<Self, Error> {
        let mut index = Self::default();
        let mut remaining = INDEX_LIMIT;
        for edge in edges {
            remaining = remaining.checked_sub(1).ok_or(Error::Budget)?;
            if edge.input.tenant() != edge.consumer.tenant() {
                return Err(Error::Scope);
            }
            index
                .reverse
                .entry(edge.input.clone())
                .or_default()
                .insert(edge.consumer.clone());
            if !index
                .incoming
                .entry(edge.consumer.clone())
                .or_default()
                .insert(edge)
            {
                return Err(Error::Conflict);
            }
        }
        for read in reads {
            remaining = remaining.checked_sub(1).ok_or(Error::Budget)?;
            index.subscriptions.insert(read)?;
        }
        Ok(index)
    }

    /// Ordered subscription declarations, including currently empty reads.
    pub fn subscriptions(&self) -> impl Iterator<Item = &Subscription> {
        self.subscriptions.reads.values()
    }

    /// All influences with group and occurrence multiplicity preserved.
    pub fn inputs(&self, consumer: &Ref) -> impl Iterator<Item = &Influence> {
        self.incoming.get(consumer).into_iter().flatten()
    }

    pub(crate) fn closure(
        &self,
        next: &Self,
        mut reached: BTreeSet<Ref>,
        cancel: &dyn Cancellation,
    ) -> Result<BTreeSet<Ref>, Error> {
        let mut pending: VecDeque<_> = reached.iter().cloned().collect();
        while let Some(input) = pending.pop_front() {
            check(cancel)?;
            for index in [self, next] {
                for consumer in index.reverse.get(&input).into_iter().flatten()
                {
                    if reached.insert(consumer.clone()) {
                        pending.push_back(consumer.clone());
                    }
                }
            }
        }
        Ok(reached)
    }

    pub(crate) fn operations(
        &self,
        dirty: &BTreeSet<Ref>,
    ) -> BTreeSet<InfluenceKind> {
        dirty
            .iter()
            .flat_map(|key| self.inputs(key))
            .map(|edge| edge.kind)
            .collect()
    }
}

pub(crate) fn check(cancel: &dyn Cancellation) -> Result<(), Error> {
    if cancel.cancelled() {
        Err(Error::Cancelled)
    } else {
        Ok(())
    }
}

impl Dependencies {
    /// An execution or ancestry edge cannot lie on a return path, including
    /// return paths that use scientific edges. Condense with two iterative
    /// depth-first passes so long dependency chains never consume call stack.
    pub(crate) fn validate_order(
        &self,
        cancel: &dyn Cancellation,
    ) -> Result<(), Error> {
        if self.incoming.values().flatten().all(|edge| !strict(edge)) {
            return Ok(());
        }
        let mut visited = BTreeSet::new();
        let mut order = Vec::new();
        for root in self.reverse.keys() {
            let mut stack = vec![(root, false)];
            while let Some((node, exit)) = stack.pop() {
                check(cancel)?;
                if exit {
                    order.push(node);
                } else if visited.insert(node) {
                    stack.push((node, true));
                    stack.extend(
                        self.reverse
                            .get(node)
                            .into_iter()
                            .flatten()
                            .map(|child| (child, false)),
                    );
                }
            }
        }
        let mut labels = BTreeMap::new();
        for root in order.into_iter().rev() {
            let mut pending = vec![root];
            while let Some(node) = pending.pop() {
                check(cancel)?;
                if let std::collections::btree_map::Entry::Vacant(slot) =
                    labels.entry(node)
                {
                    slot.insert(root);
                    pending.extend(self.inputs(node).map(|edge| &edge.input));
                    pending.extend(
                        self.derived_members.get(node).into_iter().flatten(),
                    );
                }
            }
        }
        if self.incoming.values().flatten().any(|e| {
            strict(e) && labels.get(&e.input) == labels.get(&e.consumer)
        }) {
            return Err(Error::InvalidLineage);
        }
        Ok(())
    }
}

fn strict(edge: &Influence) -> bool {
    matches!(
        edge.kind,
        InfluenceKind::Execution | InfluenceKind::Provenance
    )
}

impl Dependencies {
    /// Only derived records can emit a change without appearing in the base
    /// edit. Make their membership edges explicit for closure and cycle
    /// checks.
    pub(crate) fn link_producers(
        &mut self,
        records: &[Record],
        scan: &mut Scan<'_>,
    ) -> Result<(), Error> {
        let mut capacity = INDEX_LIMIT;
        for row in records {
            check(scan.cancel)?;
            if self.incoming.contains_key(&row.reference) {
                for candidate in self.subscriptions.candidates(row) {
                    if !scan.matches(candidate, row)? {
                        continue;
                    }
                    let read = &candidate.selector;
                    capacity = capacity.checked_sub(1).ok_or(Error::Budget)?;
                    self.derived_members
                        .entry(read.clone())
                        .or_default()
                        .insert(row.reference.clone());
                    self.reverse
                        .entry(row.reference.clone())
                        .or_default()
                        .insert(read.clone());
                }
            }
        }
        Ok(())
    }
}
