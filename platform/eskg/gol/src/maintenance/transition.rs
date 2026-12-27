use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{Error, Ref, Stable};
use galadril_ontology::deduction::Atom;
use galadril_ontology::rules::Program;

use super::state::{LIMIT, Mode};
use super::{Calibration, Cut, State};

/// Actual computation performed within one already isolated component.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Strategy {
    /// GOL's checked revision of an adjacent program snapshot.
    Revise,
    /// Full evaluation in the same dictionary after paired calibration.
    MeasuredRebuild,
    /// Full certification of this component following a definition change.
    Rebind,
}

/// An unpublished transition. A changed dictionary retires every old key
/// before introducing the new namespace. Never compare across namespaces.
pub struct Delta {
    /// Certified component at the succeeding cut.
    pub next: State,
    /// Path actually evaluated.
    pub strategy: Strategy,
    /// Full component obligations changed, including the empty result.
    /// Independently authorize every transition even when this flag is false.
    pub obligations_changed: bool,
    /// Newly present signed atoms in the new dictionary.
    pub inserted: BTreeSet<Atom>,
    /// Retired signed atoms in the old dictionary.
    pub removed: BTreeSet<Atom>,
    /// Old witnesses requiring invalidation even if membership survives.
    pub invalidated: BTreeSet<Atom>,
    /// New witness slices to refresh, including newly enabled alternatives.
    pub refreshed: BTreeSet<Atom>,
}

impl State {
    fn expand(&self, seeds: impl IntoIterator<Item = Atom>) -> BTreeSet<Atom> {
        let mut pending: Vec<_> = seeds.into_iter().collect();
        let mut result = BTreeSet::new();
        while let Some(atom) = pending.pop() {
            if result.insert(atom) &&
                let Some(heads) = self.reverse.get(&atom)
            {
                pending.extend(heads.iter().copied());
            }
        }
        result
    }

    /// Find live consequences of changing one exact citation, including
    /// activity and control uses. This never establishes absence in a new cut.
    ///
    /// # Errors
    /// Refuses a foreign reference or an exhausted posting budget.
    pub fn affected(&self, pin: &Ref) -> Result<BTreeSet<Atom>, Error> {
        let affected = self.provenance.affected(pin, LIMIT * 2)?;
        Ok(self.expand(
            affected
                .into_iter()
                .chain([pin])
                .filter_map(|r| self.cut.claims.get(r).copied()),
        ))
    }

    /// Expand every revision of a source through live evidence and rules.
    ///
    /// # Errors
    /// Refuses a foreign or non-source line or an exhausted budget.
    pub fn sourced(&self, source: &Stable) -> Result<BTreeSet<Atom>, Error> {
        if source.kind() != eskg_core::Kind::Source {
            return Err(Error::InvalidTuple);
        }
        let affected = self.provenance.affected_line(source, LIMIT * 2)?;
        Ok(self.expand(
            affected
                .into_iter()
                .filter_map(|r| self.cut.claims.get(r).copied()),
        ))
    }

    pub(super) fn validate_successor(&self, new: &Cut) -> Result<(), Error> {
        let old = &self.cut;
        if old.tenant != new.tenant ||
            old.domain != new.domain ||
            old.tenant_pin != new.tenant_pin ||
            old.pin.collection() != new.pin.collection()
        {
            return Err(Error::Scope);
        }
        if old.revision.checked_add(1) != Some(new.revision) {
            return Err(Error::Conflict);
        }
        if new.claims.len() > 4096 || new.proofs.len() > LIMIT {
            return Err(Error::Budget);
        }
        let proofs: BTreeMap<_, _> =
            old.proofs.iter().map(|p| (p.id(), p)).collect();
        for proof in &new.proofs {
            if let Some(prior) = proofs.get(proof.id()) &&
                *prior != proof
            {
                return Err(Error::Conflict);
            }
        }
        Ok(())
    }

