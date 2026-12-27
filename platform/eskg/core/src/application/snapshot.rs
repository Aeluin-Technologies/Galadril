use std::cmp::Ordering;

use crate::{Error, Extent, Key, Kind, Ref};

/// Live projection metadata without private commit counters or payloads.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Record {
    /// Immutable head.
    pub reference: Ref,
    /// Aligned phenomenon time.
    pub extent: Extent,
}

/// Internal projection supplied by a trusted admission port. Never a release
/// permit.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Snapshot {
    tenant: Key,
    /// Private host binding to verified tenant, actor, purpose, partitions
    /// and obligations.
    scope: Key,
    /// Approved operation profile.
    profile: Key,
    /// Private recording cut.
    cut: u64,
    /// Projection-local frontier.
    frontier: u64,
    /// Authorized rows in line order.
    records: Vec<Record>,
    /// Exact membership pins, including empty selections.
    selectors: Vec<Ref>,
}

/// Visible before and after images. Absence indicates insertion or withdrawal.
#[derive(Clone, Debug, Eq, PartialEq, Hash, Ord, PartialOrd)]
pub struct Change {
    /// Prior admitted image.
    pub before: Option<Record>,
    /// Successor admitted image.
    pub after: Option<Record>,
}

/// Private replay identity. Never include the counters in diagnostics.
#[derive(Clone, Eq, PartialEq)]
struct RecordingCuts {
    before: u64,
    after: u64,
}

impl std::fmt::Debug for RecordingCuts {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("RecordingCuts(<private>)")
    }
}

/// Complete projection-local delta with private retry identity.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct ChangeBatch {
    cuts: RecordingCuts,
    tenant: Key,
    profile: Key,
    before_selectors: Vec<Ref>,
    after_selectors: Vec<Ref>,
    /// Opaque admitted scope.
    scope: Key,
    /// Prior frontier.
    expected: u64,
    /// Next frontier.
    successor: u64,
    /// Scoped idempotency key.
    key: Key,
    /// Atomic changes ordered by line.
    changes: Vec<Change>,
}

impl Snapshot {
    /// Assemble complete host-admitted inputs. The host must authenticate
    /// scope, validate transitive rights and bound allocation before
    /// supplying the arrays.
    ///
    /// # Errors
    /// Rejects foreign or duplicate lines and non-selector membership pins.
    pub fn new(
        tenant: &str,
        scope: Key,
        profile: Key,
        cut: u64,
        frontier: u64,
        mut records: Vec<Record>,
        mut selectors: Vec<Ref>,
    ) -> Result<Self, Error> {
        let tenant = Key::new(tenant)?;
        if records.iter().any(|r| {
            r.reference.tenant() != tenant.as_str() ||
                r.reference.kind() == Kind::Selector
        }) || selectors.iter().any(|r| {
            r.tenant() != tenant.as_str() || r.kind() != Kind::Selector
        }) {
            return Err(Error::Scope);
        }
        records.sort_unstable();
        selectors.sort_unstable();
        let repeated_heads = records.windows(2).any(|pair| {
            matches!(pair, [a, b] if a.reference.stable() == b.reference.stable())
        });
        let repeated_pins = selectors
            .windows(2)
            .any(|pair| matches!(pair, [a, b] if a.stable() == b.stable()));
        if repeated_heads || repeated_pins {
            return Err(Error::Conflict);
        }
        Ok(Self {
            tenant,
            scope,
            profile,
            cut,
            frontier,
            records,
            selectors,
        })
    }

    /// Verified tenant namespace.
    pub fn tenant(&self) -> &str {
        self.tenant.as_str()
    }

    /// Private host scope.
    pub fn scope(&self) -> &Key {
        &self.scope
    }

    /// Pinned projection profile.
    pub fn profile(&self) -> &Key {
        &self.profile
    }

    /// Private recording cut.
    pub fn cut(&self) -> u64 {
        self.cut
    }

    /// Projection-local frontier.
    pub fn frontier(&self) -> u64 {
        self.frontier
    }

    /// Unique admitted heads in stable order.
    pub fn records(&self) -> &[Record] {
        &self.records
    }

    /// Exact membership pins, including empty selections.
    pub fn selectors(&self) -> &[Ref] {
        &self.selectors
    }

    /// Merge two ordered projections to derive every visible insertion,
    /// correction and removal.
    ///
    /// # Errors
    /// Rejects incompatible scopes, nonconsecutive frontiers and changed
    /// immutable content.
    pub fn changes_to(
        &self,
        next: &Snapshot,
        key: Key,
    ) -> Result<ChangeBatch, Error> {
        if self.scope != next.scope ||
            self.profile != next.profile ||
            self.tenant != next.tenant
        {
            return Err(Error::Scope);
        }
        if self.frontier.checked_add(1) != Some(next.frontier) ||
            self.cut >= next.cut
        {
            return Err(Error::Conflict);
        }
        let mut changes = Vec::new();
        let mut old = self.records.iter().peekable();
        let mut new = next.records.iter().peekable();
        while let (Some(a), Some(b)) = (old.peek(), new.peek()) {
            match a.reference.stable().cmp(b.reference.stable()) {
                Ordering::Less => changes.push(Change {
                    before: old.next().cloned(),
                    after: None,
                }),
                Ordering::Greater => changes.push(Change {
                    before: None,
                    after: new.next().cloned(),
                }),
                Ordering::Equal => {
                    if a.reference == b.reference && a.extent != b.extent {
                        return Err(Error::Conflict);
                    }
                    if a != b {
                        changes.push(Change {
                            before: old.next().cloned(),
                            after: new.next().cloned(),
                        });
                    } else {
                        old.next();
                        new.next();
                    }
                },
            }
        }
        changes.extend(old.map(|r| Change {
            before: Some(r.clone()),
            after: None,
        }));
        changes.extend(new.map(|r| Change {
            before: None,
            after: Some(r.clone()),
        }));
        Ok(ChangeBatch {
            cuts: RecordingCuts {
                before: self.cut,
                after: next.cut,
            },
            tenant: self.tenant.clone(),
            scope: self.scope.clone(),
            profile: self.profile.clone(),
            expected: self.frontier,
            successor: next.frontier,
            key,
            changes,
            before_selectors: self.selectors.clone(),
            after_selectors: next.selectors.clone(),
        })
    }
}
impl ChangeBatch {
    /// Verified tenant namespace.
    pub fn tenant(&self) -> &str {
        self.tenant.as_str()
    }

    /// Private host scope.
    pub fn scope(&self) -> &Key {
        &self.scope
    }

    /// Pinned projection profile.
    pub fn profile(&self) -> &Key {
        &self.profile
    }

    /// Scoped retry key.
    pub fn key(&self) -> &Key {
        &self.key
    }

    /// Expected prior frontier.
    pub fn expected(&self) -> u64 {
        self.expected
    }

    /// Next projection frontier.
    pub fn successor(&self) -> u64 {
        self.successor
    }

    /// Atomic ordered delta.
    pub fn changes(&self) -> &[Change] {
        &self.changes
    }

    /// Prior subscription pins.
    pub fn before_selectors(&self) -> &[Ref] {
        &self.before_selectors
    }

    /// New subscription pins.
    pub fn after_selectors(&self) -> &[Ref] {
        &self.after_selectors
    }
}
