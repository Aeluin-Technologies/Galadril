//! Single-threaded fixture. The guard owns one private handoff and an
//! immutable, synthetic access policy. It never authenticates real users.

use std::cell::Cell;

use eskg_core::{
    Cancellation, Error, HistoryAuthority, HistoryContext, HistoryFence,
    HistoryObligation, HistoryOutput, HistoryRead, Journal, Key, Kind,
    Provenance, Ref, RightsAt, TimeFilter, release_history,
};

use super::archive::{DOMAIN, TENANT, pin};

pub(super) struct Recipient<'a> {
    request: HistoryRead,
    expected: Ref,
    denied: Option<(RightsAt, &'a Ref)>,
    released: Cell<Option<Ref>>,
}

impl<'a> Recipient<'a> {
    pub(super) fn new(
        side: &str,
        cut: u64,
        valid_at: i64,
        denied: Option<(RightsAt, &'a Ref)>,
    ) -> Result<Self, Error> {
        let expected = pin(Kind::Observation, side, cut)?;
        let request = HistoryRead {
            scope: Key::new("reliability")?,
            domain: Key::new(DOMAIN)?,
            manifest: pin(Kind::Evidence, "batch", cut)?,
            selector: pin(Kind::Selector, side, cut)?,
            line: expected.stable().clone(),
            filter: TimeFilter::At(valid_at),
            cut,
            budget: 128,
        };
        Ok(Self {
            request,
            expected,
            denied,
            released: Cell::new(None),
        })
    }

    pub(super) fn release(
        self,
        journal: &Journal,
        graph: &Provenance,
    ) -> Result<Ref, Error> {
        release_history(&self.request, journal, graph, &self, &self)?;
        self.released.into_inner().ok_or(Error::Unavailable)
    }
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

    fn admit(&self, context: HistoryContext<'_>) -> Result<(), Error> {
        if context.journal.scope() != (TENANT, DOMAIN) ||
            !std::ptr::eq(context.request, &raw const self.request)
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

impl HistoryFence for &Recipient<'_> {
    fn check(
        &self,
        at: RightsAt,
        obligation: HistoryObligation<'_>,
    ) -> Result<(), Error> {
        let target = match obligation {
            HistoryObligation::Pin(reference) => reference,
            HistoryObligation::External { pin, consumer } => {
                let output = consumer.edit().reference();
                if pin.key() != output.key() ||
                    pin.revision() != output.revision()
                {
                    return Err(Error::Denied);
                }
                pin
            },
            HistoryObligation::Transition(head) => {
                if head.edit().reference().stable() != &self.request.line {
                    return Err(Error::Denied);
                }
                head.edit().reference()
            },
            HistoryObligation::Selection { head, matched } => {
                if !matched ||
                    head.map(|row| row.edit().reference()) !=
                        Some(&self.expected)
                {
                    return Err(Error::Denied);
                }
                &self.expected
            },
        };
        if target.tenant() != TENANT ||
            target.issuer() != DOMAIN ||
            self.denied == Some((at, target))
        {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn emit(self, output: HistoryOutput<'_>) -> Result<(), Error> {
        let row = output.record()?.ok_or(Error::Denied)?;
        if row.reference != self.expected {
            return Err(Error::Denied);
        }
        self.released.set(Some(row.reference.clone()));
        Ok(())
    }
}
