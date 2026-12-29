//! An immutable, single-request fixture. Historical custody is local and
//! all sources start permitted. Only the current policy can withdraw one.
//! Nothing here authenticates outside data or provides a distributed fence.

use std::cell::OnceCell;

use eskg_core::{
    Cancellation, Error, HistoryAuthority, HistoryContext, HistoryFence,
    HistoryObligation, HistoryOutput, HistoryRead, Key, Kind, Ref, RightsAt,
    TimeFilter, release_history,
};

use super::archive::Archive;
use super::wire::Batch;
use super::{DOMAIN, TENANT, pin};

struct Guard<'a> {
    archive: &'a Archive<'a>,
    request: HistoryRead,
    denied: Option<&'a str>,
    result: OnceCell<Option<Ref>>,
}

pub(super) fn read(
    archive: &Archive<'_>,
    batch: &Batch<'_>,
    key: &str,
) -> Result<Option<Ref>, Error> {
    let request = HistoryRead {
        scope: Key::new("fixture")?,
        domain: Key::new(DOMAIN)?,
        manifest: pin(Kind::Evidence, "batch:fixture", batch.cut)?,
        selector: pin(Kind::Selector, key, batch.cut)?,
        line: pin(Kind::Assertion, key, 1)?.stable().clone(),
        filter: TimeFilter::At(batch.valid),
        cut: batch.cut,
        budget: 2048,
    };
    let guard = Guard {
        archive,
        request,
        denied: batch.denied,
        result: OnceCell::new(),
    };
    release_history(
        &guard.request,
        &archive.journal,
        &archive.graph,
        &guard,
        &guard,
    )?;
    guard.result.into_inner().ok_or(Error::Unavailable)
}

impl Cancellation for Guard<'_> {
    fn cancelled(&self) -> bool {
        false
    }
}

impl HistoryAuthority for Guard<'_> {
    type Fence<'a>
        = &'a Self
    where
        Self: 'a;

    fn admit(&self, context: HistoryContext<'_>) -> Result<(), Error> {
        if !std::ptr::eq(context.journal, &raw const self.archive.journal) ||
            !std::ptr::eq(context.provenance, &raw const self.archive.graph) ||
            !std::ptr::eq(context.request, &raw const self.request) ||
            context.journal.scope() != (TENANT, DOMAIN)
        {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn fence<'a>(
        &'a self,
        context: HistoryContext<'a>,
    ) -> Result<Self::Fence<'a>, Error> {
        self.admit(context)?;
        Ok(self)
    }
}

impl HistoryFence for &Guard<'_> {
    fn check(
        &self,
        at: RightsAt,
        obligation: HistoryObligation<'_>,
    ) -> Result<(), Error> {
        let target = match obligation {
            HistoryObligation::Pin(reference) => reference,
            HistoryObligation::External { pin, consumer } => {
                if !self.archive.custody.contains(&(
                    consumer.edit().reference().clone(),
                    pin.clone(),
                )) {
                    return Err(Error::Denied);
                }
                pin
            },
            HistoryObligation::Transition(head) => {
                let reference = head.edit().reference();
                // A tombstone has no positive proof. Its own withdrawal
                // source remains mandatory alongside all predecessor proofs.
                if head.edit().extent().is_none() {
                    let drop = self
                        .archive
                        .rows
                        .get(reference)
                        .ok_or(Error::Unavailable)?;
                    if !drop.retired ||
                        (at == RightsAt::Current &&
                            self.denied == Some(drop.source))
                    {
                        return Err(Error::Denied);
                    }
                }
                reference
            },
            HistoryObligation::Selection { head, matched } => {
                let selected = head.ok_or(Error::Unavailable)?.edit();
                let active = selected
                    .extent()
                    .is_some_and(|extent| self.request.filter.matches(extent));
                if selected.reference().stable() != &self.request.line ||
                    active != matched
                {
                    return Err(Error::Denied);
                }
                selected.reference()
            },
        };
        if target.tenant() != TENANT ||
            target.issuer() != DOMAIN ||
            (at == RightsAt::Current &&
                target.kind() == Kind::Source &&
                self.denied == Some(target.key()))
        {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn emit(self, output: HistoryOutput<'_>) -> Result<(), Error> {
        let selected = output.record()?.map(|record| record.reference.clone());
        self.result.set(selected).map_err(|_| Error::Conflict)
    }
}
