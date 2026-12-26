//! Tests authority requests, signed handoffs and release permit completion.

use std::collections::VecDeque;
use std::sync::Mutex;

use serde::de::DeserializeOwned;
use serde_json::{Value, json};

use super::*;
use crate::authorization::*;
use crate::gateway::Rpc;
use crate::worker_service::BrokerFailure;

type Exchange = (Rpc, Value, Result<Value, GolError>);

struct Script {
    calls: Mutex<VecDeque<Exchange>>,
}

impl Script {
    fn new<const N: usize>(calls: [Exchange; N]) -> Self {
        Self {
            calls: Mutex::new(VecDeque::from(calls)),
        }
    }

    fn remaining(&self) -> Result<usize, GolError> {
        self.calls
            .lock()
            .map(|calls| calls.len())
            .map_err(|_| GolError::Unavailable)
    }
}

impl AuthorizationPort for Script {
    async fn open_admission(
        &self,
        evidence: &OpenBody<'_>,
    ) -> Result<Lease, GolError> {
        self.request(Rpc::Open, evidence).await
    }

    async fn resume_lineage(
        &self,
        evidence: &ResumeBody<'_>,
    ) -> Result<ResumedAdmission, GolError> {
        self.request(Rpc::Resume, evidence).await
    }

    async fn begin_transfer(
        &self,
        evidence: &Begin<'_>,
    ) -> Result<PermitResponse, GolError> {
        self.request(Rpc::Begin, evidence).await
    }

    async fn begin_attested_transfer(
        &self,
        evidence: &Begin<'_>,
    ) -> Result<PermitResponse, GolError> {
        self.request(Rpc::BeginAttested, evidence).await
    }

    async fn finish_transfer(
        &self,
        evidence: &Finish<'_>,
    ) -> Result<Completed, GolError> {
        self.request(Rpc::Finish, evidence).await
    }

    async fn authorize_lookup(
        &self,
        evidence: &LookupBody<'_>,
    ) -> Result<LookupResponse, GolError> {
        self.request(Rpc::CheckpointLookup, evidence).await
    }

    async fn issue_checkpoint(
        &self,
        evidence: &IssueBody<'_>,
    ) -> Result<IssueResponse, GolError> {
        self.request(Rpc::CheckpointIssue, evidence).await
    }

    async fn restore_checkpoint(
        &self,
        evidence: &RestoreBody<'_>,
    ) -> Result<ResumedAdmission, GolError> {
        self.request(Rpc::CheckpointRestore, evidence).await
    }

    async fn seal_native_recovery(
        &self,
        evidence: &NativeSealBody<'_>,
    ) -> Result<IssueResponse, GolError> {
        self.request(Rpc::CheckpointSealNative, evidence).await
    }
}

impl Script {
    async fn request<P: Serialize + Sync, R: DeserializeOwned>(
        &self,
        rpc: Rpc,
        payload: &P,
    ) -> Result<R, GolError> {
        let (expected, fields, response) = self
            .calls
            .lock()
            .map_err(|_| GolError::Unavailable)?
            .pop_front()
            .ok_or(GolError::Unavailable)?;
        assert_eq!(rpc, expected);
        let wire =
            serde_json::to_value(payload).map_err(|_| GolError::Invalid)?;
        if let Some(fields) = fields.as_object() {
            for (name, value) in fields {
                assert_eq!(wire.get(name), Some(value));
            }
        }
        assert_eq!(
            wire.get("projectionPublicationSha256"),
            fields.get("projectionPublicationSha256")
        );
        if rpc == Rpc::Resume {
            assert_eq!(wire.get("metadataTarget"), None);
            assert_eq!(wire.get("admission"), None);
        }
        serde_json::from_value(response?).map_err(|_| GolError::Unavailable)
    }
}

const ADMISSION: &str = "0123456789abcdef0123456789abcdef";
const AUTH: CommandAdmission<'_> = CommandAdmission::Admission(ADMISSION);

fn scope(block: &str, path: &str) -> Result<GolTransferScope, GolError> {
    GolTransferScope::new(
        "tenant",
        "pipeline",
        "revision",
        block,
        path,
        "archive::Document",
    )
}

fn source() -> Result<GolTransferScope, GolError> {
    scope("extract", "s3://raw/tenant/unicode%2Fname/../value")
}

fn lease(tenant: &str) -> Value {
    json!({
        "contextId": "context",
        "generationId": "generation",
        "tenantId": tenant,
        "symbols": [{"key":"archive::Document", "kind":"entity"}]
    })
}

