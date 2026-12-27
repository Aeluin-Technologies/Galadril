//! Private per-domain recording and availability indexes over immutable
//! history.

use std::collections::BTreeMap;

use crate::{
    Edit, Error, History, Key, Kind, Ref, RevisionHead, Stable, TimeFilter,
};

/// Clock supplied by a source, distinct from both server clocks.
#[derive(Clone, Debug, Eq, PartialEq)]
pub enum ObservationTime {
    /// Aligned UTC microseconds. Delays and clock skew remain observable.
    At(i64),
    /// The original clock is absent or unusable for the stated reason.
    Unavailable(Key),
    /// The edit does not describe an observation.
    NotApplicable,
}

/// One edit with the evidence needed to interpret its observation time.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct Entry {
    edit: Edit,
    observed: ObservationTime,
}

impl Entry {
    /// Exact address committed by this action, including a tombstone.
    pub fn reference(&self) -> &Ref {
        self.edit.reference()
    }

    fn new(edit: Edit, observed: ObservationTime) -> Result<Self, Error> {
        let reading = edit.extent().is_some() &&
            edit.reference().kind() == Kind::Observation;
        if reading == matches!(observed, ObservationTime::NotApplicable) {
            return Err(Error::InvalidTime);
        }
        Ok(Self { edit, observed })
    }

    /// Attribute an aligned instant without deriving it from the valid extent.
    ///
    /// # Errors
    /// Requires a live observation.
    pub fn observed(edit: Edit, at: i64) -> Result<Self, Error> {
        Self::new(edit, ObservationTime::At(at))
    }

    /// Keep a live observation whose clock cannot be aligned.
    ///
    /// # Errors
    /// Requires a live observation and a canonical reason code.
    pub fn undated(edit: Edit, reason: &str) -> Result<Self, Error> {
        Self::new(edit, ObservationTime::Unavailable(Key::new(reason)?))
    }

    /// Record a non-observation or a retirement.
    ///
    /// # Errors
    /// A live observation needs an instant or an explicit absence reason.
    pub fn plain(edit: Edit) -> Result<Self, Error> {
        Self::new(edit, ObservationTime::NotApplicable)
    }
}

/// Private recording audit including pending revisions and tombstones.
#[derive(Debug)]
pub struct AuditRow<'a> {
    head: &'a RevisionHead,
    observed: &'a ObservationTime,
    recorded: i64,
    known: Option<i64>,
}

impl<'a> AuditRow<'a> {
    /// Latest whole revision at the recording prefix, including retirements.
    pub fn head(&self) -> &'a RevisionHead {
        self.head
    }

    /// Source clock and reason for any missing reading.
    pub fn observed_at(&self) -> ObservationTime {
        self.observed.clone()
    }

    /// Durable service recording time.
    pub fn recorded_at(&self) -> i64 {
        self.recorded
    }

    /// First joint activation time, absent while waiting for publication.
    pub fn known_at(&self) -> Option<i64> {
        self.known
    }
}

/// Private live head at a published prefix. No authority travels with the row.
#[derive(Debug)]
pub struct PublishedRow<'a> {
    row: AuditRow<'a>,
    at: i64,
}

impl<'a> PublishedRow<'a> {
    /// Immutable revision retaining its original valid extent and ancestry.
    pub fn head(&self) -> &'a RevisionHead {
        self.row.head
    }

    /// Source instant or reason for absence.
    pub fn observed_at(&self) -> ObservationTime {
        self.row.observed_at()
    }

    /// Original durable recording time.
    pub fn recorded_at(&self) -> i64 {
        self.row.recorded
    }

    /// Service publication time of this revision, never the query time.
    pub fn known_at(&self) -> i64 {
        self.at
    }

    /// Require both service clocks at or before the forecast origin.
    /// Select at the origin's pinned publication cut before checking this
    /// condition. This check alone does not establish that the row was head.
    pub fn forecast_eligible(&self, origin: i64) -> bool {
        self.recorded_at() <= origin && self.known_at() <= origin
    }
}

#[derive(Default, Debug)]
struct Frontier(Vec<(i64, u64)>);

impl Frontier {
    fn cut(&self) -> u64 {
        self.0.last().map_or(0, |&(_, position)| position)
    }

    fn through(&self, at: i64) -> u64 {
        let end = self.0.partition_point(|&(time, _)| time <= at);
        self.0
            .get(..end)
            .and_then(|rows| rows.last())
            .map_or(0, |&(_, cut)| cut)
    }

    fn instant(&self, cut: u64) -> Option<i64> {
        let index = usize::try_from(cut.checked_sub(1)?).ok()?;
        self.0.get(index).map(|&(at, _)| at)
    }

    fn check(&self, at: i64) -> Result<(), Error> {
        if self.0.last().is_some_and(|&(previous, _)| at < previous) {
            return Err(Error::InvalidTime);
        }
        Ok(())
    }
}

