//! Backward traversal of all enabled GOL groundings and issued occurrences.
use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{Error, Ref, Witness};
use galadril_ontology::deduction::{Atom, RuleId};

use super::{Cut, State};

/// Private explanation in the exact dictionary and publication of its owner.
/// Rule bodies retain their original order in the verified model. Policy
/// checks must also cover the complete input commitment, including controls
/// that do not occur in a positive derivation.
pub struct Explanation<'a> {
    occurrences: BTreeMap<Atom, &'a [Ref]>,
    atoms: BTreeSet<Atom>,
    rules: BTreeSet<RuleId>,
    evidence: Witness<'a>,
}

impl Explanation<'_> {
    /// Ordered assertion or relation occurrences issuing this precise atom.
    /// Resolve their proof outputs in [Self::evidence]. Derived atoms may
    /// have no direct issuers even when supported by multiple groundings.
    pub fn occurrences(&self, atom: Atom) -> &[Ref] {
        self.occurrences.get(&atom).copied().unwrap_or_default()
    }

    /// Signed premises and conclusions including the queried atom.
    pub fn atoms(&self) -> &BTreeSet<Atom> {
        &self.atoms
    }

    /// Every enabled ground rule contributing to the result, including cycles.
    pub fn rules(&self) -> &BTreeSet<RuleId> {
        &self.rules
    }

    /// Complete structural proofs for the contributing issued facts.
    pub fn evidence(&self) -> &Witness<'_> {
        &self.evidence
    }
}

#[derive(Default)]
pub(super) struct Index {
    occurrences: BTreeMap<Atom, Vec<Ref>>,
    rules: BTreeMap<Atom, Vec<RuleId>>,
}

impl Index {
    pub(super) fn claims(cut: &Cut) -> Self {
        let mut index = Self::default();
        for (reference, &atom) in &cut.claims {
            index
                .occurrences
                .entry(atom)
                .or_default()
                .push(reference.clone());
        }
        index
    }

    pub(super) fn attach(&mut self, head: Atom, id: RuleId) {
        self.rules.entry(head).or_default().push(id);
    }
}

impl State {
    /// Explain a signed atom from this exact GOL dictionary in a private cut.
    /// The caller authenticates the dictionary and publication before lookup.
    /// Charge the initial goal, each rule and premise, and the union of
    /// evidence roots and proof occurrences. This is never a release permit.
    ///
    /// # Errors
    /// Rejects stale commitments, absent atoms, incomplete proofs and
    /// exhausted budgets.
    pub fn explain(
        &self,
        expected: &[u8; 32],
        goal: Atom,
        mut budget: usize,
    ) -> Result<Explanation<'_>, Error> {
        if expected != &self.commitment() {
            return Err(Error::Scope);
        }
        if !self.model.atoms().contains(&goal) {
            return Err(Error::Unavailable);
        }
        budget = budget.checked_sub(1).ok_or(Error::Budget)?;
        let mut atoms = BTreeSet::from([goal]);
        let mut rules = BTreeSet::new();
        let mut pending = vec![goal];
        while let Some(atom) = pending.pop() {
            for id in self.index.rules.get(&atom).into_iter().flatten() {
                let rule = self
                    .model
                    .snapshot()
                    .rules()
                    .get(id)
                    .ok_or(Error::InvalidLineage)?;
                budget = budget
                    .checked_sub(1 + rule.body().len())
                    .ok_or(Error::Budget)?;
                rules.insert(*id);
                for &premise in rule.body() {
                    if atoms.insert(premise) {
                        pending.push(premise);
                    }
                }
            }
        }
        let occurrences: BTreeMap<_, _> = atoms
            .iter()
            .filter_map(|atom| {
                self.index
                    .occurrences
                    .get(atom)
                    .map(|refs| (*atom, refs.as_slice()))
            })
            .collect();
        let roots = occurrences.values().copied().flatten();
        let evidence = self.provenance.witnesses(roots, budget)?;
        Ok(Explanation {
            occurrences,
            atoms,
            rules,
            evidence,
        })
    }
}
