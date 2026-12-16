//! Tests causal scheduling, refresh and replay boundaries.

use std::error::Error;

use serde_json::json;

use super::*;
use crate::admission::admit_command;
use crate::publication::{Publication, ResourceClass};

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

fn catalogue(
    revision: &str,
    expression: &str,
    targets: &Value,
) -> Result<PublicationCatalog, Box<dyn Error>> {
    Ok(PublicationCatalog::new([publication(
        "tenant", revision, expression, targets,
    )?])?)
}

fn publication(
    tenant: &str,
    revision: &str,
    expression: &str,
    targets: &Value,
) -> Result<Publication, Box<dyn Error>> {
    let identity = PublicationId::new(tenant, "causes", revision)?;
    let document = json!({
        "sources": [],
        "pipeline": [
            {
                "step":"causal", "type":"causal", "input_from": [],
                "params":{
                    "trigger":"cron", "cron":expression,
                    "targets":targets, "gol_transfer_symbol_key":"analysis::Transfer",
                    "retry_policy":{"max_retries":2}
                }
            }
        ]
    });
    Ok(Publication::from_runtime_definition(
        identity,
        document.to_string().as_bytes(),
    )?)
}

fn date(value: &str) -> Result<DateTime<Utc>, chrono::ParseError> {
    value.parse()
}

