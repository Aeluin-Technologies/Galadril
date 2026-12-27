use std::collections::{BTreeMap, BTreeSet};

use crate::{Error, Extent, Key, Ref, Stable, TimeFilter};

mod checkpoint;

/// Whole replacement or tombstone. Payload, provenance and security
/// obligations are bound immutably by the owner to the new reference.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Edit {
    expected: Option<Ref>,
    reference: Ref,
    pub(super) extent: Option<Extent>,
    pub(super) available: Option<i64>,
    pub(super) parents: Vec<Ref>,
    pub(super) gap: Option<crate::Period>,
}

impl Edit {
    /// Stage a creation or complete replacement.
    pub fn write(
        expected: Option<Ref>,
        reference: Ref,
        extent: Extent,
    ) -> Self {
        Self {
            expected,
            reference,
            extent: Some(extent),
            available: None,
            parents: vec![],
            gap: None,
        }
    }

    /// Stage permanent retirement of an existing line.
    pub fn retire(expected: Ref, reference: Ref) -> Self {
        Self {
            expected: Some(expected),
            reference,
            extent: None,
            available: None,
            parents: vec![],
            gap: None,
        }
    }

    /// Record a known availability instant on the aligned clock.
    #[must_use]
    pub fn available_at(mut self, instant: i64) -> Self {
        self.available = Some(instant);
        self
    }

    /// Proposed immutable reference.
    pub fn reference(&self) -> &Ref {
        &self.reference
    }

    /// Expected predecessor on the same line.
    pub fn expected(&self) -> Option<&Ref> {
        self.expected.as_ref()
    }

    /// Live interval, absent for tombstones.
    pub fn extent(&self) -> Option<Extent> {
        self.extent
    }

    /// Cross-line ancestry of a fresh split or merge.
    pub fn parents(&self) -> &[Ref] {
        &self.parents
    }
}

/// One immutable recording point. The next commit on this line closes its
/// record interval.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct RevisionHead {
    commit: u64,
    edit: Edit,
}
impl RevisionHead {
    /// Owner-private recording position.
    pub fn commit(&self) -> u64 {
        self.commit
    }

    /// Complete immutable edit.
    pub fn edit(&self) -> &Edit {
        &self.edit
    }

    /// Require both an authenticated recording timestamp and known
    /// availability no later than the forecast origin. The caller also
    /// pins the cut at origin. Only applies to embedded availability.
    /// For journal publications use
    /// [`crate::PublishedRow::forecast_eligible`].
    pub fn forecast_eligible(&self, recorded: i64, origin: i64) -> bool {
        self.edit.extent.is_some() &&
            recorded <= origin &&
            self.edit.available.is_some_and(|t| t <= origin)
    }
}

/// Validated proposal, never a commit permit.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct EditBatch {
    commit: u64,
    edits: Vec<Edit>,
}
impl EditBatch {
    /// Proposed next private recording position.
    pub fn commit(&self) -> u64 {
        self.commit
    }

    /// Complete changes in line order.
    pub fn edits(&self) -> &[Edit] {
        &self.edits
    }
}

/// Reference history from genesis for one tenant. The host bounds storage and
/// authenticates external manifests before insertion. No compaction or
/// recovery.
#[derive(Debug)]
pub struct History {
    tenant: Key,
    cut: u64,
    lines: BTreeMap<Stable, Vec<RevisionHead>>,
    issued: BTreeSet<Ref>,
    anchors: BTreeMap<Stable, checkpoint::Anchor>,
}
impl History {
    /// Create a complete empty history at position zero.
    ///
    /// # Errors
    /// Rejects a malformed tenant.
    pub fn new(tenant: &str) -> Result<Self, Error> {
        Ok(Self {
            tenant: Key::new(tenant)?,
            cut: 0,
            lines: BTreeMap::new(),
            issued: BTreeSet::new(),
            anchors: BTreeMap::new(),
        })
    }

