//! Fenced release of published history from an authenticated visibility
//! domain.

mod lineage;
mod port;
#[cfg(test)]
mod tests;

pub use port::*;

use crate::{Cancellation, Error, Journal, Kind, Provenance, Record};

/// Require complete authorization through the host's serialized handoff.
/// No private cut, denial reason, unmatched head or proof leaves this API.
/// Host-side isolation of timing, resource consumption and diagnostics is
/// still required. This operation is limited to proof-backed history lines.
///
/// # Errors
/// Returns the same denial for all failures, including incomplete provenance,
/// cancellation, unpublished cuts, exhausted budgets and delivery failures.
pub fn release_history(
    request: &HistoryRead,
    journal: &Journal,
    provenance: &Provenance,
    authority: &impl HistoryAuthority,
    cancel: &impl Cancellation,
) -> Result<(), Error> {
    let context = HistoryContext {
        request,
        journal,
        provenance,
    };
    deliver(context, authority, cancel).map_err(|_| Error::Denied)
}

fn deliver(
    context: HistoryContext<'_>,
    authority: &impl HistoryAuthority,
    cancel: &impl Cancellation,
) -> Result<(), Error> {
    let HistoryContext {
        request,
        journal,
        provenance,
    } = context;
    let tenant = request.line.tenant();
    let mut work = Work {
        budget: request.budget,
        cancel,
    };
    work.take(1)?;
    authority.admit(context)?;
    if journal.scope() != (tenant, request.domain.as_str()) ||
        provenance.tenant() != tenant ||
        request.manifest.tenant() != tenant ||
        request.manifest.kind() != Kind::Evidence ||
        request.selector.tenant() != tenant ||
        request.selector.kind() != Kind::Selector ||
        request.cut > journal.known_by(i64::MAX)
    {
        return Err(Error::Denied);
    }
    work.take(1)?;
    let guard = authority.fence(context)?;
    work.authorize(&guard, HistoryObligation::Pin(&request.manifest))?;
    work.authorize(&guard, HistoryObligation::Pin(&request.selector))?;

    let row = journal.audit(&request.line, request.cut)?;
    let head = row.as_ref().map(crate::AuditRow::head);
    let extent = head
        .and_then(|h| h.edit().extent())
        .filter(|extent| request.filter.matches(*extent));
    work.authorize(
        &guard,
        HistoryObligation::Selection {
            head,
            matched: extent.is_some(),
        },
    )?;
    if let Some(selected) = head {
        lineage::check(context, &mut work, &guard, selected)?;
    }
    work.take(1)?;
    let record = head.zip(extent).map(|(h, extent)| Record {
        reference: h.edit().reference().clone(),
        extent,
    });
    guard.emit(HistoryOutput { record, cancel })
}

struct Work<'a> {
    budget: usize,
    cancel: &'a dyn Cancellation,
}

impl Work<'_> {
    fn take(&mut self, units: usize) -> Result<(), Error> {
        if self.cancel.cancelled() {
            return Err(Error::Cancelled);
        }
        self.budget = self.budget.checked_sub(units).ok_or(Error::Budget)?;
        Ok(())
    }

    fn authorize(
        &mut self,
        guard: &impl HistoryFence,
        obligation: HistoryObligation<'_>,
    ) -> Result<(), Error> {
        for at in [RightsAt::Historical, RightsAt::Current] {
            self.take(1)?;
            guard.check(at, obligation)?;
        }
        Ok(())
    }
}