fn open() -> Exchange {
    (
        Rpc::Open,
        json!({
            "tenantId": "tenant",
            "pipelineId": "pipeline",
            "pipelineRevisionId": "revision",
            "blockId": "extract",
            "sourceObjectId": "raw:tenant/unicode%2Fname/../value",
            "admission": ADMISSION,
            "metadataTarget": "archive::Document"
        }),
        Ok(lease("tenant")),
    )
}

fn begin(command_id: Uuid, receipt: &Value) -> Exchange {
    (
        Rpc::Begin,
        json!({
            "contextId": "context",
            "generationId": "generation",
            "effects": [{
                "operation":"transfer", "target":"archive::Document",
                "destination":"kafka", "purpose":"pipeline_dispatch",
                "handoff":{"blockId":"sink", "commandId": command_id}
            }]
        }),
        Ok(json!({"allowed":true, "permit":"permit", "receipts":receipt})),
    )
}

fn finish(succeeded: bool) -> Exchange {
    (
        Rpc::Finish,
        json!({
            "contextId": "context",
            "generationId": "generation",
            "completion": "permit",
            "succeeded": succeeded
        }),
        Ok(json!({"allowed":true, "permit":null, "receipts":[]})),
    )
}

#[test]
fn rejects_cross_tenant_uri_and_preserves_exact_source_key()
-> Result<(), GolError> {
    for suspect in [
        "s3://raw/another/object",
        "s3://raw@other/tenant/object",
        "s3://raw/tenant/object#fragment",
        "s3://raw/tenant/object?query",
    ] {
        assert!(scope("extract", suspect).is_err());
    }
    assert_eq!(
        source()?.resource.source_object_id.as_ref(),
        "raw:tenant/unicode%2Fname/../value"
    );
    Ok(())
}

#[tokio::test]
async fn signed_lineage_is_resumed_then_opened_before_claim()
-> Result<(), GolError> {
    let command_id = Uuid::from_u128(42);
    let gateway = Script::new([
        (
            Rpc::Resume,
            json!({
                "commandId": command_id, "lineage": "signed-proof",
                "pipelineRevisionId": "revision"
            }),
            Ok(json!({"admission":ADMISSION})),
        ),
        open(),
    ]);
    authorize(
        &gateway,
        source()?,
        CommandAdmission::Lineage {
            proof: "signed-proof",
            command_id,
        },
    )
    .await?;
    assert_eq!(gateway.remaining()?, 0);
    Ok(())
}

#[tokio::test]
async fn a_lease_for_a_different_tenant_never_admits_claim()
-> Result<(), GolError> {
    let gateway = Script::new([(Rpc::Open, json!({}), Ok(lease("another")))]);
    assert!(matches!(
        authorize(&gateway, source()?, AUTH).await,
        Err(GolError::Denied)
    ));
    Ok(())
}

#[tokio::test]
async fn broker_send_occurs_between_fresh_permit_and_completion()
-> Result<(), GolError> {
    let command_id = Uuid::from_u128(42);
    let gateway = Script::new([
        open(),
        open(),
        begin(command_id, &json!(["signed-handoff"])),
        finish(true),
    ]);
    let command = authorize(&gateway, source()?, AUTH).await?;
    let sink = scope("sink", "s3://raw/tenant/unicode%2Fname/../value")?;
    let script = &gateway;
    let value = publish(
        &gateway,
        &command,
        Some(GolHandoff::new(&sink, command_id)),
        |proof| async move {
            let remaining =
                script.remaining().map_err(|_| BrokerFailure::Rejected)?;
            assert_eq!(remaining, 1);
            assert_eq!(
                proof.as_ref().map(GolLineage::as_str),
                Some("signed-handoff")
            );
            Ok::<_, BrokerFailure>(42)
        },
    )
    .await;

    assert_eq!(value.ok(), Some(42));
    assert_eq!(gateway.remaining()?, 0);
    Ok(())
}

#[tokio::test]
async fn missing_signed_handoff_finishes_failed_without_touching_broker()
-> Result<(), GolError> {
    let command_id = Uuid::from_u128(42);
    let gateway = Script::new([
        open(),
        open(),
        begin(command_id, &json!([null])),
        finish(false),
    ]);
    let command = authorize(&gateway, source()?, AUTH).await?;
    let sink = scope("sink", "s3://raw/tenant/unicode%2Fname/../value")?;
    let result = publish(
        &gateway,
        &command,
        Some(GolHandoff::new(&sink, command_id)),
        |_| async { Err::<(), _>(BrokerFailure::Rejected) },
    )
    .await;

    assert!(matches!(
        result,
        Err(GolPublishError::Authorization(GolError::Denied))
    ));
    assert_eq!(gateway.remaining()?, 0);
    Ok(())
}