    fn changed(&self, other: &Self) -> Result<BTreeSet<Atom>, Error> {
        let mut seeds = BTreeSet::new();
        for (reference, &atom) in &self.cut.claims {
            match other.cut.claims.get(reference) {
                Some(&same) if same != atom => return Err(Error::Conflict),
                Some(_) => (),
                None => {
                    seeds.insert(atom);
                },
            }
        }
        let known = other
            .cut
            .proofs
            .iter()
            .map(|p| p.id())
            .collect::<BTreeSet<_>>();
        let mut pending: Vec<_> = self
            .cut
            .proofs
            .iter()
            .filter(|p| !known.contains(p.id()))
            .map(|p| p.output())
            .collect();
        let mut users: BTreeMap<&Ref, Vec<&Ref>> = BTreeMap::new();
        for proof in &self.cut.proofs {
            for input in proof.inputs() {
                users
                    .entry(input.reference())
                    .or_default()
                    .push(proof.output());
            }
        }
        let mut seen = BTreeSet::new();
        while let Some(pin) = pending.pop() {
            if !seen.insert(pin) {
                continue;
            }
            if let Some(&atom) = self.cut.claims.get(pin) {
                seeds.insert(atom);
            }
            if let Some(next) = users.get(pin) {
                pending.extend(next.iter().copied());
            }
        }
        Ok(self.expand(seeds))
    }

    /// Check a complete adjacent cut. A dictionary or archive change
    /// invalidates the entire local namespace. Policy failure must never
    /// trigger a fallback. The host checks both cuts and the whole transition
    /// again at activation, including when the computed delta is empty.
    ///
    /// # Errors
    /// Rejects inconsistent bindings, duplicate identities, gaps, ungrounded
    /// evidence or any GOL refusal without mutating the old state.
    pub fn advance(
        &self,
        program: &Program,
        cut: Cut,
    ) -> Result<Delta, Error> {
        self.transition(program, cut, false)
    }

    /// Apply a private calibration from this isolated workload. A profile
    /// mismatch selects ordinary revision. A definition change always
    /// rebuilds the namespace. Never retry a rejected operation on another
    /// path.
    ///
    /// # Errors
    /// Refuses the same invalid updates as [Self::advance].
    pub fn adapt(
        &self,
        program: &Program,
        cut: Cut,
        costs: &Calibration,
    ) -> Result<Delta, Error> {
        let rebuild = costs.prefers_rebuild(self, &cut);
        self.transition(program, cut, rebuild)
    }

    pub(super) fn transition(
        &self,
        program: &Program,
        cut: Cut,
        rebuild: bool,
    ) -> Result<Delta, Error> {
        self.validate_successor(&cut)?;
        let same = program.digest().map_err(|_| Error::Scope)? ==
            *self.model.scope().program();
        let old = self.model.atoms();
        if same &&
            self.cut.claims.iter().any(|(id, atom)| {
                cut.claims.get(id).is_some_and(|other| other != atom)
            })
        {
            return Err(Error::Conflict);
        }
        if !same || self.cut.pin.archive() != cut.pin.archive() {
            let next = Self::rebuild(program, cut)?;
            let inserted = next.model.atoms().clone();
            return Ok(Delta {
                strategy: Strategy::Rebind,
                obligations_changed: true,
                next,
                refreshed: inserted.clone(),
                inserted,
                invalidated: old.clone(),
                removed: old.clone(),
            });
        }
        let (mode, strategy) = if rebuild {
            (Mode::Rebuild, Strategy::MeasuredRebuild)
        } else {
            (Mode::Revise(&self.model), Strategy::Revise)
        };
        let next = Self::evaluate(program, cut, mode)?;
        let new = next.model.atoms();
        let obligations_changed =
            self.cut.pin.inputs() != next.cut.pin.inputs();
        let (invalidated, refreshed) = if obligations_changed {
            (old.clone(), new.clone())
        } else {
            let mut seeds = self.changed(&next)?;
            seeds.extend(next.changed(self)?);
            (
                self.expand(seeds.intersection(old).copied()),
                next.expand(seeds.intersection(new).copied()),
            )
        };
        Ok(Delta {
            strategy,
            obligations_changed,
            inserted: new.difference(old).copied().collect(),
            removed: old.difference(new).copied().collect(),
            invalidated,
            refreshed,
            next,
        })
    }
}
