//! Tests worker result validation, retry policy and persisted effects.

use std::error::Error;

use serde_json::json;
use vision_orchestration::model::Requirements;

use super::*;

#[test]
fn retry_preserves_the_published_budget_and_failure_policy() {
    assert_eq!(
        disposition(ErrorCode::Unavailable, 0, 1),
        FailureDisposition::Retry,
    );
    assert_eq!(
        disposition(ErrorCode::DeadlineExceeded, 1, 1),
        FailureDisposition::Terminal,
    );
    assert_eq!(
        disposition(ErrorCode::AccessDenied, 0, 1),
        FailureDisposition::Terminal,
    );
}

#[test]
fn scientific_outcomes_accept_only_the_closed_contract()
-> Result<(), Box<dyn Error>> {
    let output = json!({"type": "failed", "failure": {
        "code": "unavailable", "phase": "handler",
        "occurrence_id": "8016fc83-1889-4576-a439-f372f2198503",
    }});
    let outcome = wire::decode_worker_outcome(output)?;
    let ScientificOutcome::Failed { failure } = outcome else {
        return Err("expected a typed worker failure".into());
    };

    let diagnostic = failure.diagnostic();
    assert_eq!(
        diagnostic.wire_value(),
        json!({"code": "unavailable", "phase": "handler",
               "occurrence_id": "8016fc83-1889-4576-a439-f372f2198503"}),
    );

    assert!(
        wire::decode_worker_outcome(json!({
            "type": "completed", "output": {}, "admission": "unexpected"
        }))
        .is_err()
    );
    assert!(
        wire::decode_worker_outcome(json!({
            "type": "failed", "failure": {
                "code": "opaque_provider_failure", "phase": "handler",
                "occurrence_id": "8016fc83-1889-4576-a439-f372f2198503"
            }
        }))
        .is_err()
    );
    Ok(())
}

const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";

