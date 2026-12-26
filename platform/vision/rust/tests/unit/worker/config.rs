//! Tests worker configuration and exact publication selection.

use std::error::Error;

use serde_json::{Map, Value, json};

use super::RuntimeConfig;

#[test]
fn accepts_text_flags_and_passes_only_configured_child_environment()
-> Result<(), Box<dyn Error>> {
    let limits = json!({
        "cpu_millis": 1000, "memory_bytes": 1073741824, "gpu_millis": 0, "vram_bytes": 0
    });
    let config: RuntimeConfig = serde_json::from_value(json!({
        "mode": "local",
        "program": "/usr/bin/python3",
        "args": ["--profiles", "/etc/vision/profiles.json"],
        "environment": {"PYTHONUNBUFFERED": "1"},
        "capacity": limits,
        "tenant_capacity": limits,
        "worker_limit": 1,
        "queue_capacity": 1,
        "idle_seconds": 10,
        "lifecycle_seconds": 30,
        "execution_seconds": 60
    }))?;
    let (_, profile, _, _) = config.profile()?;
    let command = profile.command();
    let command = command.as_std();

    assert!(
        command
            .get_args()
            .eq(["--profiles", "/etc/vision/profiles.json"])
    );
    assert_eq!(command.get_envs().count(), 1);
    assert!(command.get_envs().any(|(name, value)| {
        name == "PYTHONUNBUFFERED" &&
            value.is_some_and(|content| content == "1")
    }));

    Ok(())
}

#[test]
fn selects_each_step_in_the_same_lane_without_selecting_other_tenants()
-> Result<(), Box<dyn Error + Send + Sync>> {
    use galadril_vision::admission::PipelineCommand;
    use galadril_vision::publication::{
        Publication, PublicationCatalog, PublicationId, ResourceClass,
    };

    const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    let identity = PublicationId::new("tenant", "mail", REVISION)?;
    let publication = Publication::from_runtime_definition(
        identity,
        &serde_json::to_vec(&json!({
            "name": "mail",
            "sources": [{"id": "raw", "topic": "mail.raw", "schema_path": "mail.avsc"}],
            "pipeline": [
                {"step": "first", "type": "forward", "input_from": ["raw"]},
                {"step": "second", "type": "forward", "input_from": ["first"]}
            ]
        }))?,
    )?;
    let catalogue = PublicationCatalog::new([publication])?;
    let configs = serde_json::from_value(json!([
        {"tenant": "tenant", "pipeline": "mail", "revision": REVISION, "step": "first"},
        {"tenant": "tenant", "pipeline": "mail", "revision": REVISION, "step": "second"}
    ]))?;
    let bindings =
        crate::Bindings::new(&catalogue, ResourceClass::Cpu, configs)?;

    for (tenant, step, expected) in [
        ("tenant", "first", true),
        ("tenant", "second", true),
        ("other", "first", false),
        ("tenant", "unknown", false),
    ] {
        let wire = json!({
            "schema_version": 1,
            "event_id": "51cd359a-110d-4c79-8b5f-fea7bdaf1b22",
            "correlation_id": "51cd359a-110d-4c79-8b5f-fea7bdaf1b22",
            "occurred_at": "2026-12-05T00:00:00Z",
            "tenant_id": tenant,
            "pipeline": format!("{tenant}/mail/{REVISION}"),
            "step": step,
            "step_type": "forward",
            "resource_class": "cpu"
        });
        let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
        assert_eq!(bindings.get(&command).is_some(), expected);
    }
    Ok(())
}

#[test]
fn requires_a_scope_for_ray_and_keeps_controller_credentials_out_of_children()
-> Result<(), Box<dyn Error>> {
    let limits = json!({
        "cpu_millis": 1000, "memory_bytes": 1073741824, "gpu_millis": 0, "vram_bytes": 0
    });
    let mut config: Map<String, Value> = serde_json::from_value(json!({
        "mode": "ray-managed", "program": "/usr/bin/python3", "args": [],
        "environment": {}, "capacity": limits, "tenant_capacity": limits,
        "worker_limit": 1, "queue_capacity": 1, "idle_seconds": 10,
        "lifecycle_seconds": 30, "execution_seconds": 60
    }))?;
    let configuration = |document| {
        serde_json::from_value::<RuntimeConfig>(Value::Object(document))
    };
    let missing_scope = configuration(config.clone())?;
    assert!(matches!(
        missing_scope.profile(),
        Err(super::ConfigurationError::JournalScope)
    ));
    config.insert("journal_scope".to_owned(), json!("managed-fixture"));
    let (_, _, policy, ray) = configuration(config.clone())?.profile()?;
    assert_eq!(ray.operation_timeout, policy.lifecycle_timeout);
    assert_eq!(ray.execution_timeout, policy.execution_timeout);
    config.insert("mode".to_owned(), json!("distributed"));
    assert!(configuration(config.clone())?.profile().is_ok());
    config.insert(
        "environment".to_owned(),
        json!({"VISION_RAY_JOURNAL_DATABASE_URL": "not-a-worker-setting"}),
    );
    assert!(matches!(
        configuration(config)?.profile(),
        Err(super::ConfigurationError::JournalCredentialInChild)
    ));

    Ok(())
}

