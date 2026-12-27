//! A deterministic single-threaded host with explicit current denials.

use std::cell::Cell;
use std::collections::BTreeSet;

use eskg_core::{
    Cancellation, Error, HistoryAuthority, HistoryContext, HistoryFence,
    HistoryObligation, HistoryOutput, HistoryRead, Journal, Key, Kind,
    Provenance, Ref, RightsAt, TimeFilter, release_history,
};

use crate::{Change, Result, Shape, item};

struct Recipient<'a> {
    denied: Option<Ref>,
    causes: &'a BTreeSet<Ref>,
    expected: Option<Ref>,
    delivered: Cell<bool>,
}

impl Cancellation for Recipient<'_> {
    fn cancelled(&self) -> bool {
        false
    }
}

impl HistoryAuthority for Recipient<'_> {
    type Fence<'a>
        = &'a Self
    where
        Self: 'a;

    fn admit(&self, context: HistoryContext<'_>) -> Result<()> {
        if context.journal.scope() != ("tenant", "study") ||
            context.request.scope.as_str() != "private" ||
            context.request.manifest !=
                item(Kind::Evidence, 90, context.request.cut)?
        {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn fence<'a>(
        &'a self,
        context: HistoryContext<'a>,
    ) -> Result<Self::Fence<'a>> {
        self.admit(context)?;
        Ok(self)
    }
}

impl HistoryFence for &Recipient<'_> {
    fn check(
        &self,
        at: RightsAt,
        obligation: HistoryObligation<'_>,
    ) -> Result<()> {
        if let HistoryObligation::Transition(head) = obligation &&
            head.commit() == 2
        {
            // The fixture binds the decision to the entire correction
            // batch. A tombstone is subject to the same checks as a proof.
            if !self.causes.contains(head.edit().reference()) ||
                !self.causes.contains(&item(Kind::Source, 1, 2)?)
            {
                return Err(Error::Denied);
            }
            for pin in self.causes {
                self.check(at, HistoryObligation::Pin(pin))?;
            }
        }
        if let HistoryObligation::Pin(pin) |
        HistoryObligation::External { pin, .. } = obligation &&
            at == RightsAt::Current &&
            self.denied.as_ref() == Some(pin)
        {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn emit(self, output: HistoryOutput<'_>) -> Result<()> {
        let record = output.record()?;
        assert_eq!(record.map(|row| &row.reference), self.expected.as_ref());
        assert!(!self.delivered.replace(true));
        Ok(())
    }
}

/// A negative decision has no new fact witness. Keep the full set of inputs
/// consumed by its producer, including activity and evidence outside the
/// journal, on the immutable change decision itself.
fn decision_inputs(
    journal: &Journal,
    index: &Provenance,
    change: Change,
    batch: &[Ref],
) -> Result<BTreeSet<Ref>> {
    let mut inputs = BTreeSet::new();
    for cause in batch {
        let issued = journal.issuance(cause)?;
        assert_eq!(issued, 2);
        inputs.insert(cause.clone());
        let row = journal
            .audit(cause.stable(), issued)?
            .ok_or(Error::Unavailable)?;
        if row.head().edit().extent().is_some() &&
            matches!(
                cause.kind(),
                Kind::Observation |
                    Kind::Hypothesis |
                    Kind::Assertion |
                    Kind::DerivedKnowledge
            )
        {
            inputs.extend(
                index
                    .witness(cause, 512)?
                    .references()
                    .iter()
                    .copied()
                    .cloned(),
            );
        }
    }
    let contrary_version =
        if matches!(change, Change::Model | Change::Ontology) {
            2
        } else {
            1
        };
    let contrary = item(Kind::Assertion, 4, contrary_version)?;
    inputs.extend(
        index
            .witness(&contrary, 512)?
            .references()
            .iter()
            .copied()
            .cloned(),
    );
    inputs.insert(item(Kind::Activity, 18, 2)?);
    inputs.insert(item(
        Kind::Definition,
        20,
        if change == Change::Rule { 2 } else { 1 },
    )?);
    Ok(inputs)
}

/// Check the release of both the old and the new decision. Denying a pin
/// from the original generation must also block a superseding decision.
pub(super) fn verify(
    journal: &Journal,
    index: &Provenance,
    shape: Shape,
    change: Change,
    conflict: bool,
    causes: &[Ref],
) -> Result<()> {
    let dependencies = decision_inputs(journal, index, change, causes)?;
    for cut in [1, 2] {
        let result = item(Kind::DerivedKnowledge, 9, cut)?;
        let request = HistoryRead {
            scope: Key::new("private")?,
            domain: Key::new("study")?,
            manifest: item(Kind::Evidence, 90, cut)?,
            selector: item(Kind::Selector, 91, cut)?,
            line: result.stable().clone(),
            filter: TimeFilter::At(7),
            cut,
            budget: 8192,
        };
        for (blocked, denied) in [
            (None, false),
            (Some(item(Kind::Source, 1, 1)?), true),
            (Some(item(Kind::Source, 25, 1)?), shape == Shape::Hidden),
            (Some(item(Kind::Source, 1, 2)?), cut == 2),
            (Some(item(Kind::Observation, 2, 2)?), cut == 2),
            (
                Some(item(Kind::Activity, 15, 2)?),
                cut == 2 && change != Change::Withdraw,
            ),
            (Some(item(Kind::Activity, 18, 2)?), cut == 2),
            (
                Some(item(Kind::Evidence, 32, 2)?),
                cut == 2 && change != Change::Withdraw,
            ),
            (
                Some(item(Kind::Activity, 22, 2)?),
                cut == 2 && change != Change::Withdraw,
            ),
            (
                Some(item(Kind::Evidence, 33, 2)?),
                cut == 2 && matches!(change, Change::Model | Change::Ontology),
            ),
        ] {
            let recipient = Recipient {
                causes: &dependencies,
                expected: (cut == 1 || conflict).then_some(result.clone()),
                denied: blocked,
                delivered: Cell::new(false),
            };
            let released = release_history(
                &request, journal, index, &recipient, &recipient,
            );
            assert_eq!(
                released,
                if denied { Err(Error::Denied) } else { Ok(()) }
            );
            assert_eq!(recipient.delivered.get(), !denied);
        }
    }
    Ok(())
}
