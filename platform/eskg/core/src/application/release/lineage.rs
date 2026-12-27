//! Indexed checks over the selected head and all of its consumed history.

use std::collections::BTreeSet;

use super::{HistoryContext, HistoryFence, HistoryObligation, Work};
use crate::{Dependency, Error, Journal, Ref, RevisionHead, Witness};

/// Require one exact published transition, never a current-head substitution.
fn exact<'a>(
    journal: &'a Journal,
    pin: &Ref,
    cut: u64,
) -> Result<&'a RevisionHead, Error> {
    let position = journal.issuance(pin)?;
    if position > cut {
        return Err(Error::Unavailable);
    }
    let row = journal
        .audit(pin.stable(), position)?
        .ok_or(Error::Unavailable)?;
    if row.known_at().is_none() ||
        row.head().commit() != position ||
        row.head().edit().reference() != pin
    {
        return Err(Error::Unavailable);
    }
    Ok(row.head())
}

/// Follow both whole-line replacements and cross-line split/merge transitions.
/// Explicit gaps refer to a retired parent in the very same commit.
fn predecessors<'a>(
    journal: &'a Journal,
    head: &RevisionHead,
    pending: &mut Vec<&'a RevisionHead>,
    work: &mut Work<'_>,
) -> Result<(), Error> {
    if let Some(previous) = head.edit().expected() {
        work.take(1)?;
        let before = head.commit().checked_sub(1).ok_or(Error::Unavailable)?;
        pending.push(exact(journal, previous, before)?);
    }
    for parent in head.edit().parents() {
        work.take(1)?;
        let retirement = journal
            .audit(parent.stable(), head.commit())?
            .ok_or(Error::Unavailable)?;
        let retired = retirement.head();
        if retired.commit() != head.commit() ||
            retired.edit().extent().is_some() ||
            retired.edit().expected() != Some(parent)
        {
            return Err(Error::InvalidLineage);
        }
        pending.push(retired);
    }
    Ok(())
}

/// Check chronology at every direct use. Looking only at the requested cut
/// would permit an older intermediate result to depend on a future revision.
fn check_inputs(
    slice: &Witness<'_>,
    witnessed: &BTreeSet<&Ref>,
    journal: &Journal,
    work: &mut Work<'_>,
    guard: &impl HistoryFence,
) -> Result<(), Error> {
    for proof in slice.proofs() {
        let issued = journal.issuance(proof.output())?;
        let consumer = exact(journal, proof.output(), issued)?;
        let pins = [proof.id(), proof.activity()]
            .into_iter()
            .chain(proof.inputs().iter().map(Dependency::reference));
        for pin in pins {
            work.take(1)?;
            if witnessed.contains(pin) {
                if journal.issuance(pin)? > issued {
                    return Err(Error::InvalidLineage);
                }
            } else {
                work.authorize(
                    guard,
                    HistoryObligation::External { pin, consumer },
                )?;
            }
        }
    }
    Ok(())
}

pub(super) fn check<'a>(
    context: HistoryContext<'a>,
    work: &mut Work<'_>,
    guard: &impl HistoryFence,
    root: &'a RevisionHead,
) -> Result<(), Error> {
    let mut pending = vec![root];
    let mut visited = BTreeSet::new();
    let mut witnessed = BTreeSet::new();
    while let Some(head) = pending.pop() {
        work.take(1)?;
        let pin = head.edit().reference();
        if !visited.insert(pin) {
            continue;
        }
        work.authorize(guard, HistoryObligation::Transition(head))?;
        work.authorize(guard, HistoryObligation::Pin(pin))?;
        predecessors(context.journal, head, &mut pending, work)?;
        if head.edit().extent().is_none() || witnessed.contains(pin) {
            continue;
        }

        let slice = context.provenance.visit_witness(pin, || work.take(1))?;
        for occurrence in slice.proofs() {
            work.take(1)?;
            let output = occurrence.output();
            if witnessed.insert(output) {
                let dependency =
                    exact(context.journal, output, head.commit())?;
                if dependency.edit().extent().is_none() {
                    return Err(Error::InvalidLineage);
                }
                pending.push(dependency);
            }
        }
        check_inputs(&slice, &witnessed, context.journal, work, guard)?;
        for reference in slice.references() {
            work.authorize(guard, HistoryObligation::Pin(reference))?;
        }
    }
    Ok(())
}
