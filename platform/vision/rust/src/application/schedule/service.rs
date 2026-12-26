//! UTC scheduling of Gateway-authorized causal and discovery commands.

use std::collections::{HashMap, HashSet};
use std::time::Instant;

use chrono::{DateTime, SecondsFormat, TimeDelta, Utc};
use croner::Cron;
use croner::errors::CronError;
use croner::parser::CronParser;
use serde_json::{Map, Value, json};
use thiserror::Error;
use uuid::Uuid;

use crate::admission::{AdmissionError, CommandParts, PipelineCommand};
use crate::domain::command::evidence::LineageProof;
use crate::domain::schedule::{
    RawStorageUri, ScheduledInstant, StepId, TargetId,
};
use crate::execution_policy::ExecutionCommandId;
use crate::gol::{GolError, source_object_id};
use crate::publication::{
    Publication, PublicationCatalog, PublicationId, StepRoute,
};

mod dispatch;

pub use dispatch::{ScheduledAdmissionProvider, ScheduledDispatch};

mod worker_admission;

pub(crate) use worker_admission::verify_scheduled_command;

const INITIAL_RETRY_SECONDS: u32 = 2;
const MAX_RETRY_SECONDS: u32 = 30;

/// Errors reported without exposing authored targets or authorization proofs.
#[derive(Debug, Error)]
pub enum ScheduleError {
    /// A published schedule has an invalid cron, target, or retry
    /// window.
    #[error("invalid causal schedule")]
    InvalidSchedule,
    /// The authorized occurrence no longer matches an immutable publication.
    #[error("causal publication changed before dispatch")]
    InconsistentPublication,
    /// A configured admission provider could not obtain the requested
    /// permission.
    #[error("scheduled authorization unavailable")]
    AuthorizationUnavailable,
    /// The operator proof file violated its bounds or exact-scope contract.
    #[error("invalid scheduled proof file")]
    ProofFile,
    /// The scheduled proof or source URI violates the command contract.
    #[error("invalid scheduled authorization")]
    InvalidAuthorization,
    /// Gateway refused the proof or could not resolve the live scope.
    #[error(transparent)]
    Gateway(#[from] GolError),
    /// The resulting command violates the durable wire contract.
    #[error(transparent)]
    Command(#[from] AdmissionError),
    /// A protected broker effect or its completion was unconfirmed.
    #[error(transparent)]
    Publish(#[from] crate::gol::GolPublishError<crate::ports::BrokerFailure>),
}

/// Authorization previously issued by Gateway for one exact schedule
/// occurrence.
///
/// The scheduler has no authority to mint a proof or to use data from the
/// published schedule as an authorization handle. The proof is kept outside
/// diagnostics and must pass Gateway's live resume check before broker I/O.
#[derive(Clone)]
pub struct ScheduledAuthorization {
    storage_uri: RawStorageUri,
    lineage: LineageProof,
}

impl ScheduledAuthorization {
    /// Carries an opaque proof and the source URI supplied by its issuer.
    ///
    /// # Errors
    ///
    /// Rejects empty or oversized fields. Gateway later verifies the proof's
    /// signature and the full source, publication, block, and command binding.
    pub fn new(
        storage_uri: String,
        lineage: String,
    ) -> Result<Self, ScheduleError> {
        let storage_uri = RawStorageUri::parse(storage_uri)
            .map_err(|_| ScheduleError::InvalidAuthorization)?;
        let lineage = LineageProof::try_from(lineage)
            .map_err(|_| ScheduleError::InvalidAuthorization)?;
        Ok(Self {
            storage_uri,
            lineage,
        })
    }
}

/// One deterministic UTC occurrence for a target in a published timer step.
pub struct ScheduledOccurrence<'a> {
    identity: &'a PublicationId,
    step: &'a StepId,
    target: Option<&'a TargetId>,
    scheduled_for: ScheduledInstant,
    correlation_id: Uuid,
    event_id: ExecutionCommandId,
}

impl<'a> ScheduledOccurrence<'a> {
    #[cfg(test)]
    pub(crate) fn fixture(
        identity: &'a PublicationId,
        step: &'a StepId,
        target: Option<&'a TargetId>,
        scheduled_for: ScheduledInstant,
    ) -> Self {
        Self::from_coordinates(identity, step, target, scheduled_for)
    }

    fn from_coordinates(
        identity: &'a PublicationId,
        step: &'a StepId,
        target: Option<&'a TargetId>,
        scheduled_for: ScheduledInstant,
    ) -> Self {
        let (correlation_id, event_id) = occurrence_ids(
            identity,
            step.as_str(),
            target.map(TargetId::as_str),
            scheduled_for.utc(),
        );
        Self {
            identity,
            step,
            target,
            scheduled_for,
            correlation_id,
            event_id: event_id.into(),
        }
    }

    /// Returns the tenant, pipeline, and immutable deployed revision.
    pub fn publication(&self) -> &'a PublicationId {
        self.identity
    }

    /// Returns the compiled block selected by Registry.
    pub fn step(&self) -> &'a str {
        self.step.as_str()
    }

