//! A deterministic single-threaded host with explicit current denials.

use std::cell::Cell;

use eskg_core::{
    Cancellation, Error, HistoryAuthority, HistoryContext, HistoryFence,
    HistoryObligation, HistoryOutput, HistoryRead, Journal, Key, Kind,
    Provenance, Ref, RightsAt, TimeFilter, release_history,
};

use crate::{Result, Shape, item};

struct Recipient<'a> {
    denied: Option<Ref>,
    causes: &'a [Ref],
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
        if let HistoryObligation::Pin(pin) = obligation &&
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

/// Check the release of both the old and the new decision. Denying a pin
/// from the original generation must also block a superseding decision.
pub(super) fn verify(
    journal: &Journal,
    index: &Provenance,
    shape: Shape,
    conflict: bool,
    causes: &[Ref],
) -> Result<()> {
    for cause in causes {
        assert_eq!(journal.issuance(cause)?, 2);
    }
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
        ] {
            let recipient = Recipient {
                causes,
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