pub(super) fn published_catalogue()
-> Result<PublicationCatalog, Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let definition = json!({
        "sources": [{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
        "pipeline": [
            {
                "step":"embed","type":"inference","input_from":["mail"],
                "model":"encoder", "params":{"gol_transfer_symbol_key":"mail::Document"}
            },
            {
                "step":"sink","type":"sink","input_from":["embed"],
                "params":{"gol_transfer_symbol_key":"mail::Document"}
            }
        ]
    });
    let runtime = Publication::from_runtime_definition(
        identity,
        definition.to_string().as_bytes(),
    )?;
    Ok(PublicationCatalog::new([runtime])?)
}

pub(super) fn command() -> Result<PipelineCommand, Box<dyn Error>> {
    let wire = json!({
        "schema_version": 1,
        "event_id": "51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
        "correlation_id": "7ff83e87-5017-40f3-b3d7-048ad68c89cd",
        "occurred_at": "2026-12-05T10:00:00Z",
        "tenant_id": "tenant",
        "pipeline": format!("tenant/mail/{REVISION}"),
        "step": "embed",
        "step_type": "inference",
        "resource_class": "gpu",
        "lineage": "server-proof",
        "payload": {"record": {"storage_path": "s3://lake/tenant/raw/file", "tenant_id":"tenant"}}
    });
    Ok(PipelineCommand::decode(&serde_json::to_vec(&wire)?)?)
}

pub(super) fn observation(
    storage_path: &str,
    tenant: &str,
) -> Map<String, Value> {
    Map::from_iter([
        (
            "record".to_owned(),
            json!({"storage_path":storage_path,"tenant_id":tenant}),
        ),
        ("data".to_owned(), json!({"embedding":[0.0,1.0]})),
    ])
}

#[test]
fn result_wire_excludes_authority_and_preserves_successor_identity()
-> Result<(), Box<dyn Error>> {
    let catalogue = published_catalogue()?;
    let command = command()?;
    let admitted = admit_command(&catalogue, &command, ResourceClass::Gpu)?;
    let result = ResultEvent::completed(
        &command,
        Duration::ZERO,
        observation("s3://lake/tenant/raw/file", "tenant"),
    )?;
    assert_eq!(result.body().get("admission"), None);
    let mut legacy = result.body().clone();
    legacy
        .as_object_mut()
        .ok_or("expected result JSON object")?
        .insert("admission".to_owned(), json!("original-admission"));
    assert!(matches!(
        ResultEvent::replay(&admitted, legacy),
        Err(WorkerServiceError::InvalidResult)
    ));
    let replayed = ResultEvent::replay(&admitted, result.body().clone())?;
    assert_eq!(replayed.event_id(), result.event_id());
    let successors = replayed.successors(&admitted)?;
    let [successor] = successors.as_slice() else {
        return Err("result must create one authorized successor".into());
    };
    assert_eq!(successor.step_id(), "sink");
    assert_eq!(successor.causation_id(), Some(replayed.event_id()));
    wire::verify_parent_output(successor, admitted.step(), result.body())?;
    let mut misrouted = result.body().clone();
    *misrouted.get_mut("step").ok_or("missing producer")? = json!("other");
    assert!(
        wire::verify_parent_output(successor, admitted.step(), &misrouted)
            .is_err()
    );
    let mut altered = result.body().clone();
    let data = altered
        .pointer_mut("/output/data")
        .ok_or("missing output")?;
    *data = json!({"prediction":{"partition":{"investigate":true}}});
    assert!(
        wire::verify_parent_output(successor, admitted.step(), &altered)
            .is_err()
    );
    let mut substituted = result.body().clone();
    *substituted.get_mut("command_id").ok_or("missing ID")? =
        json!(Uuid::new_v4());
    assert!(
        wire::verify_parent_output(successor, admitted.step(), &substituted)
            .is_err()
    );
    assert_eq!(successor.lineage(), None);
    assert!(matches!(
        wire::command_publication(successor),
        Err(WorkerServiceError::InvalidResult)
    ));

    let broker =
        replayed.into_publication(&command, WorkerDestination::Results);
    assert_eq!(broker.key.as_uuid(), result.event_id());
    assert_eq!(broker.payload.get("admission"), None);
    Ok(())
}

#[test]
fn output_cannot_change_the_gateway_bound_source() -> Result<(), Box<dyn Error>>
{
    let command = command()?;
    for (source, tenant) in [
        ("s3://lake/tenant/raw/other", "tenant"),
        ("s3://lake/tenant/raw/file", "foreign"),
    ] {
        let outcome = ResultEvent::completed(
            &command,
            Duration::ZERO,
            observation(source, tenant),
        );
        assert!(matches!(outcome, Err(WorkerServiceError::InvalidResult)));
    }
    Ok(())
}

#[tokio::test]
async fn native_steps_preserve_payload_and_persist_the_filter_decision_for_routing()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let publication = Publication::from_runtime_definition(
        identity.clone(),
        serde_json::to_string(&json!({
            "sources":[{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
            "pipeline":[
                {"step":"forward","type":"forward","input_from":["mail"]},
                {"step":"filter","type":"filter","input_from":["forward"],
                 "params":{"conditions":[{"field":"subject","operator":"equals","value":"Facture"}]}},
                {"step":"sink","type":"sink","input_from":["filter"]}
            ],
        }))?.as_bytes(),
    )?;
    let forward = NativeBinding::compile(&publication, "forward")?;
    let filter = NativeBinding::compile(&publication, "filter")?;
    assert!(matches!(
        NativeBinding::compile(&publication, "sink"),
        Err(WorkerServiceError::UnsupportedStep)
    ));
    let catalogue = PublicationCatalog::new([publication])?;
    let wire = json!({
        "schema_version":1,
        "event_id":"51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
        "correlation_id":"7ff83e87-5017-40f3-b3d7-048ad68c89cd",
        "occurred_at":"2026-12-05T10:00:00Z",
        "tenant_id":"tenant",
        "pipeline": identity.execution_identity(),
        "step":"filter",
        "step_type":"filter",
        "resource_class":"cpu",
        "lineage":"server-proof",
        "payload":{
            "record":{
                "storage_path":"s3://lake/tenant/raw/file",
                "raw_payload":{"metadata":{"condition_fields_v1":{"subject":["Other"]}}}
            },
            "filter_accepted":true
        },
    });
    let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
    let admitted = admit_command(&catalogue, &command, ResourceClass::Cpu)?;
    assert!(matches!(
        WorkerBinding::from(&forward).select(&admitted),
        Err(WorkerServiceError::UnsupportedStep)
    ));
    assert!(matches!(
        WorkerBinding::from(&filter).select(&admitted)?,
        Work::Native(_)
    ));
    assert_eq!(
        forward.execute(command.payload()).await?,
        *command.payload()
    );

    let output = filter.execute(command.payload()).await?;
    assert_eq!(output.get("filter_accepted"), Some(&json!(false)));
    assert_eq!(output.get("record"), command.payload().get("record"));
    let result = ResultEvent::completed(&command, Duration::ZERO, output)?;
    let replayed = ResultEvent::replay(&admitted, result.body().clone())?;
    assert!(replayed.successors(&admitted)?.is_empty());
    Ok(())
}

#[test]
fn read_only_resolution_uses_model_free_worker_and_requires_builtin_step()
-> Result<(), Box<dyn Error>> {
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let publication = Publication::from_runtime_definition(
        identity.clone(),
        serde_json::to_string(&json!({
            "sources":[{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
            "pipeline":[
                {"step":"resolve","type":"resolve","input_from":["mail"]},
                {"step":"plugin","type":"resolve","input_from":["resolve"],
                 "capability_id":"application.resolve"}
            ],
        }))?
        .as_bytes(),
    )?;
    let catalogue = PublicationCatalog::new([publication])?;
    let mut wire = serde_json::to_value(command()?)?;
    let envelope = wire
        .as_object_mut()
        .ok_or("command envelope must be a JSON object")?;
    envelope.insert("step".to_owned(), json!("resolve"));
    envelope.insert("step_type".to_owned(), json!("resolve"));
    envelope.insert("resource_class".to_owned(), json!("cpu"));
    let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
    let admitted = admit_command(&catalogue, &command, ResourceClass::Cpu)?;
    let requirements = Requirements::try_from(
        vision_orchestration::wire::ResourceVector::new(1_000, 1_024, 0, 0),
    )?;
    let profile = RuntimeName::try_from("resolve-profile")?;
    let binding = ScientificBinding::read_only_resolution(
        identity.clone(),
        RuntimeName::try_from("resolve")?,
        profile.clone(),
        requirements,
    );
    let affinity = binding.affinity(&admitted)?;
    assert_eq!(affinity.model().as_str(), "no-model");
    assert_eq!(affinity.profile().as_str(), profile.as_str());

    let wire = serde_json::to_value(command)?;
    let mut envelope = wire
        .as_object()
        .ok_or("command envelope must be a JSON object")?
        .clone();
    envelope.insert("step".to_owned(), json!("plugin"));
    let plugin = PipelineCommand::decode(&serde_json::to_vec(&envelope)?)?;
    let plugin = admit_command(&catalogue, &plugin, ResourceClass::Cpu)?;
    let plugin_binding = ScientificBinding::read_only_resolution(
        identity,
        RuntimeName::try_from("plugin")?,
        profile,
        requirements,
    );
    assert!(matches!(
        plugin_binding.affinity(&plugin),
        Err(WorkerServiceError::UnsupportedStep)
    ));
    Ok(())
}

#[test]
fn sink_requires_commit_evidence_and_recovers_the_original_record()
-> Result<(), Box<dyn Error>> {
    let mut envelope = serde_json::to_value(command()?)?;
    let payload = envelope
        .get_mut("payload")
        .and_then(Value::as_object_mut)
        .ok_or("command payload is missing")?;
    payload.insert("data".to_owned(), json!([{"entity_id":"one"}]));
    let command = PipelineCommand::decode(&serde_json::to_vec(&envelope)?)?;
    let claimed = Map::from_iter([
        (
            "record".to_owned(),
            command
                .payload()
                .get("record")
                .ok_or("record required")?
                .clone(),
        ),
        ("data".to_owned(), json!({"persisted": true})),
    ]);

    let unconfirmed = wire::sink_outcome(
        &command,
        Ok(ScientificOutcome::Completed {
            output: ExecutionOutput::Dynamic(claimed.clone()),
        }),
        false,
    );
    assert!(matches!(
        unconfirmed,
        Err(WorkerServiceError::SinkCommitUnconfirmed)
    ));

    let recovered = wire::sink_outcome(
        &command,
        Err(WorkerServiceError::CessationUnconfirmed),
        true,
    )?;
    let ScientificOutcome::Completed { output } = recovered else {
        return Err(WorkerServiceError::InvalidResult.into());
    };
    assert_eq!(output.into_payload(), claimed);

    let payload = envelope
        .get_mut("payload")
        .and_then(Value::as_object_mut)
        .ok_or("command payload is missing")?;
    payload.insert("data".to_owned(), json!([]));
    let empty = PipelineCommand::decode(&serde_json::to_vec(&envelope)?)?;
    let no_effect = wire::sink_outcome(
        &empty,
        Ok(ScientificOutcome::Completed {
            output: ExecutionOutput::Dynamic(claimed.clone()),
        }),
        false,
    )?;
    let ScientificOutcome::Completed { output } = no_effect else {
        return Err(WorkerServiceError::InvalidResult.into());
    };
    assert_eq!(output.into_payload(), claimed);
    Ok(())
}

#[test]
fn observed_lineage_requires_the_exact_command_and_result()
-> Result<(), Box<dyn Error>> {
    let source = command()?;
    let id = Uuid::from_u128(415);
    let known = Some(id.into());
    let running = lineage_event(&source, "running", source.attempt(), None);
    assert!(running.matches_recovery_lineage(&source, None));
    assert!(!running.matches_recovery_lineage(&source, known));
    let completed =
        || lineage_event(&source, "completed", source.attempt(), Some(id));
    let line = completed();
    assert!(line.matches_recovery_lineage(&source, known));
    assert!(!line.matches_recovery_lineage(&source, None));
    assert!(
        !line.matches_recovery_lineage(
            &source,
            Some(Uuid::from_u128(416).into())
        )
    );
    for (field, value) in [
        ("output_refs", json!([])),
        ("output_refs", json!([id, id])),
        ("output_refs", json!([source.event_id()])),
        ("input_refs", json!([id])),
        ("attempt", json!(source.attempt() + 1)),
        ("command_id", json!(id)),
        ("status", json!("running")),
        ("tenant_id", json!("foreign")),
        ("event_id", json!(id)),
        ("occurred_at", json!(false)),
        ("authority", json!("unexpected")),
    ] {
        let mut changed = completed();
        changed
            .payload
            .as_object_mut()
            .ok_or("expected envelope")?
            .insert(field.into(), value);
        assert!(!changed.matches_recovery_lineage(&source, known), "{field}");
    }
    let mut missing = completed();
    missing
        .payload
        .as_object_mut()
        .ok_or("expected envelope")?
        .remove("output_refs");
    assert!(!missing.matches_recovery_lineage(&source, known));
    Ok(())
}

#[test]
fn restored_causal_lineage_matches_a_fixed_delivery()
-> Result<(), Box<dyn Error>> {
    let source = PipelineCommand::decode(&serde_json::to_vec(&json!({
        "schema_version": 1,
        "event_id": "51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
        "correlation_id": "7ff83e87-5017-40f3-b3d7-048ad68c89cd",
        "causation_id": "2fbda0c3-4ba7-4aeb-99a0-88a439de1ac3",
        "occurred_at": "2026-12-05T10:00:00Z",
        "tenant_id": "tenant",
        "pipeline": format!("tenant/trial/{REVISION}"),
        "step": "estimate",
        "step_type": "causal",
        "resource_class": "causal",
        "attributes": {"trace_id":"1234567890abcdef1234567890abcdef"},
        "attempt": 2
    }))?)?;
    let result = Uuid::from_u128(415);
    let known = Some(result.into());
    let mut line = WorkerPublication {
        destination: WorkerDestination::Lineage,
        key: Uuid::parse_str("9fdb2e5f-26a7-5f59-b4ea-d4687035d1a6")?.into(),
        correlation_id: source.correlation_id().into(),
        payload: json!({
            "schema_version": 1,
            "event_id": "9fdb2e5f-26a7-5f59-b4ea-d4687035d1a6",
            "correlation_id": "7ff83e87-5017-40f3-b3d7-048ad68c89cd",
            "causation_id": "51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
            "occurred_at": "2026-12-05T10:00:01Z",
            "tenant_id": "tenant",
            "entity_id": null,
            "pipeline": format!("tenant/trial/{REVISION}"),
            "command_id":"51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
            "step":"estimate",
            "step_type":"causal",
            "resource_class":"causal",
            "status":"completed",
            "attempt":2,
            "attributes":{"trace_id":"1234567890abcdef1234567890abcdef"},
            "trace_id":"1234567890abcdef1234567890abcdef",
            "input_refs":["2fbda0c3-4ba7-4aeb-99a0-88a439de1ac3"],
            "output_refs":["00000000-0000-0000-0000-00000000019f"]
        }),
    };
    assert!(line.matches_recovery_lineage(&source, known));
    assert!(
        lineage_event(&source, "completed", 2, Some(result))
            .matches_recovery_lineage(&source, known)
    );
    assert!(
        !lineage_event(&source, "completed", 1, Some(result))
            .matches_recovery_lineage(&source, known)
    );
    line.destination = WorkerDestination::Results;
    assert!(!line.matches_recovery_lineage(&source, known));
    line.destination = WorkerDestination::Lineage;
    line.correlation_id = result.into();
    assert!(!line.matches_recovery_lineage(&source, known));
    line.correlation_id = source.correlation_id().into();
    line.key = result.into();
    assert!(!line.matches_recovery_lineage(&source, known));
    Ok(())
}
