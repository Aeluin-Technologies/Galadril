//! Structural cycle check over the supplied finite witness only.

use std::collections::{BTreeMap, BTreeSet};

use super::dependency::needs_proof;
use super::{Dependency, Justification};
use crate::{Error, Kind, Ref};

/// A local proof ID is a citation, never an opaque leaf. Require its output
/// as an explicit influence so both forward and reverse walks include it.
fn check_evidence(
    groups: &BTreeMap<Ref, Vec<Justification>>,
) -> Result<(), Error> {
    let mut ids = BTreeMap::new();
    for proof in groups.values().flatten() {
        if ids.insert(proof.id(), proof.output()).is_some() {
            return Err(Error::Conflict);
        }
    }
    for proof in groups.values().flatten() {
        let pins = || proof.inputs().iter().map(Dependency::reference);
        if !pins().any(|r| r.kind() == Kind::Evidence) {
            continue;
        }
        let cited = pins().collect::<BTreeSet<_>>();
        if pins()
            .filter_map(|pin| ids.get(pin))
            .any(|output| !cited.contains(*output))
        {
            return Err(Error::Unavailable);
        }
    }
    Ok(())
}

/// Eliminate an occurrence when every premise is already grounded. Its
/// output can discharge pending occurrences once, even when other alternatives
/// exist. Only source-backed observations can start this elimination.
/// No predicates, substitutions, policy, negation or inference run here.
pub(super) fn check(
    groups: &BTreeMap<Ref, Vec<Justification>>,
) -> Result<(), Error> {
    check_evidence(groups)?;
    let mut remaining = BTreeMap::new();
    let mut waiting: BTreeMap<&Ref, Vec<(&Ref, &Ref)>> = BTreeMap::new();
    let mut pending = Vec::new();
    for proof in groups.values().flatten() {
        let mut count = 0_usize;
        for input in proof.inputs() {
            let pin = input.reference();
            if needs_proof(pin.kind()) && !groups.contains_key(pin) {
                return Err(Error::Unavailable);
            }
            if input.role().requires_support() {
                waiting
                    .entry(pin)
                    .or_default()
                    .push((proof.id(), proof.output()));
                count += 1;
            }
        }
        remaining.insert(proof.id(), count);
        if count == 0 {
            pending.push(proof.output());
        }
    }

    let mut grounded = BTreeSet::new();
    while let Some(pin) = pending.pop() {
        if !grounded.insert(pin) {
            continue;
        }
        for (proof, output) in waiting.remove(pin).into_iter().flatten() {
            let count =
                remaining.get_mut(proof).ok_or(Error::InvalidLineage)?;
            *count = count.checked_sub(1).ok_or(Error::InvalidLineage)?;
            if *count == 0 {
                pending.push(output);
            }
        }
    }
    if grounded.len() != groups.len() {
        return Err(Error::InvalidLineage);
    }
    Ok(())
}
