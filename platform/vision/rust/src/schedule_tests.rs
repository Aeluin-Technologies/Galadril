use std::error::Error;

use serde_json::json;

use super::*;
use crate::publication::Publication;

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

fn catalogue(
    revision: &str,
    expression: &str,
    targets: Value,
) -> Result<PublicationCatalog, Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "causes", revision)?;
    let document = json!({
        "sources": [],
        "pipeline": [
            {
                "step":"causal", "type":"causal", "input_from": [],
                "params":{
                    "trigger":"cron", "cron":expression,
                    "targets":targets, "gol_transfer_symbol_key":"analysis::Transfer"
                }
            }
        ]
    });
    let runtime = Publication::from_runtime_definition(
        identity,
        document.to_string().as_bytes(),
    )?;
    Ok(PublicationCatalog::new([runtime])?)
}

fn date(value: &str) -> Result<DateTime<Utc>, chrono::ParseError> {
    value.parse()
}

#[test]
fn timer_matches_existing_utc_ids_and_keeps_scope_out_of_authored_parameters()
-> Result<(), Box<dyn Error>> {
    let catalogue = catalogue(REVISION, "@hourly", json!(["entity:one"]))?;
    let due = date("2026-12-07T10:00:00Z")?;
    let mut scheduler = CausalScheduler::new(
        &catalogue,
        date("2026-12-07T09:00:00Z")?,
        TimeDelta::hours(2),
    )?;
    let (index, occurrence) =
        scheduler.select_due(due)?.ok_or("no occurrence")?;
    assert_eq!(occurrence.scheduled_for(), due);
    assert_eq!(occurrence.target(), Some("entity:one"));
    assert_eq!(
        occurrence.event_id(),
        Uuid::parse_str("71838468-7c41-547a-a8a9-c17e82e77c2c")?
    );
    assert_eq!(
        occurrence.correlation_id(),
        Uuid::parse_str("9e386988-599a-581d-97a2-160addc77f48")?
    );

    let authorization = ScheduledAuthorization::new(
        "s3://lake/tenant/raw/signed".to_owned(),
        "opaque-proof".to_owned(),
    )?;
    let command = occurrence.command(&catalogue, authorization)?;
    assert_eq!(command.occurred_at(), due);
    assert_eq!(command.storage_path(), Some("s3://lake/tenant/raw/signed"));
    assert_eq!(command.lineage(), Some("opaque-proof"));
    assert!(command.admission().is_none());
    assert_eq!(
        command
            .payload()
            .get("scheduled_for")
            .and_then(Value::as_str),
        Some("2026-12-07T10:00:00+00:00")
    );
    assert_eq!(
        command.payload().get("target").and_then(Value::as_str),
        Some("entity:one")
    );

    scheduler.advance(index)?;
    assert!(scheduler.select_due(due)?.is_none());
    Ok(())
}

#[test]
fn failed_send_reuses_same_occurrence_and_old_backlog_expires()
-> Result<(), Box<dyn Error>> {
    let catalogue =
        catalogue(REVISION, "* * * * *", json!(["entity:one", "entity:two"]))?;
    let now = date("2026-12-07T10:00:00Z")?;
    let mut scheduler = CausalScheduler::new(
        &catalogue,
        date("2026-12-07T09:00:00Z")?,
        TimeDelta::minutes(2),
    )?;
    let (index, first) = scheduler.select_due(now)?.ok_or("no occurrence")?;
    assert_eq!(first.scheduled_for(), date("2026-12-07T09:58:00Z")?);
    let first_id = first.event_id();

    let (_, retry) = scheduler.select_due(now)?.ok_or("no retry")?;
    assert_eq!(retry.event_id(), first_id);
    scheduler.advance(index)?;
    let (_, next) = scheduler.select_due(now)?.ok_or("no next target")?;
    assert_eq!(next.target(), Some("entity:two"));
    assert_ne!(next.event_id(), first_id);
    Ok(())
}

#[test]
fn revision_refresh_preserves_only_exact_existing_publication_cursors()
-> Result<(), Box<dyn Error>> {
    let first = catalogue(REVISION, "@hourly", json!(["entity:one"]))?;
    let next = catalogue(
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "@hourly",
        json!(["entity:one"]),
    )?;
    let start = date("2026-12-07T09:00:00Z")?;
    let now = date("2026-12-07T10:00:00Z")?;
    let mut scheduler =
        CausalScheduler::new(&first, start, TimeDelta::hours(2))?;
    let (_, occurrence) = scheduler.select_due(now)?.ok_or("no occurrence")?;
    let original = occurrence.event_id();

    scheduler.refresh(&first, now)?;
    let (_, same) = scheduler
        .select_due(now)?
        .ok_or("lost pending occurrence")?;
    assert_eq!(same.event_id(), original);
    scheduler.refresh(&next, now)?;
    assert!(scheduler.select_due(now)?.is_none());
    let future = date("2026-12-07T11:00:00Z")?;
    let (_, fresh) = scheduler
        .select_due(future)?
        .ok_or("no refreshed occurrence")?;
    assert_ne!(fresh.event_id(), original);
    Ok(())
}

#[test]
fn cron_supports_trailing_seconds_day_union_and_aliases()
-> Result<(), Box<dyn Error>> {
    let after = date("2026-12-07T10:01:00Z")?;
    assert_eq!(
        next_time(&parse_cron("* * * * * 20")?, after, false)?,
        Some(date("2026-12-07T10:01:20Z")?)
    );
    assert_eq!(
        next_time(&parse_cron("0 10 1 * mon")?, after, false)?,
        Some(date("2026-12-14T10:00:00Z")?)
    );
    assert_eq!(
        next_time(&parse_cron("@midnight")?, after, false)?,
        Some(date("2026-12-08T00:00:00Z")?)
    );
    assert!(parse_cron("broken").is_err());
    Ok(())
}

#[test]
fn scheduled_commands_require_authority_for_the_exact_tenant_source()
-> Result<(), Box<dyn Error>> {
    let catalogue = catalogue(REVISION, "@hourly", json!(["entity:one"]))?;
    let mut scheduler = CausalScheduler::new(
        &catalogue,
        date("2026-12-07T09:00:00Z")?,
        TimeDelta::hours(2),
    )?;
    let (_, occurrence) = scheduler
        .select_due(date("2026-12-07T10:00:00Z")?)?
        .ok_or("no occurrence")?;
    let foreign = ScheduledAuthorization::new(
        "s3://lake/foreign/raw/source".to_owned(),
        "opaque-proof".to_owned(),
    )?;

    assert!(matches!(
        occurrence.command(&catalogue, foreign),
        Err(ScheduleError::InvalidAuthorization)
    ));
    assert!(matches!(
        ScheduledAuthorization::new(
            "s3://lake/tenant/raw/source".to_owned(),
            String::new()
        ),
        Err(ScheduleError::InvalidAuthorization)
    ));
    Ok(())
}
