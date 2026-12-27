use std::collections::{BTreeMap, BTreeSet};

use crate::{Edit, Error, Extent, History, Period, Ref};

impl Edit {
    /// Create a new residual or merged line. The same batch must retire all
    /// parents.
    ///
    /// # Errors
    /// Rejects empty or oversized ancestry.
    pub fn derive(
        reference: Ref,
        extent: Extent,
        mut parents: Vec<Ref>,
    ) -> Result<Self, Error> {
        if parents.is_empty() || parents.len() > 4096 {
            return Err(Error::InvalidLineage);
        }
        parents.sort_unstable();
        let mut child = Self::write(None, reference, extent);
        child.parents = parents;
        Ok(child)
    }

    /// Mark an intentionally uncovered portion of a split using a fresh
    /// permanently retired line, retaining both its boundaries and ancestry.
    pub fn gap(parent: Ref, reference: Ref, period: Period) -> Self {
        let mut edit = Self::write(None, reference, Extent::Period(period));
        edit.gap = Some(period);
        edit.parents.push(parent);
        edit.extent = None;
        edit
    }

    /// Declared hole, distinct from an ordinary retirement.
    pub fn gap_period(&self) -> Option<Period> {
        self.gap
    }
}

impl History {
    pub(super) fn validate_lineage(
        &self,
        edits: &[Edit],
    ) -> Result<(), Error> {
        let retired: BTreeSet<_> = edits
            .iter()
            .filter(|e| e.extent().is_none())
            .filter_map(Edit::expected)
            .collect();
        let mut splits: BTreeMap<&Ref, Vec<Period>> = BTreeMap::new();
        let mut merged = BTreeSet::new();
        let mut remaining = 4096_usize;
        for edit in edits {
            remaining = remaining
                .checked_sub(edit.parents().len())
                .ok_or(Error::Budget)?;
            for parent in edit.parents() {
                if !retired.contains(parent) ||
                    parent.kind() != edit.reference().kind()
                {
                    return Err(Error::InvalidLineage);
                }
            }
            match edit.parents() {
                [] => {},
                [parent] => {
                    let period = match (edit.extent(), edit.gap_period()) {
                        (Some(Extent::Period(p)), None) | (None, Some(p)) => p,
                        _ => return Err(Error::InvalidLineage),
                    };
                    splits.entry(parent).or_default().push(period);
                },
                parents => {
                    for parent in parents {
                        if !merged.insert(parent) {
                            return Err(Error::InvalidLineage);
                        }
                    }
                },
            }
        }
        for (parent, mut pieces) in splits {
            if merged.contains(parent) || pieces.len() < 2 {
                return Err(Error::InvalidLineage);
            }
            let Some(Extent::Period(original)) = self
                .head(parent.stable(), self.cut())?
                .and_then(|r| r.edit().extent())
            else {
                return Err(Error::InvalidLineage);
            };
            pieces.sort_unstable();
            let mut cursor = original.start();
            for piece in pieces {
                if !super::invariants::adjacent(
                    cursor,
                    piece.start(),
                    piece.end(),
                ) {
                    return Err(Error::InvalidLineage);
                }
                cursor = piece.end();
            }
            if cursor != original.end() {
                return Err(Error::InvalidLineage);
            }
        }
        Ok(())
    }
}