#[test]
fn validates_the_combined_command_limit() -> Result<(), Box<dyn Error>> {
    use super::CommandConcurrency;

    assert!(serde_json::from_value::<CommandConcurrency>(json!(0)).is_err());
    assert!(serde_json::from_value::<CommandConcurrency>(json!(65)).is_err());
    assert_eq!(
        serde_json::from_value::<CommandConcurrency>(json!(4))?
            .get()
            .get(),
        4
    );
    Ok(())
}

#[test]
fn fenced_resolve_is_the_default_and_read_only_is_explicit()
-> Result<(), Box<dyn Error + Send + Sync>> {
    use galadril_vision::publication::{
        Publication, PublicationCatalog, PublicationId, ResourceClass,
    };

    const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    let publication = Publication::from_runtime_definition(
        PublicationId::new("tenant", "mail", REVISION)?,
        &serde_json::to_vec(&json!({
            "name": "mail",
            "sources": [{"id": "raw", "topic": "mail.raw", "schema_path": "mail.avsc"}],
            "pipeline": [
                {"step": "resolve", "type": "resolve", "input_from": ["raw"]},
                {"step": "resolve-again", "type": "resolve", "input_from": ["resolve"]},
            ],
        }))?,
    )?;
    let catalogue = PublicationCatalog::new([publication])?;
    let mut config: Map<String, Value> = serde_json::from_value(json!({
        "tenant": "tenant", "pipeline": "mail", "revision": REVISION,
        "step": "resolve", "profile": "local-cpu",
        "resources": { "cpu_millis": 1000, "memory_bytes": 1024, "gpu_millis": 0, "vram_bytes": 0 },
    }))?;
    let binding = |document| serde_json::from_value(Value::Object(document));
    let mut second = config.clone();
    second.insert("step".to_owned(), json!("resolve-again"));
    let duplicate = crate::Bindings::new(
        &catalogue,
        ResourceClass::Cpu,
        vec![binding(config.clone())?, binding(second)?],
    )?;
    assert!(matches!(
        duplicate.scientific_profiles(),
        Err(super::ConfigurationError::DuplicateProfile)
    ));

    let fenced = crate::Bindings::new(
        &catalogue,
        ResourceClass::Cpu,
        vec![binding(config.clone())?],
    )?;
    assert!(fenced.requires_identity_schema());
    config.insert("resolution_mode".to_owned(), json!("read-only"));
    let read_only = crate::Bindings::new(
        &catalogue,
        ResourceClass::Cpu,
        vec![binding(config)?],
    )?;
    assert!(!read_only.requires_identity_schema());
    Ok(())
}

#[test]
fn execution_service_rejects_launch_parameters_and_local_modes()
-> Result<(), Box<dyn Error>> {
    let limits = json!({"cpu_millis":1000,"memory_bytes":1073741824,"gpu_millis":0,"vram_bytes":0});
    let config = json!({
        "mode":"execution","args":[],"environment":{},
        "capacity":limits,"tenant_capacity":limits,"worker_limit":1,"queue_capacity":1,
        "idle_seconds":10,"lifecycle_seconds":30,"execution_seconds":60
    });
    let valid: RuntimeConfig = serde_json::from_value(config.clone())?;
    valid.check_execution_service()?;
    for (field, value) in [
        ("mode", json!("local")),
        ("mode", json!("ray-managed")),
        ("program", json!("/bin/sh")),
        ("args", json!(["--dangerous-override"])),
        ("environment", json!({"TOKEN":"fixture"})),
    ] {
        let mut invalid: Map<String, Value> =
            serde_json::from_value(config.clone())?;
        invalid.insert(field.to_owned(), value);
        let invalid: RuntimeConfig =
            serde_json::from_value(Value::Object(invalid))?;
        assert!(matches!(
            invalid.check_execution_service(),
            Err(super::ConfigurationError::PluginIsolation)
        ));
    }
    Ok(())
}