#[tokio::test]
async fn execution_requirements_follow_published_selectors_and_kinds()
-> Result<(), GolError> {
    let contract = GolExecutionContract::from_parameters(
        json!({
            "gol_required_symbols":["archive::State"],
            "gol_state_symbol_key":"archive::State",
            "gol_transfer_symbol_key":"archive::Document",
            "gol_allowed_kinds":["entity", "attribute"]
        })
        .as_object()
        .ok_or(GolError::Invalid)?,
    )?;
    let projection = |kind: &str| {
        json!({
            "contextId": "context",
            "generationId": "generation",
            "tenantId": "tenant",
            "symbols": [
                {"key": "archive::State", "kind": kind},
                {"key": "archive::Document", "kind": "entity"}
            ]
        })
    };
    let requests = Script::new([
        open(),
        (Rpc::Open, json!({}), Ok(projection("attribute"))),
        (Rpc::Open, json!({}), Ok(projection("action"))),
        (Rpc::Open, json!({}), Ok(lease("tenant"))),
    ]);
    let command = authorize(&requests, source()?, AUTH).await?;
    authorize_execution(&requests, &command, &contract).await?;
    for _ in 0..2 {
        assert!(matches!(
            authorize_execution(&requests, &command, &contract).await,
            Err(GolError::Denied)
        ));
    }
    assert_eq!(requests.remaining()?, 0);
    Ok(())
}

#[tokio::test]
async fn revoked_replayed_command_cannot_publish() -> Result<(), GolError> {
    let gateway =
        Script::new([open(), (Rpc::Open, json!({}), Err(GolError::Denied))]);
    let command = authorize(&gateway, source()?, AUTH).await?;
    let result = publish(&gateway, &command, None, |_| async {
        Err::<(), _>(BrokerFailure::Rejected)
    })
    .await;
    assert!(matches!(
        result,
        Err(GolPublishError::Authorization(GolError::Denied))
    ));
    assert_eq!(gateway.remaining()?, 0);
    Ok(())
}

#[tokio::test]
async fn delivery_ack_and_completion_failure_remain_distinct()
-> Result<(), GolError> {
    let command_id = Uuid::from_u128(42);
    let gateway = Script::new([
        open(),
        open(),
        begin(command_id, &json!(["signed-handoff"])),
        (
            Rpc::Finish,
            json!({"succeeded":true}),
            Err(GolError::Unavailable),
        ),
    ]);
    let command = authorize(&gateway, source()?, AUTH).await?;
    let sink = scope("sink", "s3://raw/tenant/unicode%2Fname/../value")?;
    let result = publish(
        &gateway,
        &command,
        Some(GolHandoff::new(&sink, command_id)),
        |_| async { Ok::<_, BrokerFailure>(42) },
    )
    .await;
    assert!(matches!(
        result,
        Err(GolPublishError::Completion(GolError::Unavailable))
    ));
    assert_eq!(gateway.remaining()?, 0);
    Ok(())
}

#[tokio::test]
async fn unconfirmed_delivery_cancellation_leaves_the_host_permit_held()
-> Result<(), GolError> {
    let command_id = Uuid::from_u128(42);
    let gateway = Script::new([
        open(),
        open(),
        begin(command_id, &json!(["signed-handoff"])),
    ]);
    let command = authorize(&gateway, source()?, AUTH).await?;
    let sink = scope("sink", "s3://raw/tenant/unicode%2Fname/../value")?;
    let (sending, started) = tokio::sync::oneshot::channel();
    {
        let operation = publish(
            &gateway,
            &command,
            Some(GolHandoff::new(&sink, command_id)),
            |_| async {
                sending.send(()).map_err(|_| BrokerFailure::Rejected)?;
                std::future::pending::<Result<(), BrokerFailure>>().await
            },
        );
        tokio::pin!(operation);
        tokio::select! {
            _ = &mut operation => return Err(GolError::Invalid),
            result = started => result.map_err(|_| GolError::Unavailable)?,
        }
    }
    assert_eq!(gateway.remaining()?, 0);
    Ok(())
}