    /// Owning tenant.
    pub fn tenant(&self) -> &str {
        self.tenant.as_str()
    }

    /// Latest private recording position.
    pub fn cut(&self) -> u64 {
        self.cut
    }

    /// Private lines, for the trusted admission boundary only.
    pub(crate) fn lines(&self) -> impl Iterator<Item = &Stable> {
        self.lines.keys()
    }

    /// Validate all preconditions against one immutable cut. The reference
    /// profile bounds one edit to 4096 lines, independently of storage size.
    ///
    /// # Errors
    /// Rejects duplicate or retired lines, stale predecessors, invalid
    /// ancestry, revision reuse, foreign tenants, empty batches and
    /// exhausted limits.
    pub fn plan_edit(&self, mut edits: Vec<Edit>) -> Result<EditBatch, Error> {
        if edits.is_empty() || edits.len() > 4096 {
            return Err(Error::Budget);
        }
        let commit = self.cut.checked_add(1).ok_or(Error::Budget)?;
        edits.sort_unstable_by(|a, b| {
            a.reference.stable().cmp(b.reference.stable())
        });
        let mut previous = None;
        for edit in &edits {
            let line = edit.reference.stable();
            if line.tenant() != self.tenant() {
                return Err(Error::Scope);
            }
            if previous == Some(line) {
                return Err(Error::Conflict);
            }
            previous = Some(line);
            let prior = self.lines.get(line).and_then(|rows| rows.last());
            if !super::invariants::accepts(
                prior.map(|p| p.edit.reference()) == edit.expected(),
                prior.is_some_and(|p| p.edit.extent.is_none()),
                self.issued.contains(edit.reference()),
            ) {
                return Err(Error::Conflict);
            }
        }
        self.validate_lineage(&edits)?;
        Ok(EditBatch { commit, edits })
    }

    /// Recheck and append in one exclusive operation. A persistent host must
    /// serialize validation with commit, custody, idempotency and outbox
    /// writes.
    ///
    /// # Errors
    /// Propagates validation failures before modifying any line.
    pub fn apply(&mut self, edits: Vec<Edit>) -> Result<u64, Error> {
        let EditBatch { commit, edits } = self.plan_edit(edits)?;
        for edit in edits {
            self.issued.insert(edit.reference.clone());
            self.lines
                .entry(edit.reference.stable().clone())
                .or_default()
                .push(RevisionHead { commit, edit });
        }
        self.cut = commit;
        Ok(commit)
    }

    /// Resolve the head including tombstones, without searching by valid time.
    ///
    /// # Errors
    /// Rejects foreign lines and cuts beyond the complete history.
    pub fn head(
        &self,
        line: &Stable,
        cut: u64,
    ) -> Result<Option<&RevisionHead>, Error> {
        Ok(self.prefix(line, cut)?.last())
    }

    fn prefix(
        &self,
        line: &Stable,
        cut: u64,
    ) -> Result<&[RevisionHead], Error> {
        if line.tenant() != self.tenant() {
            return Err(Error::Scope);
        }
        if cut > self.cut {
            return Err(Error::Unavailable);
        }
        let Some(rows) = self.lines.get(line) else {
            return Ok(&[]);
        };
        let end = rows.partition_point(|r| {
            super::invariants::recorded_by(r.commit, cut)
        });
        rows.get(..end).ok_or(Error::Unavailable)
    }

    /// Resolve one head first, then drop tombstones and apply phenomenon time.
    ///
    /// # Errors
    /// Refuses foreign lines and incomplete cuts.
    pub fn select_at(
        &self,
        line: &Stable,
        cut: u64,
        filter: TimeFilter,
    ) -> Result<Option<&RevisionHead>, Error> {
        Ok(self
            .head(line, cut)?
            .filter(|r| r.edit.extent.is_some_and(|e| filter.matches(e))))
    }
}
