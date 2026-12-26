//! Durable provenance is bound to values; it never replaces live permission
//! checks.

#[path = "../src/application/usecases/gol/receipts.rs"]
mod receipts;

use anyhow::Result;
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use galadril_ontology::authorization::{Flow, Operation};
use galadril_ontology::{Classification, ModuleVersion, Version};
use receipts::{
    CommandHandoff, Dependency, LineageOrigin, ReceiptScope, ReceiptSigner,
};
use ring::hmac;
use serde_json::{Value, json};
use uuid::Uuid;

impl ReceiptSigner {
    fn issue(
        &self,
        scope: &ReceiptScope<'_>,
        flow: &Flow,
        value: &Value,
    ) -> Result<String> {
        self.batch().prepare(scope, flow, value)?.publish()
    }
}

#[test]
fn receipt_binding_ignores_object_order_but_keeps_array_order() -> Result<()> {
    let signer = ReceiptSigner::new(&[17; 32])?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("ObservationState".parse()?)
            .into();
    let scope = ReceiptScope {
        tenant: "tenant_a",
        target: &target,
        instance_id: "observation_1",
        generation: "abcdef0123456789abcdef0123456789",
        source_revision: "original_etag",
        dependencies: &Default::default(),
        lineage: None,
    };
    let original =
        serde_json::from_str(r#"{"values":[1,2],"metadata":{"z":3,"a":4}}"#)?;
    let reordered =
        serde_json::from_str(r#"{"metadata":{"a":4,"z":3},"values":[1,2]}"#)?;
    let altered =
        serde_json::from_str(r#"{"metadata":{"a":4,"z":3},"values":[2,1]}"#)?;

    let token = signer.issue(
        &scope,
        &Flow::new(Classification::Restricted),
        &original,
    )?;

    signer.verify(&token, scope.tenant, scope.instance_id, &reordered)?;
    assert!(
        signer
            .verify(&token, scope.tenant, scope.instance_id, &altered)
            .is_err()
    );
    Ok(())
}

#[test]
fn expanded_eskg_metadata_fits_the_worker_receipt_transport() -> Result<()> {
    let signer = ReceiptSigner::new(&[17; 32])?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("IdentityPrototype".parse()?)
            .into();
    let instance_id = &format!("gol:{}:{}", "a".repeat(64), "b".repeat(64));
    let dependencies = (0..100)
        .map(|index| Dependency {
            ontology: "e2e.lifecycle".into(),
            target: format!(
                "e2e.lifecycle::ObservationState.effect_{index:03}"
            ),
            instance_id: if index < 73 {
                "__schema".into()
            } else {
                instance_id.to_owned()
            },
            revision: "c".repeat(64),
            operation: if index < 73 {
                Operation::Describe
            } else {
                Operation::Read
            },
        })
        .collect();
    let value = json!({"entity_id": instance_id});
    let token = signer.issue(
        &ReceiptScope {
            tenant: "tenant_a",
            target: &target,
            instance_id,
            generation: "abcdef0123456789abcdef0123456789",
            source_revision: "0123456789abcdef0123456789abcdef",
            dependencies: &dependencies,
            lineage: None,
        },
        &Flow::new(Classification::Restricted),
        &value,
    )?;
    assert!(token.len() <= 65536);
    let verified = signer.verify(&token, "tenant_a", instance_id, &value)?;
    assert!(verified.dependencies == dependencies);
    Ok(())
}

#[test]
fn provenance_preserves_repeated_field_dependencies_within_the_wire_budget()
-> Result<()> {
    let signer = ReceiptSigner::new(&[17; 32])?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("ObservationState".parse()?)
            .into();
    let dependencies = (0..37)
        .flat_map(|instance| {
            (0..80).map(move |field| Dependency {
                ontology: "e2e.lifecycle".into(),
                target: format!(
                    "e2e.lifecycle::ObservationState.field_{field:02}"
                ),
                instance_id: format!("gol:{instance:064x}:{instance:064x}"),
                revision: format!("{instance:064x}"),
                operation: Operation::Read,
            })
        })
        .collect();
    let value = json!({"kind": "Observation"});
    let token = signer.issue(
        &ReceiptScope {
            tenant: "tenant_a",
            target: &target,
            instance_id: "observation_1",
            generation: "abcdef0123456789abcdef0123456789",
            source_revision: "0123456789abcdef0123456789abcdef",
            dependencies: &dependencies,
            lineage: None,
        },
        &Flow::new(Classification::Restricted),
        &value,
    )?;
    assert!(token.len() <= 65536);
    let (payload, _) = token
        .split_once('.')
        .ok_or_else(|| anyhow::anyhow!("Missing receipt separator"))?;
    let body: Value =
        serde_json::from_slice(&URL_SAFE_NO_PAD.decode(payload)?)?;
    assert_eq!(body.get("format"), Some(&json!(4)));
    let groups = body
        .pointer("/dependencies/groups")
        .and_then(Value::as_array)
        .ok_or_else(|| {
            anyhow::anyhow!("Missing grouped dependency wire data")
        })?;
    assert_eq!(groups.len(), 37);
    let verified =
        signer.verify(&token, "tenant_a", "observation_1", &value)?;
    assert!(verified.dependencies == dependencies);
    Ok(())
}

#[test]
fn legacy_receipts_preserve_live_dependencies_for_value_reads() -> Result<()> {
    let key = [17; 32];
    let signer = ReceiptSigner::new(&key)?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("ObservationState".parse()?)
            .into();
    let dependencies = [Dependency {
        ontology: String::new(),
        target: String::new(),
        instance_id: "raw:tenant_a/source".into(),
        revision: "original_etag".into(),
        operation: Operation::Read,
    }]
    .into_iter()
    .collect();
    let value = json!({"kind": "Observation"});
    let token = signer.issue(
        &ReceiptScope {
            tenant: "tenant_a",
            target: &target,
            instance_id: "observation_1",
            generation: "abcdef0123456789abcdef0123456789",
            source_revision: "original_etag",
            dependencies: &dependencies,
            lineage: None,
        },
        &Flow::new(Classification::Restricted),
        &value,
    )?;
    let (encoded, _) = token.split_once('.').ok_or_else(|| {
        anyhow::anyhow!("The issued receipt lacks a signature separator")
    })?;
    let mut legacy: Value =
        serde_json::from_slice(&URL_SAFE_NO_PAD.decode(encoded)?)?;
    let fields = legacy.as_object_mut().ok_or_else(|| {
        anyhow::anyhow!("The issued receipt lacks a JSON object")
    })?;
    for (version, wire) in [
        (2, serde_json::to_value(&dependencies)?),
        (
            3,
            json!({
                "strings": ["", "raw:tenant_a/source", "original_etag"],
                "rows": [[0, 0, 1, 2, Operation::Read]]
            }),
        ),
    ] {
        fields.insert("format".into(), json!(version));
        fields.insert("dependencies".into(), wire);
        let bytes = serde_json::to_vec(&*fields)?;
        let tag = hmac::sign(&hmac::Key::new(hmac::HMAC_SHA256, &key), &bytes);
        let legacy_token = format!(
            "{}.{}",
            URL_SAFE_NO_PAD.encode(&bytes),
            URL_SAFE_NO_PAD.encode(tag.as_ref())
        );
        let verified = signer.verify(
            &legacy_token,
            "tenant_a",
            "observation_1",
            &value,
        )?;
        assert!(verified.dependencies == dependencies);
        assert!(verified.lineage.is_none());
    }
    Ok(())
}

#[test]
fn durable_lineage_is_bound_to_the_source_and_exact_publication() -> Result<()>
{
    let signer = ReceiptSigner::new(&[17; 32])?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("ObservationState".parse()?)
            .into();
    let origin = LineageOrigin {
        issuer: "gateway".into(),
        subject_id: "original_actor".into(),
        source_object_id: "raw:tenant_a/raw/default/nonce/example".into(),
        source_revision: "original_etag".into(),
        source_marker: [53; 32],
        pipeline_id: "causal_demo".into(),
        pipeline_revision_id: "published_revision".into(),
        producer_block: None,
        pins: Default::default(),
        handoff: Some(CommandHandoff {
            block_id: "causal".into(),
            command_id: Uuid::from_u128(42),
            input_digest: None,
        }),
    };
    let scope = ReceiptScope {
        tenant: "tenant_a",
        target: &target,
        instance_id: "observation_1",
        generation: "abcdef0123456789abcdef0123456789",
        source_revision: "0123456789abcdef0123456789abcdef",
        dependencies: &Default::default(),
        lineage: Some(&origin),
    };
    let token = signer.issue(
        &scope,
        &Flow::new(Classification::Restricted),
        &json!({"kind": "Observation"}),
    )?;
    let lineage = signer.verify_lineage(
        &token,
        "tenant_a",
        &origin.source_object_id,
        "causal_demo",
        "published_revision",
    )?;
    assert_eq!(lineage.lineage, Some(origin.clone()));
    assert!(!origin.produced_by(
        "causal_demo",
        "published_revision",
        "causal"
    ));
    let mut scoped = origin.clone();
    scoped.handoff = None;
    scoped.producer_block = Some("resolve".into());
    assert!(scoped.produced_by(
        "causal_demo",
        "published_revision",
        "resolve"
    ));
    assert!(!scoped.produced_by("other", "published_revision", "resolve"));
    assert!(!scoped.produced_by("causal_demo", "new", "resolve"));
    assert!(!scoped.produced_by("causal_demo", "published_revision", "other"));
    lineage.verify_command("causal", Uuid::from_u128(42))?;
    assert!(
        lineage
            .verify_command("causal", Uuid::from_u128(43))
            .is_err()
    );
    assert!(
        lineage
            .verify_command("other", Uuid::from_u128(42))
            .is_err()
    );
    for (tenant, source, pipeline, revision) in [
        (
            "tenant_b",
            origin.source_object_id.as_str(),
            "causal_demo",
            "published_revision",
        ),
        (
            "tenant_a",
            "raw:tenant_a/other",
            "causal_demo",
            "published_revision",
        ),
        (
            "tenant_a",
            origin.source_object_id.as_str(),
            "other",
            "published_revision",
        ),
        (
            "tenant_a",
            origin.source_object_id.as_str(),
            "causal_demo",
            "other_revision",
        ),
    ] {
        assert!(
            signer
                .verify_lineage(&token, tenant, source, pipeline, revision)
                .is_err()
        );
    }
    let unbound = signer.issue(
        &ReceiptScope {
            lineage: None,
            ..scope
        },
        &Flow::new(Classification::Restricted),
        &json!({"kind": "Observation"}),
    )?;
    assert!(
        signer
            .verify_lineage(
                &unbound,
                "tenant_a",
                &origin.source_object_id,
                "causal_demo",
                "published_revision"
            )
            .is_err()
    );
    Ok(())
}

#[test]
fn signed_provenance_cannot_be_rebound_to_another_value_or_resource()
-> Result<()> {
    let signer = ReceiptSigner::new(&[17; 32])?;
    let target = ModuleVersion::new(
        "communication.mail".parse()?,
        Version::new(1, 0, 0),
    )
    .reference("Message".parse()?)
    .into();
    let scope = ReceiptScope {
        tenant: "tenant_a",
        target: &target,
        instance_id: "event_1",
        generation: "abcdef0123456789abcdef0123456789",
        source_revision: "0123456789abcdef0123456789abcdef",
        dependencies: &std::collections::BTreeSet::new(),
        lineage: None,
    };
    let value = json!({"subject":"confidential","tags":["one","two"]});
    let token = signer.issue(
        &scope,
        &Flow::new(Classification::Restricted),
        &value,
    )?;
    let verified = signer.verify(&token, "tenant_a", "event_1", &value)?;
    assert_eq!(verified.flow.classification, Classification::Restricted);
    assert_eq!(verified.target, target);
    assert!(
        signer
            .verify(&token, "tenant_b", "event_1", &value)
            .is_err()
    );
    assert!(
        signer
            .verify(&token, "tenant_a", "event_2", &value)
            .is_err()
    );
    assert!(
        signer
            .verify(
                &token,
                "tenant_a",
                "event_1",
                &json!({"subject":"public","tags":["one","two"]})
            )
            .is_err()
    );
    assert!(
        signer
            .verify(
                &token,
                "tenant_a",
                "event_1",
                &json!({"subject":"confidential","tags":["two","one"]})
            )
            .is_err()
    );
    assert!(
        ReceiptSigner::new(&[18; 32])?
            .verify(&token, "tenant_a", "event_1", &value)
            .is_err()
    );
    Ok(())
}

#[test]
fn provenance_is_deterministic_and_bounded() -> Result<()> {
    let signer = ReceiptSigner::new(&[17; 32])?;
    let target = ModuleVersion::new(
        "communication.mail".parse()?,
        Version::new(1, 0, 0),
    )
    .reference("Message".parse()?)
    .into();
    let scope = ReceiptScope {
        tenant: "tenant_a",
        target: &target,
        instance_id: "event_1",
        generation: "abcdef0123456789abcdef0123456789",
        source_revision: "0123456789abcdef0123456789abcdef",
        dependencies: &std::collections::BTreeSet::new(),
        lineage: None,
    };
    let first = signer.issue(
        &scope,
        &Flow::new(Classification::Public),
        &json!({"a":1,"b":2}),
    )?;
    let second = signer.issue(
        &scope,
        &Flow::new(Classification::Public),
        &json!({"b":2,"a":1}),
    )?;
    assert_eq!(first, second);
    let (payload, tag) = first
        .split_once('.')
        .ok_or_else(|| anyhow::anyhow!("Missing receipt separator"))?;
    let payload = URL_SAFE_NO_PAD.decode(payload)?;
    let tag = URL_SAFE_NO_PAD.decode(tag)?;
    assert_eq!(tag.len(), 32);
    assert!(
        hmac::verify(
            &hmac::Key::new(hmac::HMAC_SHA256, &[17; 32]),
            &payload,
            &tag,
        )
        .is_ok()
    );
    assert!(
        signer
            .issue(
                &scope,
                &Flow::new(Classification::Public),
                &json!({"body":"x".repeat(128*1024)})
            )
            .is_err()
    );
    assert!(
        signer
            .verify("not.a.receipt", "tenant_a", "event_1", &json!({}))
            .is_err()
    );
    assert!(ReceiptSigner::new(&[17; 8]).is_err());
    Ok(())
}

#[test]
fn stage_checkpoint_binds_exact_result_and_preserves_every_dependency()
-> Result<()> {
    use receipts::{StageCheckpointBinding, StageCheckpointEvidence};

    let signer = ReceiptSigner::new(&[17; 32])?;
    let command = CommandHandoff {
        block_id: "extract".into(),
        command_id: Uuid::from_u128(42),
        input_digest: None,
    };
    let origin = LineageOrigin {
        issuer: "issuer".into(),
        subject_id: "worker-user".into(),
        source_object_id: "raw:tenant_a/source".into(),
        source_revision: "original_etag".into(),
        source_marker: [1; 32],
        pipeline_id: "pipeline".into(),
        pipeline_revision_id: "rev1".into(),
        producer_block: None,
        pins: [("archive".into(), "abcdef0123456789abcdef0123456789".into())]
            .into(),
        handoff: Some(command.clone()),
    };
    let dependencies = [
        Dependency {
            ontology: "archive".into(),
            target: "archive::Document".into(),
            instance_id: "document_1".into(),
            operation: Operation::Read,
            revision: "document_revision".into(),
        },
        Dependency {
            ontology: "archive".into(),
            target: "archive::Document.content".into(),
            instance_id: "document_2".into(),
            operation: Operation::Read,
            revision: "document_revision_2".into(),
        },
    ]
    .into();
    let flow = Flow::new(Classification::Restricted);
    let result_hash = [5; 32];
    let command_proof_hash = [6; 32];
    let binding = StageCheckpointBinding {
        projection_publication_sha256: None,
        tenant: "tenant_a",
        source: &origin.source_object_id,
        pipeline: &origin.pipeline_id,
        revision: &origin.pipeline_revision_id,
        command: &command,
        command_proof_hash,
        result_hash,
        transfer_target: "archive::Document",
    };
    let token = signer.issue_stage_checkpoint(
        &binding,
        &StageCheckpointEvidence {
            origin: &origin,
            flow: &flow,
            dependencies: &dependencies,
        },
    )?;
    let (encoded, signature) = token
        .split_once('.')
        .ok_or_else(|| anyhow::anyhow!("missing signature"))?;
    let payload = URL_SAFE_NO_PAD.decode(encoded)?;
    let legacy: Value = serde_json::from_slice(&payload)?;
    assert_eq!(legacy.get("format"), Some(&json!(1)));
    assert!(legacy.get("projection_publication_sha256").is_none());
    let key = hmac::Key::new(hmac::HMAC_SHA256, &[17; 32]);
    let domain = hmac::sign(&key, b"galadril.gol.stage-checkpoint.v1");
    assert!(
        hmac::verify(
            &hmac::Key::new(hmac::HMAC_SHA256, domain.as_ref()),
            &payload,
            &URL_SAFE_NO_PAD.decode(signature)?
        )
        .is_ok()
    );
    check_typed_checkpoint_restart(&binding, &origin, &flow, &dependencies)?;
    let study = study_inputs(96)?;
    let large = signer.issue_stage_checkpoint(
        &binding,
        &StageCheckpointEvidence {
            origin: &origin,
            flow: &flow,
            dependencies: &study,
        },
    )?;
    assert!(
        signer
            .verify_stage_checkpoint(&large, &binding)?
            .dependencies ==
            study
    );
    let paged = ReceiptSigner::new(&[17; 32])?
        .with_pages(std::sync::Arc::new(Pages::default()));
    let study = study_inputs(160)?;
    check_typed_checkpoint_restart(&binding, &origin, &flow, &study)?;
    let detached = paged.issue_stage_checkpoint(
        &binding,
        &StageCheckpointEvidence {
            origin: &origin,
            flow: &flow,
            dependencies: &study,
        },
    )?;
    assert!(
        paged
            .verify_stage_checkpoint(&detached, &binding)?
            .dependencies ==
            study
    );
    assert!(detached.len() < 1024);
    assert!(
        paged
            .verify(&detached, binding.tenant, "study_1", &Value::Null)
            .is_err()
    );
    assert!(
        signer
            .verify(&large, binding.tenant, "study_1", &Value::Null)
            .is_err()
    );
    let checkpoint = signer.verify_stage_checkpoint(&token, &binding)?;
    assert!(checkpoint.dependencies == dependencies);
    assert_eq!(checkpoint.flow, flow);
    assert_eq!(checkpoint.origin, origin);
    assert!(
        signer
            .verify_lineage(
                &token,
                binding.tenant,
                binding.source,
                binding.pipeline,
                binding.revision
            )
            .is_err()
    );
    let other_command = CommandHandoff {
        command_id: Uuid::from_u128(12),
        ..command.clone()
    };
    let other_block = CommandHandoff {
        block_id: "sink".into(),
        command_id: command.command_id,
        input_digest: None,
    };
    for changed in [
        StageCheckpointBinding {
            tenant: "tenant_b",
            ..binding
        },
        StageCheckpointBinding {
            source: "raw:tenant_a/other",
            ..binding
        },
        StageCheckpointBinding {
            pipeline: "another-pipeline",
            ..binding
        },
        StageCheckpointBinding {
            revision: "rev2",
            ..binding
        },
        StageCheckpointBinding {
            command: &other_command,
            ..binding
        },
        StageCheckpointBinding {
            command: &other_block,
            ..binding
        },
        StageCheckpointBinding {
            command_proof_hash: [2; 32],
            ..binding
        },
        StageCheckpointBinding {
            result_hash: [3; 32],
            ..binding
        },
        StageCheckpointBinding {
            transfer_target: "archive::PrivateDocument",
            ..binding
        },
    ] {
        assert!(signer.verify_stage_checkpoint(&token, &changed).is_err());
    }
    assert!(
        ReceiptSigner::new(&[31; 32])?
            .verify_stage_checkpoint(&token, &binding)
            .is_err()
    );
    Ok(())
}

#[test]
fn broker_input_digest_is_required_for_exact_input_verification() -> Result<()>
{
    use receipts::CommandInputDigest;

    let signer = ReceiptSigner::new(&[17; 32])?;
    let tenant = "tenant_a";
    let source = "raw:tenant_a/source";
    let pipeline = "pipeline";
    let revision = "rev1";
    let block = "native";
    let command = Uuid::from_u128(42);
    let digest: CommandInputDigest = serde_json::from_value(
        json!({"version": 1, "sha256": "a5".repeat(32)}),
    )?;
    let different: CommandInputDigest = serde_json::from_value(
        json!({"version": 1, "sha256": "a6".repeat(32)}),
    )?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("ObservationState".parse()?)
            .into();
    let mut origin = LineageOrigin {
        issuer: "issuer".into(),
        subject_id: "reader".into(),
        source_object_id: source.into(),
        source_revision: "original_etag".into(),
        source_marker: [1; 32],
        pipeline_id: pipeline.into(),
        pipeline_revision_id: revision.into(),
        producer_block: None,
        pins: Default::default(),
        handoff: None,
    };
    for value in [None, Some(digest)] {
        origin.handoff = Some(CommandHandoff {
            block_id: block.into(),
            command_id: command,
            input_digest: value,
        });
        if value.is_none() {
            let handoff = origin
                .handoff
                .as_ref()
                .ok_or_else(|| anyhow::anyhow!("Missing broker handoff"))?;
            let legacy_wire =
                format!(r#"{{"blockId":"{block}","commandId":"{command}"}}"#);
            assert_eq!(serde_json::to_string(handoff)?, legacy_wire);
        }
        let token = signer.issue(
            &ReceiptScope {
                tenant,
                target: &target,
                instance_id: source,
                generation: "abcdef0123456789abcdef0123456789",
                source_revision: &origin.source_revision,
                dependencies: &Default::default(),
                lineage: Some(&origin),
            },
            &Flow::new(Classification::Restricted),
            &Value::Null,
        )?;
        let (encoded, _) = token
            .split_once('.')
            .ok_or_else(|| anyhow::anyhow!("Missing signed receipt bytes"))?;
        let bytes = URL_SAFE_NO_PAD.decode(encoded)?;
        let body: Value = serde_json::from_slice(&bytes)?;
        let persisted = body.pointer("/lineage/handoff/inputDigest");
        assert_eq!(persisted.is_some(), value.is_some());
        if let Some(persisted) = persisted {
            assert_eq!(
                persisted,
                &json!({"version":1,"sha256":"a5".repeat(32)})
            );
        }

        let verified = signer
            .verify_lineage(&token, tenant, source, pipeline, revision)?;
        verified.verify_command(block, command)?;
        assert_eq!(
            verified.verify_lookup_input(block, command, Some(digest))?,
            value.is_some()
        );
        assert_eq!(
            verified.verify_lookup_input(block, command, None).is_err(),
            value.is_some()
        );
        assert_eq!(
            verified
                .verify_lookup_input(block, command, Some(different))
                .is_err(),
            value.is_some()
        );
        assert!(
            verified
                .verify_lookup_input("wrong-step", command, Some(digest))
                .is_err()
        );
        assert!(
            verified
                .verify_lookup_input(block, Uuid::from_u128(43), Some(digest))
                .is_err()
        );
        assert!(
            signer
                .verify_lineage(&token, "tenant_b", source, pipeline, revision)
                .is_err()
        );
        assert!(
            signer
                .verify_lineage(
                    &token,
                    tenant,
                    "raw:tenant_a/other",
                    pipeline,
                    revision
                )
                .is_err()
        );
        assert!(
            signer
                .verify_lineage(&token, tenant, source, pipeline, "rev2")
                .is_err()
        );
    }
    Ok(())
}

#[test]
fn command_input_digest_accepts_only_the_canonical_versioned_sha256() {
    use receipts::CommandInputDigest;

    for invalid in [
        json!({"version":2, "sha256":"a5".repeat(32)}),
        json!({"version":1, "sha256":"A5".repeat(32)}),
        json!({"version":1, "sha256":"a5".repeat(31)}),
        json!({"version":1, "sha256":"ag".repeat(32)}),
        json!({"version":1, "sha256":"a5".repeat(32), "authority":"false"}),
        json!({"sha256":"a5".repeat(32)}),
    ] {
        assert!(
            serde_json::from_value::<CommandInputDigest>(invalid).is_err()
        );
    }
}

#[test]
fn native_baseline_preserves_context_under_an_isolated_exact_binding()
-> Result<()> {
    use receipts::{
        CommandInputDigest, NativeAuthorizationBinding, NativeCapability,
        StageCheckpointBinding, StageCheckpointEvidence,
    };

    let signer = ReceiptSigner::new(&[17; 32])?;
    let input_digest: CommandInputDigest = serde_json::from_value(
        json!({"version": 1, "sha256": "9f".repeat(32)}),
    )?;
    let command = CommandHandoff {
        block_id: "filter".into(),
        command_id: Uuid::from_u128(42),
        input_digest: Some(input_digest),
    };
    let origin = LineageOrigin {
        issuer: "issuer".into(),
        subject_id: "worker-user".into(),
        source_object_id: "raw:tenant_a/source".into(),
        source_revision: "original_etag".into(),
        source_marker: [1; 32],
        pipeline_id: "pipeline".into(),
        pipeline_revision_id: "rev1".into(),
        producer_block: None,
        pins: [("archive".into(), "abcdef0123456789abcdef0123456789".into())]
            .into(),
        handoff: Some(command.clone()),
    };
    let dependencies = [
        Dependency {
            ontology: "archive".into(),
            target: "archive::Document.content".into(),
            instance_id: "__schema".into(),
            revision: "archive_revision".into(),
            operation: Operation::Describe,
        },
        Dependency {
            ontology: "archive".into(),
            target: "archive::Document".into(),
            instance_id: "document_1".into(),
            revision: "document_revision".into(),
            operation: Operation::Read,
        },
    ]
    .into();
    let flow = Flow::new(Classification::Restricted);
    let binding = NativeAuthorizationBinding {
        tenant: "tenant_a",
        source: &origin.source_object_id,
        pipeline: &origin.pipeline_id,
        revision: &origin.pipeline_revision_id,
        command: &command,
        command_proof_hash: [6; 32],
        attempt: 0,
        capability: NativeCapability::Filter,
        transfer_target: "archive::Document",
    };
    let evidence = StageCheckpointEvidence {
        origin: &origin,
        flow: &flow,
        dependencies: &dependencies,
    };
    let token = signer.issue_native_authorization(&binding, &evidence)?;
    let study = study_inputs(96)?;
    let large = signer.issue_native_authorization(
        &binding,
        &StageCheckpointEvidence {
            origin: &origin,
            flow: &flow,
            dependencies: &study,
        },
    )?;
    assert!(
        signer
            .verify_native_authorization(&large, &binding)?
            .dependencies ==
            study
    );
    let paged = ReceiptSigner::new(&[17; 32])?
        .with_pages(std::sync::Arc::new(Pages::default()));
    let study = study_inputs(160)?;
    let detached = paged.issue_native_authorization(
        &binding,
        &StageCheckpointEvidence {
            origin: &origin,
            flow: &flow,
            dependencies: &study,
        },
    )?;
    assert!(
        paged
            .verify_native_authorization(&detached, &binding)?
            .dependencies ==
            study
    );
    assert!(detached.len() < 1024);
    assert!(
        paged
            .verify(&detached, binding.tenant, "study_1", &Value::Null)
            .is_err()
    );
    assert!(
        signer
            .verify(&large, binding.tenant, "study_1", &Value::Null)
            .is_err()
    );
    let verified = signer.verify_native_authorization(&token, &binding)?;
    assert_eq!(verified.origin, origin);
    assert_eq!(verified.flow, flow);
    assert!(verified.dependencies == dependencies);

    let other_input = CommandHandoff {
        input_digest: Some(serde_json::from_value(
            json!({"version": 1, "sha256": "3f".repeat(32)}),
        )?),
        ..command.clone()
    };
    let legacy = CommandHandoff {
        input_digest: None,
        ..command.clone()
    };
    let other_command = CommandHandoff {
        command_id: Uuid::from_u128(43),
        ..command.clone()
    };
    let other_block = CommandHandoff {
        block_id: "another-block".into(),
        ..command.clone()
    };
    for changed in [
        NativeAuthorizationBinding {
            tenant: "tenant_b",
            ..binding
        },
        NativeAuthorizationBinding {
            source: "raw:tenant_a/other",
            ..binding
        },
        NativeAuthorizationBinding {
            pipeline: "other-pipeline",
            ..binding
        },
        NativeAuthorizationBinding {
            revision: "rev2",
            ..binding
        },
        NativeAuthorizationBinding {
            command: &other_input,
            ..binding
        },
        NativeAuthorizationBinding {
            command: &legacy,
            ..binding
        },
        NativeAuthorizationBinding {
            command: &other_command,
            ..binding
        },
        NativeAuthorizationBinding {
            command: &other_block,
            ..binding
        },
        NativeAuthorizationBinding {
            command_proof_hash: [8; 32],
            ..binding
        },
        NativeAuthorizationBinding {
            attempt: 1,
            ..binding
        },
        NativeAuthorizationBinding {
            capability: NativeCapability::Forward,
            ..binding
        },
        NativeAuthorizationBinding {
            transfer_target: "archive::Another",
            ..binding
        },
    ] {
        assert!(
            signer
                .verify_native_authorization(&token, &changed)
                .is_err()
        );
    }
    let stage = StageCheckpointBinding {
        projection_publication_sha256: None,
        tenant: binding.tenant,
        source: binding.source,
        pipeline: binding.pipeline,
        revision: binding.revision,
        command: binding.command,
        command_proof_hash: binding.command_proof_hash,
        result_hash: [5; 32],
        transfer_target: binding.transfer_target,
    };
    assert!(signer.verify_stage_checkpoint(&token, &stage).is_err());
    let sealed = signer.issue_stage_checkpoint(&stage, &evidence)?;
    assert!(
        signer
            .verify_native_authorization(&sealed, &binding)
            .is_err()
    );
    assert!(
        signer
            .verify_lineage(
                &token,
                binding.tenant,
                binding.source,
                binding.pipeline,
                binding.revision,
            )
            .is_err()
    );
    Ok(())
}

#[test]
fn attachment_grant_authenticates_the_exact_receiver_input_and_audience()
-> Result<()> {
    use receipts::{AttachmentClaim, AttachmentGrant};

    let signer = ReceiptSigner::new(&[17; 32])?;
    let claim = AttachmentClaim {
        tenant_id: "tenant_a".into(),
        source_key: "tenant_a/raw/email/immutable-attachment".into(),
        sha256: "f".repeat(64),
        mime: "application/pdf".into(),
        request_id: "1234567890abcdef1234567890abcdef".into(),
        deadline_ms: 1796653318000,
    };
    let permit = Uuid::from_u128(42);
    let command = Uuid::from_u128(43);
    let token = signer.issue_attachment_grant(&AttachmentGrant::new(
        permit,
        command,
        claim.clone(),
    ))?;
    assert_eq!(signer.verify_attachment_grant(&token, &claim)?, permit);
    for changed in [
        AttachmentClaim {
            tenant_id: "tenant_b".into(),
            ..claim.clone()
        },
        AttachmentClaim {
            source_key: "tenant_a/raw/email/other".into(),
            ..claim.clone()
        },
        AttachmentClaim {
            sha256: "a".repeat(64),
            ..claim.clone()
        },
        AttachmentClaim {
            mime: "image/jpeg".into(),
            ..claim.clone()
        },
        AttachmentClaim {
            request_id: "2234567890abcdef1234567890abcdef".into(),
            ..claim.clone()
        },
        AttachmentClaim {
            deadline_ms: claim.deadline_ms + 1,
            ..claim.clone()
        },
    ] {
        assert!(signer.verify_attachment_grant(&token, &changed).is_err());
    }
    assert!(
        ReceiptSigner::new(&[18; 32])?
            .verify_attachment_grant(&token, &claim)
            .is_err()
    );
    assert!(
        signer
            .verify_lineage(
                &token,
                &claim.tenant_id,
                &claim.source_key,
                "pipeline",
                "revision"
            )
            .is_err()
    );
    Ok(())
}

#[test]
fn study_provenance_preserves_independent_observation_histories() -> Result<()>
{
    use sha2::{Digest, Sha256};

    let signer = ReceiptSigner::new(&[17; 32])?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("CausalRun".parse()?)
            .into();
    let dependencies = (0..160)
        .flat_map(|i| {
            let source = Sha256::digest(format!("observation-{i}"));
            ["input", "state"].into_iter().flat_map(move |role| {
                let local = Sha256::digest(format!("{role}-{i}"));
                (0..6).map(move |field| Dependency {
                    ontology: "e2e.lifecycle".into(),
                    target: format!(
                        "e2e.lifecycle::ObservationState.field_{field}"
                    ),
                    instance_id: format!("gol:{source:x}:{local:x}"),
                    revision: "a".repeat(64),
                    operation: Operation::Read,
                })
            })
        })
        .collect();
    let scope = ReceiptScope {
        tenant: "tenant_a",
        target: &target,
        instance_id: "study_1",
        generation: "abcdef0123456789abcdef0123456789",
        source_revision: "0123456789abcdef0123456789abcdef",
        dependencies: &dependencies,
        lineage: None,
    };
    let value = json!({"status":"success"});
    let flow = Flow::new(Classification::Restricted);
    let token = signer.issue(&scope, &flow, &value)?;
    assert!(token.len() <= 65536);
    assert_eq!(token, signer.issue(&scope, &flow, &value)?);
    let verified =
        signer.verify(&token, scope.tenant, scope.instance_id, &value)?;
    assert!(verified.dependencies == dependencies);
    assert!(
        signer
            .verify(&token, "other", scope.instance_id, &value)
            .is_err()
    );
    assert!(
        signer
            .verify(&token, scope.tenant, scope.instance_id, &json!({}))
            .is_err()
    );
    let (payload, tag) = token
        .split_once('.')
        .ok_or_else(|| anyhow::anyhow!("Missing signed payload"))?;
    let encoded = URL_SAFE_NO_PAD.decode(payload)?;
    let prefix = b"\0GOLZ\x01";
    assert!(encoded.starts_with(prefix));
    let mut broken = encoded.clone();
    broken.push(0);
    let modified = format!("{}.{tag}", URL_SAFE_NO_PAD.encode(&broken));
    assert!(
        signer
            .verify(&modified, scope.tenant, scope.instance_id, &value)
            .is_err()
    );
    let sign_fixture = |bytes: &[u8]| {
        let tag =
            hmac::sign(&hmac::Key::new(hmac::HMAC_SHA256, &[17; 32]), bytes);
        format!(
            "{}.{}",
            URL_SAFE_NO_PAD.encode(bytes),
            URL_SAFE_NO_PAD.encode(tag.as_ref())
        )
    };
    assert!(
        signer
            .verify(
                &sign_fixture(&broken),
                scope.tenant,
                scope.instance_id,
                &value
            )
            .is_err()
    );
    let mut truncated = encoded.clone();
    assert!(truncated.pop().is_some());
    assert!(
        signer
            .verify(
                &sign_fixture(&truncated),
                scope.tenant,
                scope.instance_id,
                &value
            )
            .is_err()
    );
    use std::io::Write as _;
    let mut encoder = flate2::write::ZlibEncoder::new(
        prefix.to_vec(),
        flate2::Compression::default(),
    );
    let mut decoder = flate2::read::ZlibDecoder::new(
        encoded
            .strip_prefix(prefix)
            .ok_or_else(|| anyhow::anyhow!("Missing marker"))?,
    );
    std::io::copy(&mut decoder, &mut encoder)?;
    encoder.write_all(&vec![b' '; 128 * 1024])?;
    let padded = sign_fixture(&encoder.finish()?);
    assert!(
        signer
            .verify(&padded, scope.tenant, scope.instance_id, &value)
            .is_err()
    );
    Ok(())
}

#[test]
fn repeated_fields_cannot_bypass_the_live_dependency_budget() -> Result<()> {
    let signer = ReceiptSigner::new(&[17; 32])?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("CausalRun".parse()?)
            .into();
    let dependencies = study_inputs(160)?;
    let issue = |deps: &std::collections::BTreeSet<Dependency>| {
        signer.issue(
            &ReceiptScope {
                tenant: "tenant_a",
                target: &target,
                instance_id: "study_1",
                generation: "abcdef0123456789abcdef0123456789",
                source_revision: "0123456789abcdef0123456789abcdef",
                dependencies: deps,
                lineage: None,
            },
            &Flow::new(Classification::Restricted),
            &json!({"status":"success"}),
        )
    };
    assert_eq!(dependencies.len(), 11360);
    assert!(issue(&dependencies).is_err());
    let mut over_limit = dependencies
        .into_iter()
        .take(4097)
        .collect::<std::collections::BTreeSet<_>>();
    assert!(issue(&over_limit).is_err());
    over_limit
        .pop_last()
        .ok_or_else(|| anyhow::anyhow!("Missing boundary"))?;
    assert_eq!(over_limit.len(), 4096);
    let token = issue(&over_limit)?;
    let verified = signer.verify(
        &token,
        "tenant_a",
        "study_1",
        &json!({"status":"success"}),
    )?;
    assert!(verified.dependencies == over_limit);
    Ok(())
}

fn study_inputs(
    rows: usize,
) -> Result<std::collections::BTreeSet<Dependency>> {
    use sha2::{Digest, Sha256};
    let mut dependencies = std::collections::BTreeSet::new();
    for i in 0..rows {
        let nonce = Uuid::from_slice(
            Sha256::digest(format!("nonce-{i}"))
                .get(..16)
                .ok_or_else(|| anyhow::anyhow!("Short hash"))?,
        )?;
        let raw = format!("raw:tenant_a/raw/default/{nonce}/sample-{i}.txt");
        let source = Sha256::digest(raw.as_bytes());
        let revision =
            format!("{:x}", Sha256::digest(format!("revision-{i}")));
        dependencies.insert(Dependency {
            ontology: String::new(),
            target: String::new(),
            instance_id: raw,
            revision: revision.clone(),
            operation: Operation::Read,
        });
        for (role, fields) in [
            ("Event", 4),
            ("Edge", 10),
            ("State", 34),
            ("Embedding", 14),
            ("Identity", 8),
        ] {
            let local = Sha256::digest(format!("{role}-{i}"));
            for field in 0..fields {
                dependencies.insert(Dependency {
                    ontology: "e2e.lifecycle".into(),
                    target: format!("e2e.lifecycle::{role}.field_{field}"),
                    instance_id: format!("gol:{source:x}:{local:x}"),
                    revision: revision.clone(),
                    operation: Operation::Read,
                });
            }
        }
    }
    Ok(dependencies)
}

#[test]
fn study_graph_preserves_exact_routes_across_revisions() -> Result<()> {
    let signer = ReceiptSigner::new(&[17; 32])?;
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("CausalRun".parse()?)
            .into();
    let origin = LineageOrigin {
        issuer: "gateway".into(),
        subject_id: "original_actor".into(),
        source_object_id: "raw:tenant_a/raw/default/nonce/example".into(),
        source_revision: "original_etag".into(),
        source_marker: [53; 32],
        pipeline_id: "causal_demo".into(),
        pipeline_revision_id: "published_revision".into(),
        producer_block: None,
        pins: Default::default(),
        handoff: None,
    };
    let value = json!({"status":"success"});
    let flow = Flow::new(Classification::Restricted);
    for rows in [57, 58, 80, 96, 160] {
        let dependencies = study_inputs(rows)?;
        assert_eq!(dependencies.len(), rows * 71);
        assert!(receipts::within_budget(&Default::default(), &dependencies));
        let scope = ReceiptScope {
            tenant: "tenant_a",
            target: &target,
            instance_id: "study_1",
            generation: "abcdef0123456789abcdef0123456789",
            source_revision: "original_etag",
            dependencies: &dependencies,
            lineage: Some(&origin),
        };
        let issued = signer.issue(&scope, &flow, &value);
        if rows == 160 {
            assert!(issued.is_err());
            continue;
        }
        let token = issued?;
        assert!(token.len() <= 65536);
        assert_eq!(token, signer.issue(&scope, &flow, &value)?);
        assert!(
            signer
                .verify(&token, "other", scope.instance_id, &value)
                .is_err()
        );
        let verified =
            signer.verify(&token, scope.tenant, scope.instance_id, &value)?;
        assert!(verified.dependencies == dependencies);
        assert!(verified.flow == flow);
    }
    Ok(())
}

#[test]
fn graph_decoder_rejects_bad_edges_and_amplification() -> Result<()> {
    // All bindings use different instances. A repeated route can amplify
    // both the number of checks and the bytes cloned per check.
    let mut strings =
        (0..256).map(|id| format!("id_{id}")).collect::<Vec<_>>();
    let graph = |strings: &[String], width: u16, count: u16| {
        json!({
            "strings": strings,
            "routes": [(0..width).collect::<Vec<_>>()],
            "bindings": (0..count).map(|id| ([0, id, 1], Operation::Read, 0)).collect::<Vec<_>>(),
        })
    };
    let template = graph(&strings, 64, 65);
    let decode = |wire: Value| {
        let mut envelope = json!({
            "format": 4,
            "tenant": "tenant_a",
            "target": galadril_ontology::Reference::from(
                ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1,0,0))
                    .reference("CausalRun".parse()?)),
            "instance_id": "study_1",
            "generation": "abcdef0123456789abcdef0123456789",
            "source_revision": "original_etag",
            "flow": Flow::new(Classification::Restricted),
            "value_sha256": vec![0_u8;32],
        });
        envelope
            .as_object_mut()
            .ok_or_else(|| anyhow::anyhow!("object"))?
            .insert("dependencies".into(), wire);
        serde_json::from_value::<receipts::LabelReceipt>(envelope)
            .map_err(anyhow::Error::from)
    };
    assert_eq!(decode(template.clone())?.dependencies.len(), 4160);
    for (pointer, replacement) in [
        ("/bindings/0/2", json!(1)),
        ("/bindings/0/0/1", json!(256)),
        ("/bindings/0/0/1", json!(1)),
        ("/routes/0/0", json!(256)),
        ("/routes/0", json!([])),
    ] {
        let mut broken = template.clone();
        *broken
            .pointer_mut(pointer)
            .ok_or_else(|| anyhow::anyhow!("Missing graph edge"))? =
            replacement;
        assert!(decode(broken).is_err());
    }
    assert!(decode(graph(&strings, 129, 128)).is_err());
    *strings
        .first_mut()
        .ok_or_else(|| anyhow::anyhow!("Missing string"))? = "a".repeat(2048);
    assert!(decode(graph(&strings, 64, 65)).is_err());
    Ok(())
}

#[derive(Default)]
struct Pages(std::sync::Mutex<std::collections::BTreeMap<[u8; 32], Vec<u8>>>);

impl receipts::EvidencePages for Pages {
    fn insert(
        &self,
        _tenant: &str,
        additions: &[([u8; 32], &[u8])],
    ) -> Result<()> {
        let mut pages = self.0.lock().map_err(|_| anyhow::anyhow!("lock"))?;
        for &(id, data) in additions {
            anyhow::ensure!(
                pages.entry(id).or_insert_with(|| data.to_vec()) == data
            );
        }
        Ok(())
    }

    fn insert_knowledge(
        &self,
        tenant: &str,
        pages: &[([u8; 32], &[u8])],
    ) -> Result<()> {
        self.insert(tenant, pages)
    }

    fn fetch(&self, _tenant: &str, id: [u8; 32]) -> Result<Vec<u8>> {
        self.0
            .lock()
            .map_err(|_| anyhow::anyhow!("lock"))?
            .get(&id)
            .cloned()
            .ok_or_else(|| anyhow::anyhow!("missing"))
    }
}

#[test]
fn knowledge_roots_require_durable_custody_and_cannot_replay_as_effects()
-> Result<()> {
    use std::sync::Arc;
    let key = [17; 32];
    let data = b"certified".to_vec();
    let signer = ReceiptSigner::new(&key)?;
    assert!(signer.seal_knowledge("a", data.clone()).is_err());
    let pages = Arc::new(Pages::default());
    let signer = signer.with_pages(Arc::clone(&pages) as _);
    let root = signer.seal_knowledge("a", data.clone())?;
    assert_eq!(signer.open_knowledge("a", &root)?, data);
    assert!(signer.open_knowledge("b", &root).is_err());
    let raw = String::from_utf8(URL_SAFE_NO_PAD.decode(&root)?)?;
    assert!(signer.verify(&raw, "a", "record", &json!(null)).is_err());
    assert!(
        ReceiptSigner::new(&[8; 32])?
            .with_pages(pages)
            .open_knowledge("a", &root)
            .is_err()
    );
    Ok(())
}

#[test]
fn detached_receipt_replays_every_dependency_and_denies_loss() -> Result<()> {
    use std::sync::Arc;
    let pages = Arc::new(Pages::default());
    let signer =
        ReceiptSigner::new(&[17; 32])?.with_pages(Arc::clone(&pages) as _);
    assert!(signer.detached());
    let target =
        ModuleVersion::new("e2e.lifecycle".parse()?, Version::new(1, 0, 0))
            .reference("CausalRun".parse()?)
            .into();
    let origin = LineageOrigin {
        issuer: "gateway".into(),
        subject_id: "original_actor".into(),
        source_object_id: "raw:tenant_a/raw/default/nonce/example".into(),
        source_revision: "original_etag".into(),
        source_marker: [53; 32],
        pipeline_id: "causal_demo".into(),
        pipeline_revision_id: "published_revision".into(),
        producer_block: None,
        pins: Default::default(),
        handoff: None,
    };
    let value = json!({"status":"success"});
    let flow = Flow::new(Classification::Restricted);
    for size in [4095, 4096, 4097, 8192, 11360, 16384, 16385] {
        let dependencies = if size == 11360 {
            study_inputs(160)?
        } else {
            (0..size)
                .map(|id: u32| Dependency {
                    ontology: "e2e.lifecycle".into(),
                    target: "e2e.lifecycle::CausalRun".into(),
                    instance_id: format!("input_{id}"),
                    revision: format!(
                        "{:x}",
                        <sha2::Sha256 as sha2::Digest>::digest(
                            id.to_be_bytes()
                        )
                    ),
                    operation: Operation::Read,
                })
                .collect()
        };
        let scope = ReceiptScope {
            tenant: "tenant_a",
            target: &target,
            instance_id: "study_1",
            generation: "abcdef0123456789abcdef0123456789",
            source_revision: "original_etag",
            dependencies: &dependencies,
            lineage: Some(&origin),
        };
        if size == 16384 {
            let original =
                pages.0.lock().map_err(|_| anyhow::anyhow!("lock"))?.len();
            let mut batch = signer.batch();
            let mut refused = false;
            for _ in 0..64 {
                if batch.prepare(&scope, &flow, &value).is_err() {
                    refused = true;
                    break;
                }
            }
            assert!(refused);
            assert_eq!(
                original,
                pages.0.lock().map_err(|_| anyhow::anyhow!("lock"))?.len()
            );
        }
        let start = std::time::Instant::now();
        let issued = signer.issue(&scope, &flow, &value);
        let issue = start.elapsed();
        if size > 16384 {
            assert!(issued.is_err());
            continue;
        }
        let token = issued?;
        assert!(token.len() <= 65536);
        let restarted =
            ReceiptSigner::new(&[17; 32])?.with_pages(Arc::clone(&pages) as _);
        let start = std::time::Instant::now();
        let restored = restarted.verify(
            &token,
            scope.tenant,
            scope.instance_id,
            &value,
        )?;
        let replay = start.elapsed();
        if size == 16384 {
            let mut budget = receipts::ReadBudget::default();
            let mut refused = false;
            for _ in 0..64 {
                if restarted
                    .verify_in_batch(
                        &token,
                        scope.tenant,
                        scope.instance_id,
                        &value,
                        &mut budget,
                    )
                    .is_err()
                {
                    refused = true;
                    break;
                }
            }
            assert!(refused);
            assert!(
                restarted
                    .verify(&token, scope.tenant, scope.instance_id, &value)
                    .is_ok()
            );
        }
        assert!(restored.dependencies == dependencies);
        assert!(restored.flow == flow);
        assert!(
            restarted
                .verify(&token, "tenant_b", scope.instance_id, &value)
                .is_err()
        );
        assert!(
            ReceiptSigner::new(&[18; 32])?
                .with_pages(Arc::clone(&pages) as _)
                .verify(&token, scope.tenant, scope.instance_id, &value)
                .is_err()
        );
        let bytes: usize = pages
            .0
            .lock()
            .map_err(|_| anyhow::anyhow!("lock"))?
            .values()
            .map(Vec::len)
            .sum();
        eprintln!(
            "rows={size} token={} pages={bytes} issue={issue:?} replay={replay:?}",
            token.len()
        );
        assert!(bytes > 65536);
        pages.0.lock().map_err(|_| anyhow::anyhow!("lock"))?.clear();
        assert!(
            restarted
                .verify(&token, scope.tenant, scope.instance_id, &value)
                .is_err()
        );
    }
    Ok(())
}

/// Keep revision, command, target, result and key fixed across the restart.
/// The only changed input is the compiled publication byte identity.
fn check_typed_checkpoint_restart(
    legacy: &receipts::StageCheckpointBinding<'_>,
    origin: &LineageOrigin,
    flow: &Flow,
    dependencies: &std::collections::BTreeSet<Dependency>,
) -> Result<()> {
    use std::sync::Arc;

    use receipts::{StageCheckpointBinding, StageCheckpointEvidence};

    let pages = Arc::new(Pages::default());
    let restart = || -> Result<ReceiptSigner> {
        Ok(ReceiptSigner::new(&[17; 32])?.with_pages(Arc::clone(&pages) as _))
    };
    let evidence = StageCheckpointEvidence {
        origin,
        flow,
        dependencies,
    };
    let sha = "a".repeat(64);
    let next = "b".repeat(64);
    let typed = StageCheckpointBinding {
        projection_publication_sha256: Some(&sha),
        ..*legacy
    };
    let changed = StageCheckpointBinding {
        projection_publication_sha256: Some(&next),
        ..typed
    };
    let issuer = restart()?;
    let old = issuer.issue_stage_checkpoint(legacy, &evidence)?;
    let token = issuer.issue_stage_checkpoint(&typed, &evidence)?;
    let reader = restart()?;
    assert!(reader.verify_stage_checkpoint(&old, legacy).is_ok());
    assert!(reader.verify_stage_checkpoint(&old, &typed).is_err());
    assert!(reader.verify_stage_checkpoint(&token, legacy).is_err());
    assert!(reader.verify_stage_checkpoint(&token, &changed).is_err());
    assert!(
        reader.verify_stage_checkpoint(&token, &typed)?.dependencies ==
            *dependencies
    );
    assert!(
        issuer
            .issue_stage_checkpoint(
                &StageCheckpointBinding {
                    projection_publication_sha256: Some("bad"),
                    ..typed
                },
                &evidence
            )
            .is_err()
    );
    Ok(())
}