#[tokio::test]
async fn restored_checkpoint_authorizes_release_only()
-> Result<(), Box<dyn std::error::Error>> {
    use sha2::{Digest, Sha256};

    let id = Uuid::from_u128(42);
    let command = CheckpointCommand::new(id, "signed-proof")?;
    let result_hash = [7_u8; 32];
    let proof_hash: [u8; 32] = Sha256::digest("signed-proof").into();
    let gateway = Script::new([(
        Rpc::CheckpointRestore,
        json!({
            "checkpointAction": "restore",
            "tenantId": "tenant",
            "pipelineId": "pipeline",
            "pipelineRevisionId": "revision",
            "blockId": "extract",
            "sourceObjectId": "raw:tenant/unicode%2Fname/../value",
            "commandId": id,
            "resultHash": result_hash,
            "commandProofHash": proof_hash,
            "checkpoint": "saved-checkpoint",
            "transferTarget": "archive::Document"
        }),
        Ok(json!({"admission": ADMISSION})),
    )]);
    let restored = checkpoint::restore(
        &gateway,
        source()?,
        command,
        result_hash,
        "saved-checkpoint",
    )
    .await?;
    let contract =
        GolExecutionContract::from_parameters(&serde_json::Map::new())?;
    assert_eq!(
        authorize_execution(&gateway, &restored, &contract).await,
        Err(GolError::Denied)
    );
    assert_eq!(gateway.remaining()?, 0);
    Ok(())
}

#[tokio::test]
async fn native_completion_stops_on_a_gateway_scope_denial()
-> Result<(), GolError> {
    let source = source()?;
    let admission = Admission::parse(ADMISSION)?;
    let calculation = Calculation {
        resource: &source.resource,
        admission: &admission,
        context_id: "context",
        generation_id: "generation",
    };
    let (rpc, expected, _) = finish(true);
    let gateway =
        Script::new([(rpc, expected, Err(GolError::Denied)), finish(true)]);

    assert!(matches!(
        recover_native_completion(
            &gateway,
            &calculation,
            TransferPermit("permit")
        )
        .await,
        Err(GolError::Denied)
    ));
    assert_eq!(gateway.remaining()?, 1);

    Ok(())
}

#[tokio::test]
async fn delivery_locator_is_exchanged_for_a_fresh_local_admission()
-> Result<(), GolError> {
    let fresh = "1123456789abcdef0123456789abcdef";
    let mut response = lease("tenant");
    response
        .as_object_mut()
        .ok_or(GolError::Invalid)?
        .insert("deliveryAdmission".into(), json!(fresh));
    let gateway = Script::new([(
        Rpc::Open,
        json!({"admission": ADMISSION}),
        Ok(response),
    )]);
    let command = authorize(&gateway, source()?, AUTH).await?;
    assert_eq!(command.admission.0.as_ref(), fresh);
    Ok(())
}

#[tokio::test]
async fn only_an_explicit_retirement_settles_a_revoked_delivery()
-> Result<(), GolError> {
    let gateway = Script::new([(
        Rpc::Open,
        json!({}),
        Ok(json!({"deliveryRetired": true})),
    )]);
    assert!(matches!(
        authorize(&gateway, source()?, AUTH).await,
        Err(GolError::DeliveryRetired)
    ));
    Ok(())
}

#[tokio::test]
async fn typed_lookup_open_and_restore_use_the_exact_publication_bytes()
-> Result<(), Box<dyn std::error::Error>> {
    use crate::publication::{Publication, PublicationId};

    let wire = serde_json::to_vec(&json!({
        "name":"fixture",
        "sources":[{"id":"source","topic":"raw","schema_path":"raw.avsc"}],
        "pipeline":[{"step":"count","type":"algorithm","input_from":["source"],
        "capability_id":"signalprobe.algorithm.count","capability_version":"7.2.1",
        "capability_binding":{"artifact_sha256":"a".repeat(64),"projection_version":2,
        "gol_projection_sha256":"b".repeat(64),"input_path":"data","output_key":"count"}}]
    }))?;
    let publication = Publication::from_runtime_definition(
        PublicationId::new(
            "tenant",
            "fixture",
            "0123456789abcdef0123456789abcdef",
        )?,
        &wire,
    )?;
    let step = publication.step("count").ok_or("missing route")?;
    let scope = || {
        GolTransferScope::for_step(
            &publication,
            step,
            "s3://raw/tenant/file",
            "archive::Document",
        )
    };
    let expected =
        json!({"projectionPublicationSha256":publication.definition_sha256()});
    let gateway = Script::new([
        (
            Rpc::CheckpointLookup,
            expected.clone(),
            Ok(json!({"allowed":true})),
        ),
        (Rpc::Open, expected.clone(), Ok(lease("tenant"))),
        (
            Rpc::CheckpointRestore,
            expected,
            Ok(json!({"admission":ADMISSION})),
        ),
    ]);
    let command = CheckpointCommand::new(Uuid::from_u128(42), "signed-proof")?;
    assert!(
        checkpoint::lookup(&gateway, &scope()?, command, None)
            .await?
            .is_none()
    );
    authorize(&gateway, scope()?, AUTH).await?;
    checkpoint::restore(
        &gateway,
        scope()?,
        command,
        [7; 32],
        "saved-checkpoint",
    )
    .await?;
    assert_eq!(gateway.remaining()?, 0);
    Ok(())
}