/// Two contiguous prefixes for one visibility-compatible publication domain.
/// The trusted host supplies serialized clock readings, verified complete
/// batches and the external approval to publish. This private structural
/// index never issues an authorization, a durable acknowledgment or a cursor.
#[derive(Debug)]
pub struct Journal {
    history: History,
    domain: Key,
    recorded: Frontier,
    known: Frontier,
    observations: BTreeMap<Ref, (u64, ObservationTime)>,
}

impl Journal {
    /// Start a complete history at genesis.
    ///
    /// # Errors
    /// Rejects malformed tenant or domain identifiers.
    pub fn new(tenant: &str, domain: &str) -> Result<Self, Error> {
        Ok(Self {
            history: History::new(tenant)?,
            domain: Key::new(domain)?,
            recorded: Frontier::default(),
            known: Frontier::default(),
            observations: BTreeMap::new(),
        })
    }

    /// Tenant and private publication domain to bind to every saved cut.
    pub fn scope(&self) -> (&str, &str) {
        (self.history.tenant(), self.domain.as_str())
    }

    /// Last recorded position, including unpublished batches.
    pub fn recorded_by(&self, time: i64) -> u64 {
        self.recorded.through(time)
    }

    /// Last published position at or before this instant. Pin the returned
    /// position for repeatable reads while new batches can still tie the
    /// clock.
    pub fn known_by(&self, time: i64) -> u64 {
        self.known.through(time)
    }

    /// Atomically append a whole batch. No edit may assign its own release.
    ///
    /// # Errors
    /// Refuses a regressing clock, embedded availability, a stale head,
    /// invalid lineage or a batch outside the structural budget.
    pub fn record(
        &mut self,
        at: i64,
        entries: Vec<Entry>,
    ) -> Result<u64, Error> {
        self.recorded.check(at)?;
        if entries.is_empty() || entries.len() > 4096 {
            return Err(Error::Budget);
        }
        let mut edits = Vec::with_capacity(entries.len());
        let mut clocks = Vec::with_capacity(entries.len());
        for Entry { edit, observed } in entries {
            if edit.available.is_some() {
                return Err(Error::InvalidTime);
            }
            clocks.push((edit.reference().clone(), observed));
            edits.push(edit);
        }
        let cut = self.history.apply(edits)?;
        self.observations.extend(
            clocks.into_iter().map(|(pin, clock)| (pin, (cut, clock))),
        );
        self.recorded.0.push((at, cut));
        Ok(cut)
    }

    /// Mark the next complete result visible after the host has checked
    /// all dependencies and approved the release. Exact retries are safe.
    ///
    /// # Errors
    /// Refuses gaps, conflicting retries, missing recordings, clock regression
    /// and publication before durable recording.
    pub fn publish(&mut self, cut: u64, at: i64) -> Result<(), Error> {
        if self.known.instant(cut) == Some(at) {
            return Ok(());
        }
        if self.known.cut().checked_add(1) != Some(cut) {
            return Err(Error::Conflict);
        }
        self.known.check(at)?;
        if self.recorded.instant(cut).ok_or(Error::Unavailable)? > at {
            return Err(Error::InvalidTime);
        }
        self.known.0.push((at, cut));
        Ok(())
    }

    /// Resolve an exact private address to its original recording position.
    /// Includes pending revisions. Check the admitted cut before use.
    ///
    /// # Errors
    /// Refuses foreign tenants or revisions missing from this journal.
    pub fn issuance(&self, reference: &Ref) -> Result<u64, Error> {
        if reference.tenant() != self.history.tenant() {
            return Err(Error::Scope);
        }
        self.observations
            .get(reference)
            .map(|(cut, _)| *cut)
            .ok_or(Error::Unavailable)
    }

    /// Read private head metadata for a separately admitted audit.
    ///
    /// # Errors
    /// Rejects foreign tenants, incomplete cuts and missing clock evidence.
    pub fn audit(
        &self,
        line: &Stable,
        cut: u64,
    ) -> Result<Option<AuditRow<'_>>, Error> {
        let Some(head) = self.history.head(line, cut)? else {
            return Ok(None);
        };
        let (_, observed) = self
            .observations
            .get(head.edit().reference())
            .ok_or(Error::Unavailable)?;
        Ok(Some(AuditRow {
            head,
            observed,
            recorded: self
                .recorded
                .instant(head.commit())
                .ok_or(Error::Unavailable)?,
            known: self.known.instant(head.commit()),
        }))
    }

    /// Resolve the published head before checking validity. Never fall back
    /// to a superseded row. The host must authorize the entire selection.
    ///
    /// # Errors
    /// Rejects unpublished positions, foreign tenants and missing metadata.
    pub fn select(
        &self,
        line: &Stable,
        cut: u64,
        filter: TimeFilter,
    ) -> Result<Option<PublishedRow<'_>>, Error> {
        if cut > self.known.cut() {
            return Err(Error::Unavailable);
        }
        let Some(row) = self.audit(line, cut)? else {
            return Ok(None);
        };
        if !row
            .head
            .edit()
            .extent()
            .is_some_and(|extent| filter.matches(extent))
        {
            return Ok(None);
        }
        let at = row.known.ok_or(Error::Unavailable)?;
        Ok(Some(PublishedRow { row, at }))
    }
}
