//! Immutable synthetic history. Equal clocks never span distinct batches.

use std::collections::BTreeMap;

use eskg_core::{
    Dependency, DependencyRole, Edit, Entry, Error, Extent, Journal,
    Justification, Kind, Provenance, Ref, RightsAt,
};

use super::authority::Recipient;
use super::{Counts, Errors, Receipt};

pub(super) const TENANT: &str = "synthetic";
pub(super) const DOMAIN: &str = "audit";

pub(super) fn pin(kind: Kind, side: &str, cut: u64) -> Result<Ref, Error> {
    Ref::new(TENANT, DOMAIN, kind, side, &cut.to_string())
}

pub(super) struct Archive {
    journal: Journal,
    graph: Provenance,
    values: BTreeMap<Ref, Errors>,
}

impl Archive {
    pub(super) fn new(
        original: Counts,
        corrected: Counts,
    ) -> Result<Self, Error> {
        let mut journal = Journal::new(TENANT, DOMAIN)?;
        let mut values = BTreeMap::new();
        let mut proofs = Vec::new();
        for (cut, at, counts) in [(1, 2, original), (2, 4, corrected)] {
            let mut entries = Vec::new();
            for (side, count) in
                [("left", counts.left), ("right", counts.right)]
            {
                let current = pin(Kind::Observation, side, cut)?;
                let prior = if cut == 1 {
                    None
                } else {
                    Some(pin(Kind::Observation, side, 1)?)
                };
                entries.push(Entry::observed(
                    Edit::write(prior, current.clone(), Extent::Point(1)),
                    1,
                )?);
                proofs.push(Justification::new(
                    pin(Kind::Evidence, side, cut)?,
                    current.clone(),
                    pin(Kind::Activity, side, cut)?,
                    vec![Dependency::new(
                        DependencyRole::Source,
                        pin(Kind::Source, side, cut)?,
                    )?],
                )?);
                if values.insert(current, count).is_some() {
                    return Err(Error::Conflict);
                }
            }
            if journal.record(at, entries)? != cut {
                return Err(Error::Conflict);
            }
            journal.publish(cut, at + 1)?;
        }
        let retire = |side| {
            Entry::plain(Edit::retire(
                pin(Kind::Observation, side, 2)?,
                pin(Kind::Observation, side, 3)?,
            ))
        };
        let last =
            journal.record(6, vec![retire("left")?, retire("right")?])?;
        journal.publish(last, 7)?;
        Ok(Self {
            journal,
            graph: Provenance::new(TENANT, proofs, 32)?,
            values,
        })
    }

    pub(super) fn read(
        &self,
        origin: i64,
        valid_at: i64,
        denied: Option<(RightsAt, &Ref)>,
    ) -> Result<Receipt, Error> {
        let cut = self.journal.known_by(origin);
        if cut == 0 || cut != self.journal.recorded_by(origin) {
            return Err(Error::Unavailable);
        }
        let read = |side| {
            let recipient = Recipient::new(side, cut, valid_at, denied)?;
            let selected = recipient.release(&self.journal, &self.graph)?;
            self.values
                .get(&selected)
                .copied()
                .ok_or(Error::Unavailable)
        };
        let counts = Counts {
            left: read("left")?,
            right: read("right")?,
        };
        Ok(Receipt { cut, counts })
    }
}