#[test]
fn isolated_plugin_is_bound_to_the_exact_registry_artifact_and_profile()
-> Result<(), Box<dyn Error + Send + Sync>> {
    use galadril_vision::publication::{
        Publication, PublicationId, ResourceClass,
    };
    use vision_orchestration::wire::RuntimeName;

    const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    let digest = "a".repeat(64);
    let publication = Publication::from_runtime_definition(
        PublicationId::new("tenant", "fixture", REVISION)?,
        &serde_json::to_vec(&json!({
            "sources":[{"id":"source","topic":"raw","schema_path":"text.avsc"}],
            "pipeline":[{"step":"count","type":"algorithm","input_from":["source"],
                "capability_id":"signalprobe.algorithm.count","capability_version":"7.2.1+fixture",
                "capability_binding":{"artifact_sha256":digest,"projection_version":1,
                    "input_path":"record.raw_payload.content","output_key":"count"}}]
        }))?,
    )?;
    let config = |permit: &str, artifact_sha256: &str| {
        serde_json::from_value(json!({
            "tenant":"tenant","pipeline":"fixture","revision":REVISION,
            "step":"count","profile":"neutral-worker",
            "resources":{"cpu_millis":1000,"memory_bytes":1073741824,"gpu_millis":0,"vram_bytes":0},
            "plugin_artifact":{"permit":permit,"artifact_sha256":artifact_sha256}
        }))
    };
    assert!(
        crate::binding(
            &publication,
            config("/approved/plugin", &"b".repeat(64))?
        )
        .is_err()
    );
    assert!(
        crate::binding(&publication, config("relative/plugin", &digest)?)
            .is_err()
    );
    let (binding, lane) =
        crate::binding(&publication, config("/approved/plugin", &digest)?)?;
    assert_eq!(lane, ResourceClass::Cpu);
    let crate::ConfiguredBinding::Plugin { launch, .. } = binding else {
        return Err("isolated plugin binding was not selected".into());
    };

    assert_eq!(launch.artifact.artifact_sha256.as_str(), digest);
    assert_eq!(
        launch.artifact.permit,
        std::path::Path::new("/approved/plugin")
    );
    assert_eq!(launch.step, RuntimeName::try_from("count")?);
    assert_eq!(launch.capability_id, "signalprobe.algorithm.count");
    assert_eq!(launch.capability_version, "7.2.1+fixture");
    assert_eq!(launch.publication_sha256, publication.definition_sha256());
    Ok(())
}

#[test]
fn composed_worker_requires_private_deployment_approval_matching_registry()
-> Result<(), Box<dyn Error + Send + Sync>> {
    use galadril_registry::gol::projection::ProjectionApproval;
    use galadril_vision::publication::{Publication, PublicationId};

    const REVISION: &str = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    let digest = "a".repeat(64);
    let approval = json!({
        "schema":r#"module fixture.linkage version "1.0.0"; refine Percent = i64[0..100] @label(Public) @requires(transfer);"#,
        "input_port":"Percent","read":"Percent","write":"Percent","output_port":"Percent"
    });
    let profile =
        serde_json::from_value::<ProjectionApproval>(approval.clone())?
            .compile()
            .ok_or("missing local profile")?;
    let publication = Publication::from_runtime_definition(
        PublicationId::new("tenant", "fixture", REVISION)?,
        &serde_json::to_vec(&json!({
            "sources":[{"id":"source","topic":"raw","schema_path":"text.avsc"}],
            "pipeline":[{"step":"count","type":"algorithm","input_from":["source"],
                "capability_id":"signalprobe.algorithm.count","capability_version":"7.2.1",
                "ontology_required":true,"params":{"gol_transfer_symbol_key":"fixture.linkage::Sample"},
                "capability_binding":{"artifact_sha256":digest,"projection_version":2,
                    "input_path":"data.raw","output_key":"count","gol_projection_sha256":profile.pin()}}]
        }))?,
    )?;
    let mut config = json!({
        "tenant":"tenant","pipeline":"fixture","revision":REVISION,
        "step":"count","profile":"neutral-worker",
        "resources":{"cpu_millis":1000,"memory_bytes":1073741824,"gpu_millis":0,"vram_bytes":0},
        "plugin_artifact":{"permit":"/approved/plugin","artifact_sha256":digest}
    });
    assert!(
        crate::binding(&publication, serde_json::from_value(config.clone())?)
            .is_err()
    );
    config
        .as_object_mut()
        .ok_or("config")?
        .insert("gol_projection".into(), approval);
    let (binding, _) =
        crate::binding(&publication, serde_json::from_value(config)?)?;
    let crate::ConfiguredBinding::Plugin { launch, .. } = binding else {
        return Err("unbound publication".into());
    };
    assert_eq!(launch.publication_sha256, publication.definition_sha256());
    Ok(())
}