    /// Returns the configured target, when a target is explicit.
    pub fn target(&self) -> Option<&'a str> {
        self.target.map(TargetId::as_str)
    }

    /// Returns the scheduled instant in UTC, including during replay.
    pub fn scheduled_for(&self) -> DateTime<Utc> {
        self.scheduled_for.utc()
    }

    /// Returns the stable timer correlation ID.
    pub fn correlation_id(&self) -> Uuid {
        self.correlation_id
    }

    /// Returns the exact command ID the authority must bind in its proof.
    pub fn event_id(&self) -> Uuid {
        self.event_id.as_uuid()
    }

    pub(crate) fn exact_coordinates(
        &self,
    ) -> (
        &StepId,
        Option<&TargetId>,
        ScheduledInstant,
        ExecutionCommandId,
    ) {
        (self.step, self.target, self.scheduled_for, self.event_id)
    }

    pub(crate) fn command(
        &self,
        catalogue: &PublicationCatalog,
        authority: ScheduledAuthorization,
    ) -> Result<PipelineCommand, ScheduleError> {
        let (_, route) = self.route(catalogue)?;
        let tenant = self.identity.tenant_id();
        source_object_id(authority.storage_uri.as_str(), tenant)
            .map_err(|_| ScheduleError::InvalidAuthorization)?;

        let mut payload = Map::from_iter([
            (
                "scheduled_for".to_owned(),
                Value::String(
                    self.scheduled_for()
                        .to_rfc3339_opts(SecondsFormat::AutoSi, false),
                ),
            ),
            (
                "record".to_owned(),
                json!({
                    "tenant_id": tenant,
                    "storage_path": authority.storage_uri.as_str(),
                }),
            ),
        ]);
        if let Some(target) = self.target() {
            payload
                .insert("target".to_owned(), Value::String(target.to_owned()));
        }

        let mut command = PipelineCommand::new(
            self.identity,
            route,
            CommandParts {
                event_id: self.event_id(),
                correlation_id: self.correlation_id,
                causation_id: self.correlation_id,
                occurred_at: self.scheduled_for(),
                entity_id: self.target().map(str::to_owned),
                admission: None,
                payload,
                attributes: Map::new(),
            },
        );
        command.release_with_proof(authority.lineage);
        Ok(command)
    }

    pub(crate) fn route<'b>(
        &self,
        catalogue: &'b PublicationCatalog,
    ) -> Result<(&'b Publication, &'b StepRoute), ScheduleError> {
        let publication = catalogue
            .get(self.identity)
            .ok_or(ScheduleError::InconsistentPublication)?;
        let route = publication
            .step(self.step())
            .filter(|step| step.accepts_timer())
            .ok_or(ScheduleError::InconsistentPublication)?;
        Ok((publication, route))
    }
}

pub(crate) fn occurrence_ids(
    identity: &PublicationId,
    step: &str,
    target: Option<&str>,
    time: DateTime<Utc>,
) -> (Uuid, Uuid) {
    let correlation_id = Uuid::new_v5(
        &Uuid::NAMESPACE_URL,
        format!(
            "{}:{}:{}:{}",
            identity.execution_identity(),
            step,
            target.unwrap_or("-"),
            time.to_rfc3339_opts(SecondsFormat::AutoSi, false)
        )
        .as_bytes(),
    );
    let event_id =
        Uuid::new_v5(&correlation_id, format!("step:{step}").as_bytes());

    (correlation_id, event_id)
}

/// Scheduler state is scoped to the current immutable publications.
///
/// Each schedule holds one occurrence and target position. The caller sets the
/// restart watermark and replay age. Kafka and the execution ledger
/// deduplicate a replayed occurrence by its stable command ID.
pub struct CausalScheduler {
    cursors: Vec<Cursor>,
    replay_age: TimeDelta,
}

