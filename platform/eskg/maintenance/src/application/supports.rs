//! Incremental logical manifests. Only the solver may authorize a proof.
use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;

use eskg_core::{Cancellation, Error, Influence, InfluenceKind, Ref};

use super::maintain::Work;
use crate::domain::influence::check;

type Members = BTreeSet<(u32, u32, Influence)>;
type Groups = BTreeMap<u32, Arc<Members>>;

/// Private grouping of admitted logical edges. Other computational controls
/// stay mandatory in the full dependency index. Every modified justification
/// needs fresh solver verification, even if some of its members survive.
#[derive(Debug, Default, Eq, PartialEq)]
pub struct SupportGroups {
    by_consumer: BTreeMap<Ref, Groups>,
}

impl SupportGroups {
    /// Consumers with at least one current logical input.
    pub fn consumers(&self) -> impl Iterator<Item = &Ref> {
        self.by_consumer.keys()
    }

    /// Nonempty alternatives in group order, each ordered by site,
    /// occurrence and input revision.
    pub fn groups(
        &self,
        consumer: &Ref,
    ) -> impl Iterator<Item = (u32, impl Iterator<Item = &Influence>)> {
        self.by_consumer.get(consumer).into_iter().flatten().map(
            |(group, members)| {
                (*group, members.iter().map(|(_, _, edge)| edge))
            },
        )
    }

    fn stage(&self, cancel: &dyn Cancellation) -> Result<Self, Error> {
        let mut staged = Self::default();
        for (consumer, groups) in &self.by_consumer {
            let mut retained = Groups::new();
            for (id, members) in groups {
                check(cancel)?;
                retained.insert(*id, Arc::clone(members));
            }
            staged.by_consumer.insert(consumer.clone(), retained);
        }
        Ok(staged)
    }

    fn withdraw(&mut self, edge: &Influence) -> Result<(), Error> {
        let groups = self
            .by_consumer
            .get_mut(&edge.consumer)
            .ok_or(Error::Conflict)?;
        let members = groups.get_mut(&edge.group).ok_or(Error::Conflict)?;
        if !Arc::make_mut(members).remove(&(
            edge.site,
            edge.occurrence,
            edge.clone(),
        )) {
            return Err(Error::Conflict);
        }
        if members.is_empty() {
            groups.remove(&edge.group);
        }
        if groups.is_empty() {
            self.by_consumer.remove(&edge.consumer);
        }
        Ok(())
    }

    fn add(&mut self, edge: &Influence) -> Result<(), Error> {
        let groups =
            self.by_consumer.entry(edge.consumer.clone()).or_default();
        let members = groups.entry(edge.group).or_default();
        if !Arc::make_mut(members).insert((
            edge.site,
            edge.occurrence,
            edge.clone(),
        )) {
            return Err(Error::Conflict);
        }
        Ok(())
    }
}

impl Work<'_, SupportGroups> {
    /// Update the admitted logical roster before independent verification.
    /// The trusted owner must pass the original work item unchanged.
    /// Visit each dirty consumer once and poll cancellation even across
    /// unchanged prefixes. The two complete manifests bound all edge scans.
    ///
    /// # Errors
    /// Refuses cancellation and inconsistent additions or withdrawals.
    pub fn repair_groups(
        &self,
        cancel: &dyn Cancellation,
    ) -> Result<SupportGroups, Error> {
        check(cancel)?;
        let mut result = match self.previous {
            Some(previous) => previous.stage(cancel)?,
            None => SupportGroups::default(),
        };
        for consumer in self.dirty {
            check(cancel)?;
            let (previous, current) = self.input_sets(consumer);
            for edge in previous {
                check(cancel)?;
                if edge.kind == InfluenceKind::Logical &&
                    !current.contains(edge)
                {
                    result.withdraw(edge)?;
                }
            }
            for edge in current {
                check(cancel)?;
                if edge.kind == InfluenceKind::Logical &&
                    !previous.contains(edge)
                {
                    result.add(edge)?;
                }
            }
        }
        check(cancel)?;
        Ok(result)
    }
}
