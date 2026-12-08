//! Revalidate a scheduled occurrence at the worker's broker boundary.

use chrono::SecondsFormat;
use serde_json::Value;

use super::{occurrence_ids, parse_cron, parse_targets};
use crate::admission::{AdmissionError, PipelineCommand};
use crate::gol::source_object_id;
use crate::publication::{StepKind, StepRoute, Trigger};

pub(crate) fn verify_scheduled_command(
    command: &PipelineCommand,
    step: &StepRoute,
) -> Result<bool, AdmissionError> {
    if step.trigger() != Trigger::Cron {
        return if command.payload().contains_key("scheduled_for") {
            Err(AdmissionError::CommandRouteMismatch)
        } else {
            Ok(false)
        };
    }

    if step.kind() != StepKind::Causal ||
        command.lineage().is_none() ||
        command.admission().is_some() ||
        !command.attributes().is_empty()
    {
        return Err(AdmissionError::CommandRouteMismatch);
    }
    let target = verify_timer_payload(command)?;
    verify_occurrence(command, step, target)?;

    Ok(true)
}

fn verify_timer_payload(
    command: &PipelineCommand,
) -> Result<Option<&str>, AdmissionError> {
    let payload = command.payload();
    let target = match payload.get("target") {
        Some(Value::String(target)) => Some(target.as_str()),
        None => None,
        _ => return Err(AdmissionError::CommandRouteMismatch),
    };
    let clock = command.occurred_at();
    let canonical = clock.to_rfc3339_opts(SecondsFormat::AutoSi, false);
    if payload.len() != 2 + usize::from(target.is_some()) ||
        target != command.entity_id() ||
        clock.timestamp_subsec_nanos() != 0 ||
        payload.get("scheduled_for").and_then(Value::as_str) !=
            Some(canonical.as_str())
    {
        return Err(AdmissionError::CommandRouteMismatch);
    }

    let record = payload
        .get("record")
        .and_then(Value::as_object)
        .ok_or(AdmissionError::CommandRouteMismatch)?;
    let tenant = command.identity().tenant_id();
    if record.len() != 2 ||
        record.get("tenant_id").and_then(Value::as_str) != Some(tenant)
    {
        return Err(AdmissionError::CommandRouteMismatch);
    }
    let source = command
        .storage_path()
        .ok_or(AdmissionError::CommandRouteMismatch)?;
    source_object_id(source, tenant)
        .map_err(|_| AdmissionError::CommandRouteMismatch)?;

    Ok(target)
}

fn verify_occurrence(
    command: &PipelineCommand,
    step: &StepRoute,
    target: Option<&str>,
) -> Result<(), AdmissionError> {
    let now = command.occurred_at();
    let (correlation, event) =
        occurrence_ids(command.identity(), step.id(), target, now);
    if command.event_id() != event ||
        command.correlation_id() != correlation ||
        command.causation_id() != Some(correlation)
    {
        return Err(AdmissionError::CommandRouteMismatch);
    }

    let declared = parse_targets(step.parameters().get("targets"))
        .map_err(|_| AdmissionError::CommandRouteMismatch)?;
    let cron = step.cron().ok_or(AdmissionError::CommandRouteMismatch)?;
    let cron =
        parse_cron(cron).map_err(|_| AdmissionError::CommandRouteMismatch)?;
    if !declared.iter().any(|allowed| {
        allowed
            .as_ref()
            .map(crate::domain::schedule::TargetId::as_str) ==
            target
    }) || !cron
        .is_time_matching(&now)
        .map_err(|_| AdmissionError::CommandRouteMismatch)?
    {
        return Err(AdmissionError::CommandRouteMismatch);
    }

    Ok(())
}