impl CausalScheduler {
    /// Compiles timer definitions with the supplied exclusive UTC watermark.
    ///
    /// Starting at current time schedules future work only. Starting at a
    /// durable or operator-selected earlier instant allows bounded replay.
    ///
    /// # Errors
    ///
    /// Rejects invalid published schedules and nonpositive replay ages.
    pub fn new(
        catalogue: &PublicationCatalog,
        after: DateTime<Utc>,
        replay_age: TimeDelta,
    ) -> Result<Self, ScheduleError> {
        if replay_age <= TimeDelta::zero() {
            return Err(ScheduleError::InvalidSchedule);
        }
        let mut scheduler = Self {
            cursors: Vec::new(),
            replay_age,
        };
        scheduler.refresh(catalogue, after)?;
        Ok(scheduler)
    }

    /// Reloads schedules, retaining only unchanged publication and block
    /// cursors.
    ///
    /// New revisions start strictly after the supplied UTC watermark. An
    /// invalid refresh leaves the previous schedule unchanged.
    ///
    /// # Errors
    ///
    /// Rejects invalid timer expressions, targets or publication snapshots.
    pub fn refresh(
        &mut self,
        catalogue: &PublicationCatalog,
        after: DateTime<Utc>,
    ) -> Result<(), ScheduleError> {
        let existing: HashMap<_, _> = self
            .cursors
            .iter()
            .map(|cursor| ((&cursor.identity, cursor.step.as_str()), cursor))
            .collect();
        let mut cursors = Vec::new();
        for publication in catalogue.publications() {
            for id in publication.scheduled_steps() {
                let step = publication
                    .step(id)
                    .ok_or(ScheduleError::InconsistentPublication)?;
                if !step.accepts_timer() {
                    continue;
                }
                let identity = publication.identity();
                let cursor = match existing.get(&(identity, id.as_str())) {
                    Some(existing) => (*existing).clone(),
                    None => Cursor::new(identity, step, after)?,
                };
                cursors.push(cursor);
            }
        }
        cursors.sort_by(|left, right| left.key().cmp(&right.key()));
        self.cursors = cursors;

        Ok(())
    }

    /// Returns the next UTC wake-up, including pending retries and targets.
    pub fn next_wake(&self) -> Option<DateTime<Utc>> {
        self.cursors.iter().filter_map(Cursor::ready_at).min()
    }

    pub(crate) async fn dispatch_next(
        &mut self,
        now: DateTime<Utc>,
        dispatch: impl AsyncFnOnce(
            &ScheduledOccurrence<'_>,
        )
            -> Result<ScheduledDispatch, ScheduleError>,
    ) -> Result<ScheduledDispatch, ScheduleError> {
        let Some((index, due)) = self.select_due(now)? else {
            return Ok(ScheduledDispatch::Idle);
        };
        let started = Instant::now();
        match dispatch(&due).await {
            Ok(outcome) => {
                self.advance(index)?;
                Ok(outcome)
            },
            Err(error) => {
                let settled_at = TimeDelta::from_std(started.elapsed())
                    .ok()
                    .and_then(|elapsed| now.checked_add_signed(elapsed))
                    .ok_or(ScheduleError::InvalidSchedule)?;
                self.cursors
                    .get_mut(index)
                    .ok_or(ScheduleError::InvalidSchedule)?
                    .defer(settled_at)?;
                Err(error)
            },
        }
    }

    fn select_due(
        &mut self,
        now: DateTime<Utc>,
    ) -> Result<Option<(usize, ScheduledOccurrence<'_>)>, ScheduleError> {
        let oldest = now
            .checked_sub_signed(self.replay_age)
            .ok_or(ScheduleError::InvalidSchedule)?;
        for cursor in &mut self.cursors {
            if cursor.next.is_some_and(|next| next < oldest) {
                cursor.next = next_time(&cursor.cron, oldest, true)?;
                cursor.target = 0;
                cursor.retry = None;
            }
        }
        let selected = self
            .cursors
            .iter()
            .enumerate()
            .filter_map(|(index, cursor)| {
                let ready = cursor.ready_at()?;
                let due = cursor.next?;
                (ready <= now).then_some((index, cursor, due, ready))
            })
            .min_by_key(|(_, _, _, ready)| *ready);
        let Some((index, cursor, time, _)) = selected else {
            return Ok(None);
        };
        let target = cursor
            .targets
            .get(cursor.target)
            .ok_or(ScheduleError::InvalidSchedule)?
            .as_ref();
        let instant = ScheduledInstant::parse(time)
            .map_err(|_| ScheduleError::InvalidSchedule)?;
        Ok(Some((
            index,
            ScheduledOccurrence::from_coordinates(
                &cursor.identity,
                &cursor.step,
                target,
                instant,
            ),
        )))
    }