#[test]
fn timer_matches_existing_utc_ids_and_keeps_scope_out_of_authored_parameters()
-> Result<(), Box<dyn Error>> {
    let catalogue = catalogue(REVISION, "@hourly", &json!(["entity:one"]))?;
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
    let catalogue = catalogue(
        REVISION,
        "* * * * *",
        &json!(["entity:one", "entity:two"]),
    )?;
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

#[tokio::test]
async fn unresolved_authority_does_not_pin_other_publications()
-> Result<(), Box<dyn Error>> {
    let catalogue = PublicationCatalog::new([
        publication("tenant-a", REVISION, "@hourly", &json!(["entity:one"]))?,
        publication("tenant-b", REVISION, "@hourly", &json!(["entity:two"]))?,
    ])?;
    let due = date("2026-12-07T10:00:00Z")?;
    let mut scheduler = CausalScheduler::new(
        &catalogue,
        due - TimeDelta::minutes(1),
        TimeDelta::minutes(2),
    )?;
    let (_, occurrence) = scheduler.select_due(due)?.ok_or("no occurrence")?;
    let original = occurrence.event_id();

    let denied = scheduler
        .dispatch_next(due, async |selected| {
            assert_eq!(selected.event_id(), original);
            Err(ScheduleError::Gateway(GolError::Denied))
        })
        .await;
    assert!(matches!(
        denied,
        Err(ScheduleError::Gateway(GolError::Denied))
    ));

    let unrelated = scheduler
        .dispatch_next(due, async |selected| {
            assert_eq!(selected.publication().tenant_id(), "tenant-b");
            Ok(ScheduledDispatch::Published)
        })
        .await?;
    assert_eq!(unrelated, ScheduledDispatch::Published);

    assert_eq!(
        scheduler
            .dispatch_next(due, async |_| {
                Err(ScheduleError::InvalidSchedule)
            })
            .await?,
        ScheduledDispatch::Idle
    );

    let retry = scheduler.next_wake().ok_or("missing retry")?;
    assert!(retry >= due + TimeDelta::seconds(2));
    assert_ne!(retry, due + TimeDelta::hours(1));
    let published = scheduler
        .dispatch_next(retry, async |selected| {
            assert_eq!(selected.event_id(), original);
            assert_eq!(selected.target(), Some("entity:one"));
            assert_eq!(selected.scheduled_for(), due);
            Ok(ScheduledDispatch::Published)
        })
        .await?;
    assert_eq!(published, ScheduledDispatch::Published);
    assert_eq!(scheduler.next_wake(), Some(due + TimeDelta::hours(1)));
    Ok(())
}

#[test]
fn scheduled_retry_has_a_capped_delay_and_expires_with_its_occurrence()
-> Result<(), Box<dyn Error>> {
    let catalogue = catalogue(REVISION, "@hourly", &json!(["entity:one"]))?;
    let due = date("2026-12-07T10:00:00Z")?;
    let mut scheduler = CausalScheduler::new(
        &catalogue,
        due - TimeDelta::minutes(1),
        TimeDelta::minutes(2),
    )?;
    let (index, initial) =
        scheduler.select_due(due)?.ok_or("no occurrence")?;
    let first_id = initial.event_id();
    let cursor = scheduler.cursors.get_mut(index).ok_or("missing cursor")?;
    let mut attempt = due;
    for delay in [2, 4, 8, 16, 30, 30] {
        cursor.defer(attempt)?;
        attempt += TimeDelta::seconds(delay);
        assert_eq!(cursor.ready_at(), Some(attempt));
    }

    assert!(scheduler.select_due(due + TimeDelta::minutes(3))?.is_none());
    let future = due + TimeDelta::hours(1);
    assert_eq!(scheduler.next_wake(), Some(future));
    let (_, resumed) = scheduler
        .select_due(future)?
        .ok_or("missing next occurrence")?;
    assert_eq!(resumed.scheduled_for(), future);
    assert_ne!(resumed.event_id(), first_id);
    Ok(())
}

#[test]
fn revision_refresh_preserves_only_exact_existing_publication_cursors()
-> Result<(), Box<dyn Error>> {
    let first = catalogue(REVISION, "@hourly", &json!(["entity:one"]))?;
    let next = catalogue(
        "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
        "@hourly",
        &json!(["entity:one"]),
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
    let catalogue = catalogue(REVISION, "@hourly", &json!(["entity:one"]))?;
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

fn scheduled_command(
    catalogue: &PublicationCatalog,
    due: DateTime<Utc>,
) -> Result<Value, Box<dyn Error>> {
    let before = due - TimeDelta::minutes(1);
    let mut scheduler =
        CausalScheduler::new(catalogue, before, TimeDelta::hours(2))?;
    let (_, occurrence) = scheduler.select_due(due)?.ok_or("no occurrence")?;
    let proof = ScheduledAuthorization::new(
        "s3://lake/tenant/raw/signed".to_owned(),
        "opaque-proof".to_owned(),
    )?;
    Ok(serde_json::to_value(occurrence.command(catalogue, proof)?)?)
}

#[test]
fn only_discovery_can_schedule_inference_under_an_exact_occurrence()
-> Result<(), Box<dyn Error>> {
    let catalogue = |discovery: Value| -> Result<_, Box<dyn Error>> {
        let document = json!({"sources":[], "pipeline":[{
            "step":"detect", "type":"inference", "model":"detector",
            "input_from":[], "ontology_required":true,
            "params":{
                "trigger":"cron", "cron":"@hourly", "targets":["scope"],
                "gol_symbol_key":"analysis::Input",
                "gol_transfer_symbol_key":"analysis::Transfer",
                "partition":{"version":"1", "features":["x"],
                    "axes":[{"field":"group","kind":"category"}],
                    "discovery":discovery}
            }
        }]});
        Ok(PublicationCatalog::new([
            Publication::from_runtime_definition(
                PublicationId::new("tenant", "analysis", REVISION)?,
                &serde_json::to_vec(&document)?,
            )?,
        ])?)
    };
    let due = date("2026-12-07T10:00:00Z")?;
    let active = catalogue(json!({"series":"x"}))?;
    let ordinary = catalogue(Value::Null)?;
    let mut wire = scheduled_command(&active, due)?;
    let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
    assert!(
        admit_command(&active, &command, ResourceClass::Gpu)?.is_scheduled()
    );
    assert!(admit_command(&ordinary, &command, ResourceClass::Gpu).is_err());
    assert!(
        CausalScheduler::new(&ordinary, due, TimeDelta::hours(2))?
            .next_wake()
            .is_none()
    );
    *wire
        .pointer_mut("/payload/target")
        .ok_or("missing target")? = json!("other");
    let tampered = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
    assert!(admit_command(&active, &tampered, ResourceClass::Gpu).is_err());
    Ok(())
}

#[test]
fn admits_published_exact_occurrence_and_preserves_its_clock_on_retry()
-> Result<(), Box<dyn Error>> {
    let catalogue = catalogue(REVISION, "@hourly", &json!(["entity:one"]))?;
    let due = date("2026-12-07T10:00:00Z")?;
    let wire = scheduled_command(&catalogue, due)?;
    let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
    let admitted = admit_command(&catalogue, &command, ResourceClass::Causal)?;
    assert!(admitted.is_scheduled());

    let later = due + TimeDelta::minutes(5);
    let retry = admitted.retry(later).ok_or("missing retry")?;
    assert_eq!(retry.occurred_at(), due);
    assert_eq!(retry.event_id(), command.event_id());
    assert_eq!(retry.correlation_id(), command.correlation_id());
    assert_eq!(retry.lineage(), command.lineage());
    assert_eq!(retry.attempt(), 1);
    assert!(
        admit_command(&catalogue, &retry, ResourceClass::Causal)?
            .is_scheduled()
    );
    Ok(())
}

#[test]
fn rejects_same_signed_command_id_with_altered_scheduled_fields()
-> Result<(), Box<dyn Error>> {
    let active =
        catalogue(REVISION, "@hourly", &json!(["entity:one", "entity:two"]))?;
    let due = date("2026-12-07T10:00:00Z")?;
    let wire = scheduled_command(&active, due)?;
    for (field, value) in [
        ("/correlation_id", json!(Uuid::from_u128(24))),
        ("/causation_id", json!(Uuid::from_u128(25))),
        ("/occurred_at", json!("2026-12-07T10:03:00Z")),
        ("/entity_id", json!("entity:two")),
        ("/admission", json!("generic-live-admission")),
        ("/lineage", Value::Null),
        ("/payload/scheduled_for", json!("2026-12-07T11:00:00+00:00")),
        ("/payload/target", json!("entity:two")),
        (
            "/payload/record/storage_path",
            json!("s3://lake/foreign/raw/signed"),
        ),
        (
            "/payload/record",
            json!({
                "tenant_id":"tenant",
                "storage_path":"s3://lake/tenant/raw/signed",
                "raw_payload":{"untrusted":true},
            }),
        ),
    ] {
        let mut altered = wire.clone();
        *altered.pointer_mut(field).ok_or("missing fixture field")? = value;
        let command = PipelineCommand::decode(&serde_json::to_vec(&altered)?)?;
        assert!(
            admit_command(&active, &command, ResourceClass::Causal).is_err(),
            "{field}"
        );
    }

    let mut altered_target = wire.clone();
    *altered_target
        .pointer_mut("/entity_id")
        .ok_or("missing entity")? = json!("entity:two");
    *altered_target
        .pointer_mut("/payload/target")
        .ok_or("missing target")? = json!("entity:two");
    let altered_target =
        PipelineCommand::decode(&serde_json::to_vec(&altered_target)?)?;
    assert!(
        admit_command(&active, &altered_target, ResourceClass::Causal)
            .is_err()
    );

    let mut altered_clock = wire.clone();
    *altered_clock
        .pointer_mut("/occurred_at")
        .ok_or("missing timestamp")? = json!("2026-12-07T11:00:00Z");
    *altered_clock
        .pointer_mut("/payload/scheduled_for")
        .ok_or("missing occurrence")? = json!("2026-12-07T11:00:00+00:00");
    let altered_clock =
        PipelineCommand::decode(&serde_json::to_vec(&altered_clock)?)?;
    assert!(
        admit_command(&active, &altered_clock, ResourceClass::Causal).is_err()
    );

    let unapproved = catalogue(
        REVISION,
        "30 * * * *",
        &json!(["entity:one", "entity:two"]),
    )?;
    let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
    assert!(
        admit_command(&unapproved, &command, ResourceClass::Causal).is_err()
    );
    let wrong_target = catalogue(REVISION, "@hourly", &json!(["entity:two"]))?;
    assert!(
        admit_command(&wrong_target, &command, ResourceClass::Causal).is_err()
    );
    Ok(())
}

#[test]
fn event_causal_work_accepts_target_and_rejects_reserved_clock()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "causes", REVISION)?;
    let raw = json!({
        "sources":[{"id":"intake", "schema_path":"text.avsc"}],
        "pipeline":[{"step":"causal","type":"causal","input_from":["intake"]}]
    });
    let runtime = Publication::from_runtime_definition(
        identity.clone(),
        raw.to_string().as_bytes(),
    )?;
    let catalogue = PublicationCatalog::new([runtime])?;
    let mut event = json!({
        "schema_version":1,
        "event_id":Uuid::from_u128(1),
        "correlation_id":Uuid::from_u128(2),
        "occurred_at":"2026-12-07T10:00:00Z",
        "tenant_id":"tenant",
        "pipeline":identity.execution_identity(),
        "step":"causal",
        "step_type":"causal",
        "resource_class":"causal",
        "lineage":"opaque-proof",
        "payload":{
            "target":"entity:one",
            "record":{"tenant_id":"tenant","storage_path":"s3://lake/tenant/raw/signed"}
        }
    });
    let valid = PipelineCommand::decode(&serde_json::to_vec(&event)?)?;
    assert!(
        !admit_command(&catalogue, &valid, ResourceClass::Causal)?
            .is_scheduled()
    );

    event
        .get_mut("payload")
        .and_then(Value::as_object_mut)
        .ok_or("invalid fixture")?
        .insert(
            "scheduled_for".to_owned(),
            json!("2026-12-07T10:00:00+00:00"),
        );
    let forged = PipelineCommand::decode(&serde_json::to_vec(&event)?)?;
    assert!(
        admit_command(&catalogue, &forged, ResourceClass::Causal).is_err()
    );
    Ok(())
}