    fn advance(&mut self, index: usize) -> Result<(), ScheduleError> {
        let cursor = self
            .cursors
            .get_mut(index)
            .ok_or(ScheduleError::InvalidSchedule)?;
        let current = cursor.next.ok_or(ScheduleError::InvalidSchedule)?;
        let next_target = cursor
            .target
            .checked_add(1)
            .ok_or(ScheduleError::InvalidSchedule)?;
        if next_target < cursor.targets.len() {
            cursor.target = next_target;
        } else {
            cursor.next = next_time(&cursor.cron, current, false)?;
            cursor.target = 0;
        }
        cursor.retry = None;

        Ok(())
    }
}

#[derive(Clone, Copy)]
struct DispatchRetry {
    ready_at: DateTime<Utc>,
    delay_seconds: u32,
}

#[derive(Clone)]
struct Cursor {
    identity: PublicationId,
    step: StepId,
    cron: Cron,
    targets: Vec<Option<TargetId>>,
    next: Option<DateTime<Utc>>,
    target: usize,
    retry: Option<DispatchRetry>,
}

impl Cursor {
    fn new(
        identity: &PublicationId,
        step: &StepRoute,
        after: DateTime<Utc>,
    ) -> Result<Self, ScheduleError> {
        let expression = step.cron().ok_or(ScheduleError::InvalidSchedule)?;
        let cron = parse_cron(expression)?;
        let targets = parse_targets(step.parameters().get("targets"))?;
        let next = next_time(&cron, after, false)?;
        Ok(Self {
            identity: identity.clone(),
            step: step.typed_id().clone(),
            cron,
            targets,
            next,
            target: 0,
            retry: None,
        })
    }

    fn ready_at(&self) -> Option<DateTime<Utc>> {
        self.next.map(|next| {
            self.retry.map_or(next, |retry| next.max(retry.ready_at))
        })
    }

    fn defer(&mut self, now: DateTime<Utc>) -> Result<(), ScheduleError> {
        let delay_seconds =
            self.retry.map_or(INITIAL_RETRY_SECONDS, |retry| {
                retry.delay_seconds.saturating_mul(2).min(MAX_RETRY_SECONDS)
            });
        let ready_at = now
            .checked_add_signed(TimeDelta::seconds(i64::from(delay_seconds)))
            .ok_or(ScheduleError::InvalidSchedule)?;
        self.retry = Some(DispatchRetry {
            ready_at,
            delay_seconds,
        });
        Ok(())
    }

    fn key(&self) -> (&str, &str, &str, &str) {
        (
            self.identity.tenant_id(),
            self.identity.pipeline_id(),
            self.identity.revision_id(),
            self.step.as_str(),
        )
    }
}

fn parse_targets(
    value: Option<&Value>,
) -> Result<Vec<Option<TargetId>>, ScheduleError> {
    let Some(value) = value else {
        return Ok(vec![None]);
    };
    let targets = value.as_array().ok_or(ScheduleError::InvalidSchedule)?;
    if targets.is_empty() {
        return Ok(vec![None]);
    }

    let mut seen = HashSet::new();
    let mut unique = Vec::with_capacity(targets.len());
    for candidate in targets {
        let target =
            candidate.as_str().ok_or(ScheduleError::InvalidSchedule)?;
        if seen.insert(target) {
            unique.push(Some(
                TargetId::parse(target.to_owned())
                    .map_err(|_| ScheduleError::InvalidSchedule)?,
            ));
        }
    }
    Ok(unique)
}

fn parse_cron(expression: &str) -> Result<Cron, ScheduleError> {
    let expression = expression.trim();
    let parser = CronParser::builder().sloppy_ranges(true).build();
    let parts: Vec<_> = expression.split_whitespace().collect();
    let parsed = match parts.as_slice() {
        [alias] if alias.eq_ignore_ascii_case("@midnight") => {
            parser.parse("@daily")
        },
        [minute, hour, day, month, weekday, second] => parser.parse(&format!(
            "{second} {minute} {hour} {day} {month} {weekday}"
        )),
        [minute, hour, day, month, weekday, second, year] => {
            parser.parse(&format!(
                "{second} {minute} {hour} {day} {month} {weekday} {year}"
            ))
        },
        _ => parser.parse(expression),
    };

    parsed.map_err(|_| ScheduleError::InvalidSchedule)
}

fn next_time(
    cron: &Cron,
    after: DateTime<Utc>,
    inclusive: bool,
) -> Result<Option<DateTime<Utc>>, ScheduleError> {
    match cron.find_next_occurrence(&after, inclusive) {
        Ok(next) => Ok(Some(next)),
        Err(CronError::TimeSearchLimitExceeded) => Ok(None),
        Err(_) => Err(ScheduleError::InvalidSchedule),
    }
}

#[cfg(test)]
#[path = "../../../tests/unit/schedule/service.rs"]
mod tests;
