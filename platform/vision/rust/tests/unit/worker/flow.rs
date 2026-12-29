//! Tests worker execution, fenced recovery and ordered publication.

use std::error::Error;
use std::io;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Mutex, MutexGuard};

use chrono::Utc;
use serde_json::json;
use tokio::io::{AsyncBufReadExt, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::oneshot;
use vision_orchestration::model::Requirements;
use vision_orchestration::runtime::{WorkerInvocation, WorkerReply};

use super::*;
use crate::execution_repository::IdentityResolution;
use crate::gateway::GatewayGolClient;
use crate::ledger::{
    NativeAuthorization, NativeRecoveryCandidate, PreparedNativeRecovery,
    PreparedNativeResult, VerifiedNativeInput,
};
use crate::worker_service::tests::{
    command, observation, published_catalogue,
};
use crate::{ResultCheckpoint, StagingAdmission};

#[path = "kafka_flow.rs"]
mod kafka;

const RESTORED_ADMISSION: &str = "fedcba9876543210fedcba9876543210";
const CHECKPOINT: &str = "signed-checkpoint";
const BASELINE: &str = "signed-native-authorization";
const TEST_ADMISSION: &str = "0123456789abcdef0123456789abcdef";
const RESTARTED_ADMISSION: &str = "abababababababababababababababab";
type TestError = Box<dyn Error + Send + Sync>;

#[derive(Clone, Copy, Default, PartialEq, Eq)]
enum IdentityScenario {
    Replay,
    #[default]
    LostReply,
    Busy,
    SettlementDenied,
}

fn failed_resolution(code: ErrorCode) -> WorkerReply {
    Map::from_iter([
        ("type".to_owned(), json!("failed")),
        (
            "failure".to_owned(),
            json!({
                "code": code.as_str(),
                "phase": VisionPhase::Handler.as_str(),
                "occurrence_id": Uuid::new_v4(),
            }),
        ),
    ])
    .into()
}

#[derive(Default)]
struct State {
    permit: bool,
    execution_opens: usize,
    completed: Option<(String, String)>,
    parent: Option<(String, Option<String>)>,
    issued: Option<[u8; 32]>,
    prepared: Option<(String, String)>,
    native_input: Option<Vec<u8>>,
    native_authorization: Option<String>,
    native_permit: bool,
    native_completion: Option<Value>,
    renewals_after_native_ack: usize,
    token: Option<Uuid>,
    sink_effect_committed: bool,
    effect_result: Option<Map<String, Value>>,
    identity_output: Option<Map<String, Value>>,
    identity_deferred: bool,
    causal_failed: bool,
    discovery: Option<Value>,
    published: Vec<WorkerDestination>,
    calls: Vec<&'static str>,
}

#[derive(Clone, Copy, Default, PartialEq, Eq)]
enum CausalReceiptTiming {
    BeforeDispatch,
    BeforeReplyLoss,
    #[default]
    Absent,
}

impl State {
    fn record_causal_failure(&mut self) {
        self.sink_effect_committed = true;
        self.effect_result = Some(Map::from_iter([
            ("status".to_owned(), json!("failed")),
            ("cache_key".to_owned(), json!("a".repeat(64))),
        ]));
    }
}

#[derive(Default)]
struct Fixture {
    typed_io: Option<(i64, i64)>,
    causal_receipt: CausalReceiptTiming,
    state: Mutex<State>,
    reject_result: AtomicBool,
    unavailable_result_permit: AtomicBool,
    result_delivery_unconfirmed: AtomicBool,
    reject_lookup: AtomicBool,
    revoke_transfer_symbol: AtomicBool,
    explicit_unverified_input: AtomicBool,
    reject_scheduled: AtomicBool,
    lose_issue: AtomicBool,
    lose_native_confirmation: AtomicBool,
    unavailable_native_completions: AtomicUsize,
    native_delivery_unconfirmed: AtomicBool,
    busy_native_claim: AtomicBool,
    gateway_restarted: AtomicBool,
    attested_input: Mutex<Option<Value>>,
    identity_scenario: IdentityScenario,
    hold_queued_execution: AtomicBool,
    runtime_queued: AtomicBool,
    runtime_dropped: AtomicBool,
}

impl Fixture {
    fn drop_native_completion_reply(&self) -> bool {
        self.unavailable_native_completions
            .fetch_update(Ordering::Relaxed, Ordering::Relaxed, |count| {
                count.checked_sub(1)
            })
            .is_ok()
    }

    fn state(&self) -> Result<MutexGuard<'_, State>, LedgerError> {
        self.state.lock().map_err(|_| LedgerError::Storage)
    }

    fn gateway_response(&self, request: &Value) -> Result<Value, LedgerError> {
        let mut state = self.state()?;
        let action = request.get("checkpointAction").and_then(Value::as_str);
        match action {
            Some("authorize_lookup") => {
                assert_eq!(
                    request.get("lineage"),
                    Some(&json!("server-proof"))
                );
                assert!(request.get("admission").is_none());
                state.calls.push("authorize_lookup");
                if let Some(expected) = &*self
                    .attested_input
                    .lock()
                    .map_err(|_| LedgerError::Storage)?
                {
                    let verified = !self.reject_lookup.load(Ordering::Relaxed) &&
                        request.get("inputDigest") == Some(expected);
                    return Ok(
                        json!({"allowed": verified, "inputVerified": verified}),
                    );
                }
                if self.explicit_unverified_input.load(Ordering::Relaxed) {
                    return Ok(
                        json!({"allowed": true, "inputVerified": false}),
                    );
                }
                return Ok(
                    json!({"allowed": !self.reject_lookup.load(Ordering::Relaxed)}),
                );
            },
            Some("issue") => {
                assert_eq!(
                    request.get("admission"),
                    Some(&json!(if self
                        .gateway_restarted
                        .load(Ordering::Relaxed)
                    {
                        RESTARTED_ADMISSION
                    } else {
                        TEST_ADMISSION
                    }))
                );
                assert_eq!(request.get("contextId"), Some(&json!("context")));
                assert_eq!(
                    request.get("transferTarget"),
                    Some(&json!("mail::Document"))
                );
                let digest: [u8; 32] = serde_json::from_value(
                    request
                        .get("resultHash")
                        .cloned()
                        .ok_or(LedgerError::InvalidState)?,
                )
                .map_err(|_| LedgerError::InvalidState)?;
                if let Some(issued) = state.issued {
                    assert_eq!(issued, digest);
                }
                state.issued = Some(digest);
                state.calls.push("issue");
                if self.lose_issue.swap(false, Ordering::Relaxed) {
                    return Ok(json!({}));
                }
                return Ok(json!({"checkpoint": CHECKPOINT}));
            },
            Some("seal_native_recovery") => {
                assert!(request.get("admission").is_none());
                assert!(request.get("contextId").is_none());
                assert_eq!(request.get("attempt"), Some(&json!(0)));
                assert_eq!(request.get("capability"), Some(&json!("forward")));
                assert_eq!(
                    request.get("nativeAuthorization"),
                    Some(&json!(BASELINE))
                );
                assert_eq!(
                    request.get("transferTarget"),
                    Some(&json!("mail::Document"))
                );
                let digest: [u8; 32] = serde_json::from_value(
                    request
                        .get("resultHash")
                        .cloned()
                        .ok_or(LedgerError::InvalidState)?,
                )
                .map_err(|_| LedgerError::InvalidState)?;
                if let Some(issued) = state.issued {
                    assert_eq!(issued, digest);
                }
                state.issued = Some(digest);
                state.calls.push("seal_native");
                if self.lose_issue.swap(false, Ordering::Relaxed) {
                    return Ok(json!({}));
                }
                return Ok(json!({"checkpoint": CHECKPOINT}));
            },
            Some("restore") => {
                assert!(matches!(
                    state.calls.last(),
                    Some(&"lookup_completed") |
                        Some(&"complete_native_recovery")
                ));
                assert_eq!(
                    request.get("checkpoint"),
                    Some(&json!(CHECKPOINT))
                );
                assert_eq!(
                    request.get("resultHash"),
                    Some(&json!(state.issued))
                );
                assert!(request.get("admission").is_none());
                state.calls.push("restore");
                return Ok(json!({"admission": RESTORED_ADMISSION}));
            },
            _ => {},
        }
        if request.get("lineage").is_some() {
            if request.get("requireExactHandoff") == Some(&json!(true)) {
                state.calls.push("strict_resume");
                assert!(
                    request.get("commandId").and_then(Value::as_str).is_some()
                );
                if self.reject_scheduled.load(Ordering::Relaxed) {
                    return Ok(json!({}));
                }
            } else {
                state.calls.push("resume");
            }
            let admission = if self.gateway_restarted.load(Ordering::Relaxed) {
                RESTARTED_ADMISSION
            } else {
                TEST_ADMISSION
            };
            return Ok(json!({"admission": admission}));
        }
        let active = if state.calls.contains(&"restore") {
            RESTORED_ADMISSION
        } else if self.gateway_restarted.load(Ordering::Relaxed) {
            RESTARTED_ADMISSION
        } else {
            TEST_ADMISSION
        };
        assert_eq!(
            request.get("admission").and_then(Value::as_str),
            Some(active)
        );
        assert_eq!(request.get("tenantId"), Some(&json!("tenant")));
        if let Some(effects) = request.get("effects").and_then(Value::as_array)
        {
            assert!(!state.permit);
            if state.completed.is_some() &&
                self.unavailable_result_permit
                    .swap(false, Ordering::Relaxed)
            {
                return Ok(Value::Null);
            }
            state.permit = true;
            state.native_permit = request.get("nativeRunning").is_some();
            state.calls.push("begin");
            if let Some(running) = request.get("nativeRunning") {
                assert_eq!(state.execution_opens, 1);
                assert_eq!(
                    running.get("lineage"),
                    Some(&json!("server-proof"))
                );
                assert_eq!(running.get("capability"), Some(&json!("forward")));
                assert_eq!(running.get("attempt"), Some(&json!(0)));
                assert!(running.get("inputDigest").is_some());
                state.calls.push("begin_native");
            }
            let handoff =
                effects.first().and_then(|effect| effect.get("handoff"));
            let receipt = handoff.map(|_| "signed-successor");
            return Ok(
                json!({"allowed":true,"permit":"permit","receipts":[receipt]}),
            );
        }
        if request.get("completion").is_some() {
            if !state.permit {
                assert_eq!(state.native_completion.as_ref(), Some(request));
                state.calls.push("replay_native_completion");
                if self.drop_native_completion_reply() {
                    return Ok(Value::Null);
                }
                if self.lose_native_confirmation.load(Ordering::Relaxed) {
                    return Ok(json!({"allowed":true}));
                }
                return Ok(
                    json!({"allowed":true, "nativeAuthorization":BASELINE}),
                );
            }
            state.permit = false;
            state.calls.push("finish");
            if std::mem::take(&mut state.native_permit) &&
                request.get("succeeded") == Some(&json!(true))
            {
                state.native_completion = Some(request.clone());
                if self.lose_native_confirmation.load(Ordering::Relaxed) {
                    return Ok(json!({"allowed":true}));
                }
                if self.drop_native_completion_reply() {
                    return Ok(Value::Null);
                }
                return Ok(
                    json!({"allowed":true, "nativeAuthorization":BASELINE}),
                );
            }
            return Ok(json!({"allowed":true}));
        }

        if request.get("metadataTarget").is_none_or(Value::is_null) {
            state.execution_opens += 1;
            if state.native_input.is_some() &&
                state.issued.is_some() &&
                !self.gateway_restarted.load(Ordering::Relaxed)
            {
                return Ok(json!({}));
            }
        }
        state.calls.push("open");
        let mut symbols =
            vec![json!({"key":"mail::Document","kind":"entity"})];
        if self.revoke_transfer_symbol.load(Ordering::Relaxed) {
            symbols.clear();
        }
        if state.discovery.is_some() {
            symbols.push(json!({"key":"mail::Input","kind":"entity"}));
        }
        Ok(json!({
            "contextId": "context", "generationId": "generation", "tenantId": "tenant",
            "symbols": symbols,
        }))
    }
}

impl IdentityResolution for &Fixture {
    async fn identity_output(
        &self,
        lease: &ExecutionLease,
    ) -> Result<Option<Map<String, Value>>, LedgerError> {
        let mut state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        state.calls.push("read_identity");
        Ok(state.identity_output.clone())
    }
}

impl ExecutionLedger for &Fixture {
    async fn lookup_completed(
        &self,
        command: &ExecutionCommand,
    ) -> Result<Option<CompletedResult>, LedgerError> {
        let mut state = self.state()?;
        if command.step() == "prepare" {
            assert_eq!(state.calls.last(), Some(&"authorize_lookup"));
            state.calls.push("lookup_parent");
            return state
                .parent
                .as_ref()
                .map(|(wire, checkpoint)| {
                    CompletedResult::new(
                        ResultWire::from_stored(wire.clone())?,
                        checkpoint.clone(),
                    )
                })
                .transpose();
        }
        assert!(matches!(
            state.calls.last(),
            Some(&"authorize_lookup") | Some(&"lookup_parent")
        ));
        state.calls.push("lookup_completed");
        state
            .completed
            .as_ref()
            .map(|(wire, checkpoint)| {
                CompletedResult::new(
                    ResultWire::from_stored(wire.clone())?,
                    Some(checkpoint.clone()),
                )
            })
            .transpose()
    }

    async fn effect_result(
        &self,
        lease: &ExecutionLease,
    ) -> Result<Option<Map<String, Value>>, LedgerError> {
        let state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        Ok(state.effect_result.clone())
    }

    async fn stage_completion(
        &self,
        _: &ExecutionLease,
        wire: &ResultWire,
        admission: &StagingAdmission<'_>,
    ) -> Result<(), LedgerError> {
        let mut state = self.state()?;
        if let Some((original_admission, original_wire)) = &state.prepared {
            if original_admission != admission.as_str() ||
                original_wire != wire.as_str()
            {
                return Err(LedgerError::ScopeConflict);
            }
        } else {
            state.prepared = Some((
                admission.as_str().to_owned(),
                wire.as_str().to_owned(),
            ));
        }
        Ok(())
    }

    async fn prepared_completion(
        &self,
        _: &ExecutionLease,
        admission: &StagingAdmission<'_>,
    ) -> Result<Option<ResultWire>, LedgerError> {
        let state = self.state()?;
        let Some((stored, wire)) = &state.prepared else {
            return Ok(None);
        };
        if stored != admission.as_str() || state.native_input.is_some() {
            return Err(LedgerError::ScopeConflict);
        }
        Ok(Some(ResultWire::from_stored(wire.clone())?))
    }

    async fn stage_native_completion(
        &self,
        lease: &ExecutionLease,
        wire: &ResultWire,
        evidence: &VerifiedNativeInput,
    ) -> Result<(), LedgerError> {
        evidence.check(lease.command())?;
        let mut state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        assert!(state.prepared.is_none());
        assert_eq!(evidence.capability(), "forward");
        state.prepared =
            Some((TEST_ADMISSION.to_owned(), wire.as_str().to_owned()));
        state.native_input = Some(evidence.input_digest().to_vec());
        Ok(())
    }

    async fn prepared_native_completion(
        &self,
        lease: &ExecutionLease,
        evidence: &VerifiedNativeInput,
    ) -> Result<Option<PreparedNativeResult>, LedgerError> {
        use sha2::{Digest, Sha256};

        evidence.check(lease.command())?;
        let state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        let Some((admission, raw)) = &state.prepared else {
            return Ok(None);
        };
        if state.native_input.as_deref() != Some(evidence.input_digest()) {
            return Err(LedgerError::ScopeConflict);
        }
        let same_admission = Sha256::digest(admission.as_bytes()).as_slice() ==
            evidence.admission_digest();
        Ok(Some(PreparedNativeResult::new(
            ResultWire::from_stored(raw.clone())?,
            same_admission,
        )))
    }

    async fn complete_native(
        &self,
        lease: ExecutionLease,
        wire: &ResultWire,
        checkpoint: &ResultCheckpoint,
        evidence: &VerifiedNativeInput,
    ) -> Result<(), LedgerError> {
        let prepared = self
            .prepared_native_completion(&lease, evidence)
            .await?
            .ok_or(LedgerError::ScopeConflict)?;
        assert_eq!(wire.as_str(), prepared.wire().as_str());
        self.complete(lease, wire, checkpoint).await
    }

    async fn prepared_native_recovery(
        &self,
        lease: &ExecutionLease,
        scope: &VerifiedNativeRecovery,
    ) -> Result<NativeRecoveryCandidate, LedgerError> {
        scope.check(lease.command())?;
        let state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        let Some((_, wire)) = &state.prepared else {
            return Ok(NativeRecoveryCandidate::Missing);
        };
        let Some(authorization) = &state.native_authorization else {
            return Ok(NativeRecoveryCandidate::Legacy {
                input_bound: state.native_input.is_some(),
            });
        };
        if state.native_input.as_deref() != Some(scope.input_digest()) {
            return Err(LedgerError::ScopeConflict);
        }
        Ok(NativeRecoveryCandidate::Authorized(
            PreparedNativeRecovery {
                wire: ResultWire::from_stored(wire.clone())?,
                authorization: NativeAuthorization::parse(
                    authorization.clone(),
                )?,
            },
        ))
    }

    async fn stage_native_recovery(
        &self,
        lease: &ExecutionLease,
        candidate: &PreparedNativeRecovery,
        evidence: &VerifiedNativeInput,
    ) -> Result<(), LedgerError> {
        evidence.check(lease.command())?;
        let mut state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        assert!(matches!(
            state.calls.last(),
            Some(&"finish" | &"replay_native_completion")
        ));
        assert!(state.prepared.is_none());
        assert_eq!(candidate.authorization().as_str(), BASELINE);
        state.prepared = Some((
            hex::encode(evidence.admission_digest()),
            candidate.wire().as_str().to_owned(),
        ));
        state.native_input = Some(evidence.input_digest().to_vec());
        state.native_authorization =
            Some(candidate.authorization().as_str().to_owned());
        Ok(())
    }

    async fn complete_native_recovery(
        &self,
        lease: ExecutionLease,
        candidate: &PreparedNativeRecovery,
        checkpoint: &ResultCheckpoint,
        scope: &VerifiedNativeRecovery,
    ) -> Result<(), LedgerError> {
        let NativeRecoveryCandidate::Authorized(stored) =
            self.prepared_native_recovery(&lease, scope).await?
        else {
            return Err(LedgerError::ScopeConflict);
        };
        assert_eq!(candidate.wire().as_str(), stored.wire().as_str());
        assert_eq!(
            candidate.authorization().as_str(),
            stored.authorization().as_str()
        );
        let mut state = self.state()?;
        assert_eq!(state.calls.last(), Some(&"seal_native"));
        assert_eq!(state.issued, Some(candidate.wire().digest()));
        assert_eq!(checkpoint.as_str(), CHECKPOINT);
        state.calls.push("complete_native_recovery");
        state.completed = Some((
            candidate.wire().as_str().to_owned(),
            checkpoint.as_str().to_owned(),
        ));
        Ok(())
    }

    async fn claim_execution(
        &self,
        command: &ExecutionCommand,
    ) -> Result<Claim, LedgerError> {
        let mut state = self.state()?;
        if state.calls.contains(&"strict_resume") ||
            (command.step() == "forward" &&
                self.attested_input
                    .lock()
                    .map_err(|_| LedgerError::Storage)?
                    .is_some())
        {
            assert_eq!(state.calls.last(), Some(&"lookup_completed"));
        } else {
            assert_eq!(state.calls.last(), Some(&"open"));
        }
        state.calls.push("claim");
        if self.busy_native_claim.load(Ordering::Relaxed) {
            return Ok(Claim::InProgress);
        }

        if let Some((wire, checkpoint)) = &state.completed {
            return Ok(Claim::Completed(CompletedResult::new(
                ResultWire::from_stored(wire.clone())?,
                Some(checkpoint.clone()),
            )?));
        }
        let token = Uuid::new_v4();
        state.token = Some(token);
        Ok(Claim::Acquired(ExecutionLease {
            command: command.clone(),
            token: token.into(),
            sink_effect_committed: state.sink_effect_committed,
        }))
    }

    async fn renew(&self, lease: &ExecutionLease) -> Result<(), LedgerError> {
        if self.runtime_queued.load(Ordering::Relaxed) {
            return Err(LedgerError::LeaseLost);
        }
        let mut state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        if state.native_completion.is_some() && state.prepared.is_none() {
            state.renewals_after_native_ack += 1;
        }
        Ok(())
    }

    async fn sink_effect_committed(
        &self,
        lease: &ExecutionLease,
    ) -> Result<bool, LedgerError> {
        let mut state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        state.calls.push("check_sink_commit");
        Ok(state.sink_effect_committed)
    }

    async fn complete(
        &self,
        _: ExecutionLease,
        result: &ResultWire,
        checkpoint: &ResultCheckpoint,
    ) -> Result<(), LedgerError> {
        let mut state = self.state()?;
        assert_eq!(state.calls.last(), Some(&"issue"));
        assert_eq!(state.issued, Some(result.digest()));
        assert_eq!(checkpoint.as_str(), CHECKPOINT);
        if result.decode()?.get("step") == Some(&json!("sink")) {
            assert!(state.sink_effect_committed);
        }

        state.calls.push("complete");
        state.completed =
            Some((result.as_str().to_owned(), checkpoint.as_str().to_owned()));
        Ok(())
    }

    async fn fail(
        &self,
        lease: ExecutionLease,
        diagnostic: ExecutionDiagnostic,
        disposition: FailureDisposition,
    ) -> Result<(), LedgerError> {
        if self.typed_io.is_none() {
            return Err(LedgerError::InvalidState);
        }
        let mut state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        assert_eq!(disposition, FailureDisposition::Terminal);
        assert_eq!(
            diagnostic.wire_value().get("code"),
            Some(&json!(ErrorCode::InvalidResult.as_str()))
        );
        state.calls.push("rejected_projection");
        Ok(())
    }

    async fn fail_committed_causal(
        &self,
        lease: ExecutionLease,
        diagnostic: ExecutionDiagnostic,
    ) -> Result<(), LedgerError> {
        let mut state = self.state()?;
        assert_eq!(state.token, Some(lease.dispatch_token()));
        assert!(state.sink_effect_committed);
        assert_eq!(
            diagnostic.wire_value().get("code"),
            Some(&json!(ErrorCode::Internal.as_str()))
        );
        state.causal_failed = true;
        Ok(())
    }

    async fn defer(
        &self,
        lease: ExecutionLease,
        _: ExecutionDiagnostic,
    ) -> Result<(), LedgerError> {
        if lease.command().step() != "resolve" {
            return Err(LedgerError::InvalidState);
        }
        let mut state = self.state()?;
        assert!(!state.sink_effect_committed);
        state.identity_deferred = true;
        Ok(())
    }
}

struct TrackDispatchDrop<'a>(&'a AtomicBool);

impl Drop for TrackDispatchDrop<'_> {
    fn drop(&mut self) {
        self.0.store(true, Ordering::Relaxed);
    }
}

impl ScientificRuntime for &Fixture {
    async fn execute_plugin(
        &self,
        invocation: WorkerInvocation,
        approved_artifact_sha256: &crate::ArtifactDigest,
    ) -> Result<WorkerReply, RuntimeDispatchError> {
        let WorkerInvocation {
            affinity,
            entrypoint,
            input,
            ..
        } = invocation;
        assert_eq!(affinity.model().as_str(), "no-model");
        assert_eq!(entrypoint.as_str(), "count");
        assert_eq!(approved_artifact_sha256.as_str(), "a".repeat(64));
        assert_eq!(input.len(), 3);
        let proposal = if let Some((expected, reply)) = self.typed_io {
            assert_eq!(input.get("data"), Some(&json!(expected)));
            assert_eq!(
                input
                    .get("plugin_binding")
                    .and_then(Value::as_object)
                    .map(Map::len),
                Some(4)
            );
            json!(reply)
        } else {
            assert_eq!(input.get("data"), Some(&json!("one two")));
            json!({"words":2})
        };
        assert_eq!(input.get("parameters"), Some(&json!({})));
        assert_eq!(
            input
                .get("plugin_binding")
                .and_then(|binding| binding.get("artifact_sha256")),
            Some(&json!(approved_artifact_sha256))
        );
        assert_eq!(
            input
                .get("plugin_binding")
                .and_then(|binding| binding.get("capability_version")),
            Some(&json!("7.2.1"))
        );
        self.state()
            .map_err(|_| RuntimeDispatchError::Unavailable)?
            .calls
            .push("plugin_compute");

        Ok(Map::from_iter([
            ("type".to_owned(), json!("completed")),
            ("output".to_owned(), json!({"proposal":proposal})),
        ])
        .into())
    }

    async fn execute(
        &self,
        invocation: WorkerInvocation,
    ) -> Result<WorkerReply, RuntimeDispatchError> {
        let WorkerInvocation {
            affinity,
            entrypoint,
            input,
            ..
        } = invocation;
        if self.hold_queued_execution.load(Ordering::Relaxed) {
            let _guard = TrackDispatchDrop(&self.runtime_dropped);
            self.runtime_queued.store(true, Ordering::Relaxed);
            return std::future::pending().await;
        }
        let mut state = self
            .state()
            .map_err(|_| RuntimeDispatchError::Unavailable)?;
        state.calls.push("compute");
        if matches!(entrypoint.as_str(), "sink" | "memory" | "causal") {
            assert_eq!(affinity.model().as_str(), "no-model");
            assert_eq!(
                input
                    .get("command")
                    .and_then(|command| command.get("admission")),
                Some(&json!(TEST_ADMISSION)),
            );
            assert_eq!(
                input
                    .get("execution_fence")
                    .and_then(|fence| fence.get("lease_token")),
                Some(&json!(state.token)),
            );
            assert!(input.get("admission").is_none());
            if entrypoint.as_str() == "causal" {
                assert!(!state.sink_effect_committed);
                if self.causal_receipt == CausalReceiptTiming::BeforeReplyLoss
                {
                    state.record_causal_failure();
                }
                return Err(RuntimeDispatchError::CessationUnconfirmed);
            }
            state.sink_effect_committed = true;
            if entrypoint.as_str() == "memory" {
                state.effect_result = Some(Map::from_iter([(
                    "indexed_units".to_owned(),
                    json!(2),
                )]));
            }
            return Err(RuntimeDispatchError::CessationUnconfirmed);
        }
        if entrypoint.as_str() == "resolve" {
            assert_eq!(affinity.model().as_str(), "no-model");
            assert_eq!(
                input
                    .get("command")
                    .and_then(|command| command.get("admission")),
                Some(&json!(TEST_ADMISSION)),
            );
            assert_eq!(
                input
                    .get("execution_fence")
                    .and_then(|fence| fence.get("lease_token")),
                Some(&json!(state.token)),
            );
            assert!(
                input
                    .get("command")
                    .and_then(|command| command.pointer("/payload/record"))
                    .is_some_and(Value::is_object)
            );
            if self.identity_scenario == IdentityScenario::Busy {
                return Ok(failed_resolution(ErrorCode::ConcurrentConflict));
            }
            state.sink_effect_committed = true;
            state.identity_output =
                Some(Map::from_iter([("data".to_owned(), identity_data())]));
            if self.identity_scenario == IdentityScenario::SettlementDenied {
                return Ok(failed_resolution(ErrorCode::AccessDenied));
            }
            return Err(RuntimeDispatchError::CessationUnconfirmed);
        }
        assert_eq!(entrypoint.as_str(), "embed");
        assert_eq!(input.get("admission"), Some(&json!(TEST_ADMISSION)));
        assert!(input.get("lineage").is_none());
        if let Some(report) = &state.discovery {
            return Ok(Map::from_iter([
                ("type".to_owned(), json!("completed")),
                ("output".to_owned(), json!({
                    "record":{"storage_path":"s3://lake/tenant/raw/file",
                        "tenant_id":"tenant",
                        "gol_value":{"partition_report":report.to_string()}},
                    "data":{"prediction":{"partition":report}}
                })),
            ]).into());
        }
        Ok(Map::from_iter([
            ("type".to_owned(), json!("completed")),
            (
                "output".to_owned(),
                Value::Object(observation(
                    "s3://lake/tenant/raw/file",
                    "tenant",
                )),
            ),
        ])
        .into())
    }
}

impl CommandPublisher for &Fixture {
    async fn publish(
        &self,
        scope: &PublicationId,
        event: WorkerPublication,
    ) -> Result<(), BrokerFailure> {
        let mut state = self.state().map_err(|_| BrokerFailure::Rejected)?;
        assert_eq!(scope.tenant_id(), "tenant");
        assert!(state.permit);
        assert!(event.payload.get("admission").is_none_or(Value::is_null));
        if state.native_permit &&
            self.native_delivery_unconfirmed
                .swap(false, Ordering::Relaxed)
        {
            return Err(BrokerFailure::Unconfirmed);
        }
        match event.destination {
            WorkerDestination::DeadLetter if self.typed_io.is_some() => {
                assert_eq!(event.payload.get("output"), Some(&json!({})));
                assert!(!event.payload.to_string().contains("Percent"));
            },
            WorkerDestination::Results => {
                assert!(state.completed.is_some());
                if self
                    .result_delivery_unconfirmed
                    .swap(false, Ordering::Relaxed)
                {
                    return Err(BrokerFailure::Unconfirmed);
                }
                if self.reject_result.swap(false, Ordering::Relaxed) {
                    return Err(BrokerFailure::Rejected);
                }
            },
            WorkerDestination::Commands(_) => {
                assert_eq!(
                    event.payload.get("lineage"),
                    Some(&json!("signed-successor"))
                );
            },
            _ => {},
        }

        state.published.push(event.destination);
        Ok(())
    }
}

#[tokio::test]
async fn broker_rejection_replays_the_committed_result_without_redispatch()
-> Result<(), TestError> {
    check_committed_replay(false).await
}

#[test]
fn local_redelivery_does_not_retry_denials_or_uncertain_broker_sends() {
    use WorkerServiceError::{Authorization, Publish};

    assert!(Authorization(GolError::Unavailable).allows_local_redelivery());
    assert!(
        Publish(GolPublishError::Completion(GolError::Unavailable))
            .allows_local_redelivery()
    );
    for failure in [GolError::Denied, GolError::Invalid] {
        assert!(!Authorization(failure).allows_local_redelivery());
        assert!(
            !Publish(GolPublishError::Authorization(failure))
                .allows_local_redelivery()
        );
        assert!(
            !Publish(GolPublishError::Completion(failure))
                .allows_local_redelivery()
        );
    }
    assert!(
        !Publish(GolPublishError::Broker {
            error: BrokerFailure::Unconfirmed,
            completion: Some(GolError::Unavailable),
        })
        .allows_local_redelivery()
    );
    assert!(!WorkerServiceError::InProgress.allows_local_redelivery());
}

#[tokio::test]
async fn unavailable_release_permit_allows_live_redelivery_after_commit()
-> Result<(), TestError> {
    check_committed_replay(true).await
}

async fn check_committed_replay(unavailable: bool) -> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture
        .unavailable_result_permit
        .store(unavailable, Ordering::Relaxed);
    fixture.reject_result.store(!unavailable, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let catalogue = published_catalogue()
            .map_err(|error| io::Error::other(error.to_string()))?;
        let command =
            command().map_err(|error| io::Error::other(error.to_string()))?;
        attest_fixture_input(&fixture, &command)?;
        let binding = ScientificBinding::new(
            command.identity().clone(),
            RuntimeName::try_from("embed")?,
            RuntimeName::try_from("approved-profile")?,
            Requirements::try_from(
                vision_orchestration::wire::ResourceVector::new(
                    1_000, 1_024, 0, 0,
                ),
            )?,
        );
        let replay = PipelineCommand::decode(&serde_json::to_vec(&command)?)?;
        let revoked = PipelineCommand::decode(&serde_json::to_vec(&command)?)?;
        let lease = LeaseDuration::new(Duration::from_secs(30))?;
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            lease,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;

        let rejected = service
            .handle(&catalogue, ResourceClass::Gpu, command, &binding)
            .await;
        let error = rejected.err().ok_or("expected failed publication")?;
        assert_eq!(error.allows_local_redelivery(), unavailable);
        if unavailable {
            assert!(matches!(
                error,
                WorkerServiceError::Publish(GolPublishError::Authorization(
                    GolError::Unavailable
                ))
            ));
        } else {
            assert!(matches!(
                error,
                WorkerServiceError::Publish(GolPublishError::Broker { .. })
            ));
        }
        let outcome = service
            .handle(&catalogue, ResourceClass::Gpu, replay, &binding)
            .await?;
        assert_eq!(outcome, DeliveryOutcome::Replayed);

        fixture.reject_lookup.store(true, Ordering::Relaxed);
        let denied = service
            .handle(&catalogue, ResourceClass::Gpu, revoked, &binding)
            .await;
        assert!(denied.as_ref().is_err_and(|e| !e.allows_local_redelivery()));
        assert!(matches!(
            denied,
            Err(WorkerServiceError::Authorization(GolError::Denied))
        ));

        let state = fixture.state()?;
        assert_eq!(
            state
                .calls
                .iter()
                .filter(|&&call| call == "compute")
                .count(),
            1
        );
        assert_eq!(
            state.calls.iter().filter(|&&call| call == "resume").count(),
            1
        );
        assert_eq!(
            state
                .calls
                .iter()
                .filter(|&&call| call == "lookup_completed")
                .count(),
            2
        );
        assert_eq!(
            state
                .calls
                .iter()
                .filter(|&&call| call == "restore")
                .count(),
            1
        );
        assert_eq!(
            state.published,
            [
                WorkerDestination::Lineage,
                WorkerDestination::Results,
                WorkerDestination::Lineage,
                WorkerDestination::Commands(ResourceClass::Cpu),
            ]
        );
        assert!(!state.permit);
        Ok(())
    })
    .await
}

#[tokio::test]
async fn unconfirmed_result_retains_the_gateway_hold() -> Result<(), TestError>
{
    let fixture = Fixture::default();
    fixture
        .result_delivery_unconfirmed
        .store(true, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let catalogue = published_catalogue()
            .map_err(|error| io::Error::other(error.to_string()))?;
        let command =
            command().map_err(|error| io::Error::other(error.to_string()))?;
        attest_fixture_input(&fixture, &command)?;
        let binding = ScientificBinding::new(
            command.identity().clone(),
            RuntimeName::try_from("embed")?,
            RuntimeName::try_from("approved-profile")?,
            Requirements::try_from(
                vision_orchestration::wire::ResourceVector::new(
                    1_000, 1_024, 0, 0,
                ),
            )?,
        );
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;

        let outcome = service
            .handle(&catalogue, ResourceClass::Gpu, command, &binding)
            .await;
        assert!(matches!(
            outcome,
            Err(WorkerServiceError::Publish(GolPublishError::Broker {
                error: BrokerFailure::Unconfirmed,
                completion: None,
            }))
        ));
        let state = fixture.state()?;
        assert!(state.completed.is_some());
        assert!(state.permit);
        assert_eq!(state.published, [WorkerDestination::Lineage]);
        Ok(())
    })
    .await
}

#[tokio::test]
async fn lost_checkpoint_reply_resumes_exact_candidate_before_release()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture.lose_issue.store(true, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let catalogue = published_catalogue()
            .map_err(|error| io::Error::other(error.to_string()))?;
        let command =
            command().map_err(|error| io::Error::other(error.to_string()))?;
        attest_fixture_input(&fixture, &command)?;
        let replay = PipelineCommand::decode(&serde_json::to_vec(&command)?)?;
        let binding = ScientificBinding::new(
            command.identity().clone(),
            RuntimeName::try_from("embed")?,
            RuntimeName::try_from("approved-profile")?,
            Requirements::try_from(
                vision_orchestration::wire::ResourceVector::new(
                    1_000, 1_024, 0, 0,
                ),
            )?,
        );
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;
        let first = service
            .handle(&catalogue, ResourceClass::Gpu, command, &binding)
            .await;
        assert!(matches!(
            first,
            Err(WorkerServiceError::Authorization(GolError::Unavailable))
        ));
        assert!(fixture.state()?.completed.is_none());

        let second = service
            .handle(&catalogue, ResourceClass::Gpu, replay, &binding)
            .await?;
        assert_eq!(second, DeliveryOutcome::Completed);
        let state = fixture.state()?;
        assert_eq!(
            state
                .calls
                .iter()
                .filter(|&&call| call == "compute")
                .count(),
            1
        );
        assert_eq!(
            state.calls.iter().filter(|&&call| call == "issue").count(),
            2
        );
        assert_eq!(
            state.published,
            [
                WorkerDestination::Lineage,
                WorkerDestination::Results,
                WorkerDestination::Lineage,
                WorkerDestination::Commands(ResourceClass::Cpu),
            ]
        );
        Ok(())
    })
    .await
}

fn native_forward_fixture()
-> Result<(PublicationCatalog, NativeBinding, Value), TestError> {
    let source =
        command().map_err(|error| io::Error::other(error.to_string()))?;
    let definition = json!({
        "sources":[{"id":"mail","topic":"raw","schema_path":"record.avsc"}],
        "pipeline":[{"step":"forward","type":"forward","input_from":["mail"],
            "params":{"gol_transfer_symbol_key":"mail::Document"}}]
    });
    let publication = Publication::from_runtime_definition(
        source.identity().clone(),
        &serde_json::to_vec(&definition)?,
    )?;
    let binding = NativeBinding::compile(&publication, "forward")?;
    let catalogue = PublicationCatalog::new([publication])?;
    let mut wire = serde_json::to_value(source)?;
    let envelope =
        wire.as_object_mut().ok_or("command envelope is missing")?;
    envelope.insert("step".to_owned(), json!("forward"));
    envelope.insert("step_type".to_owned(), json!("forward"));
    envelope.insert("resource_class".to_owned(), json!("cpu"));
    Ok((catalogue, binding, wire))
}

fn attest_fixture_input(
    fixture: &Fixture,
    command: &PipelineCommand,
) -> Result<(), TestError> {
    let input = CommandInputDigest::calculate(command)?;
    *fixture
        .attested_input
        .lock()
        .map_err(|_| LedgerError::Storage)? =
        Some(serde_json::to_value(input)?);
    Ok(())
}

#[tokio::test]
async fn restarted_gateway_cannot_replace_a_prepared_native_result()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture.lose_issue.store(true, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let (catalogue, binding, mut wire) = native_forward_fixture()?;
        let original = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;

        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;
        let first = service
            .handle(&catalogue, ResourceClass::Cpu, original, &binding)
            .await;
        assert!(matches!(
            first,
            Err(WorkerServiceError::Authorization(GolError::Unavailable))
        ));
        let prepared = fixture
            .state()?
            .prepared
            .clone()
            .ok_or("candidate was not staged")?;
        fixture.gateway_restarted.store(true, Ordering::Relaxed);

        let unchanged = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
        let payload = wire
            .get_mut("payload")
            .and_then(Value::as_object_mut)
            .ok_or("payload required")?;
        payload.insert("data".to_owned(), json!(["different input"]));
        let changed = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
        assert_eq!(changed.event_id(), unchanged.event_id());
        assert_eq!(changed.lineage(), unchanged.lineage());

        for command in [unchanged, changed] {
            let restarted = service
                .handle(&catalogue, ResourceClass::Cpu, command, &binding)
                .await;
            assert!(matches!(
                restarted,
                Err(WorkerServiceError::Ledger(LedgerError::ScopeConflict))
            ));
        }
        let state = fixture.state()?;
        assert_eq!(state.prepared.as_ref(), Some(&prepared));
        assert!(state.completed.is_none());
        assert_eq!(
            state.calls.iter().filter(|&&call| call == "issue").count(),
            1
        );
        assert_eq!(state.published, [WorkerDestination::Lineage]);
        Ok(())
    })
    .await
}

#[tokio::test]
async fn authenticated_native_retry_reuses_exact_prepared_wire()
-> Result<(), TestError> {
    for (rotated, legacy) in [(false, false), (true, false), (false, true)] {
        let fixture = Fixture::default();
        fixture.lose_issue.store(true, Ordering::Relaxed);
        with_test_gateway(&fixture, |gate| async {
            let (catalogue, binding, mut wire) = native_forward_fixture()?;
            let first = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
            let unchanged =
                PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
            if !legacy {
                attest_fixture_input(&fixture, &first)?;
            }
            let service = WorkerService::with_clock(
                &fixture,
                &fixture,
                &fixture,
                gate,
                LeaseDuration::new(Duration::from_secs(30))?,
                Duration::from_secs(5),
                crate::clock::SystemClock,
            )?;
            let initial = service
                .handle(&catalogue, ResourceClass::Cpu, first, &binding)
                .await;
            assert!(matches!(
                initial,
                Err(WorkerServiceError::Authorization(GolError::Unavailable))
            ));
            if legacy {
                attest_fixture_input(&fixture, &unchanged)?;
            }
            fixture.gateway_restarted.store(rotated, Ordering::Relaxed);

            fixture.busy_native_claim.store(true, Ordering::Relaxed);
            let competing =
                PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
            assert!(matches!(
                service
                    .handle(
                        &catalogue,
                        ResourceClass::Cpu,
                        competing,
                        &binding
                    )
                    .await,
                Err(WorkerServiceError::InProgress)
            ));
            fixture.busy_native_claim.store(false, Ordering::Relaxed);

            let payload = wire
                .get_mut("payload")
                .and_then(Value::as_object_mut)
                .ok_or("payload required")?;
            payload.insert("data".to_owned(), json!(["different input"]));
            let changed =
                PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
            let lookups_before = fixture
                .state()?
                .calls
                .iter()
                .filter(|&&call| call == "lookup_completed")
                .count();
            let denied = service
                .handle(&catalogue, ResourceClass::Cpu, changed, &binding)
                .await;
            assert!(matches!(
                denied,
                Err(WorkerServiceError::Authorization(GolError::Denied))
            ));
            assert_eq!(
                fixture
                    .state()?
                    .calls
                    .iter()
                    .filter(|&&call| call == "lookup_completed")
                    .count(),
                lookups_before
            );

            let original_wire = fixture
                .state()?
                .prepared
                .as_ref()
                .map(|(_, candidate)| candidate.clone())
                .ok_or("candidate was not staged")?;
            let resumed = service
                .handle(&catalogue, ResourceClass::Cpu, unchanged, &binding)
                .await;
            let state = fixture.state()?;
            assert_eq!(
                state.prepared.as_ref().map(|(_, raw)| raw),
                Some(&original_wire)
            );
            assert_eq!(resumed?, DeliveryOutcome::Replayed);
            assert_eq!(
                state.completed.as_ref().map(|(raw, _)| raw),
                Some(&original_wire)
            );
            assert_eq!(
                state.calls.iter().filter(|&&call| call == "resume").count(),
                if legacy { 2 } else { 1 }
            );
            assert_eq!(
                state
                    .calls
                    .iter()
                    .filter(|&&call| call == "begin_native")
                    .count(),
                usize::from(!legacy)
            );
            assert_eq!(
                state
                    .calls
                    .iter()
                    .filter(|&&call| call == "seal_native")
                    .count(),
                if legacy { 0 } else { 2 }
            );
            assert_eq!(
                state.published,
                [
                    WorkerDestination::Lineage,
                    WorkerDestination::Results,
                    WorkerDestination::Lineage,
                ]
            );
            assert_eq!(state.execution_opens, 1);
            assert!(!state.permit);
            Ok(())
        })
        .await?;
    }
    Ok(())
}

#[tokio::test]
async fn unavailable_gateway_recovers_the_same_settled_native_permit()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture
        .unavailable_native_completions
        .store(3, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let (catalogue, binding, wire) = native_forward_fixture()?;
        let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
        attest_fixture_input(&fixture, &command)?;
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_millis(50),
            crate::clock::SystemClock,
        )?;
        let outcome = service
            .handle(&catalogue, ResourceClass::Cpu, command, &binding)
            .await?;
        assert_eq!(outcome, DeliveryOutcome::Completed);
        let state = fixture.state()?;
        assert_eq!(
            state
                .calls
                .iter()
                .filter(|call| **call == "begin_native")
                .count(),
            1
        );
        assert_eq!(
            state
                .calls
                .iter()
                .filter(|&&call| call == "replay_native_completion")
                .count(),
            3
        );
        assert!(state.completed.is_some());
        assert!(state.renewals_after_native_ack > 0);
        assert_eq!(
            state.published,
            [
                WorkerDestination::Lineage,
                WorkerDestination::Results,
                WorkerDestination::Lineage
            ]
        );
        Ok(())
    })
    .await
}

#[tokio::test]
async fn native_running_without_confirmed_authorization_stages_no_candidate()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture
        .lose_native_confirmation
        .store(true, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let (catalogue, binding, wire) = native_forward_fixture()?;
        let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
        attest_fixture_input(&fixture, &command)?;
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;
        let outcome = service
            .handle(&catalogue, ResourceClass::Cpu, command, &binding)
            .await;
        assert!(matches!(
            outcome,
            Err(WorkerServiceError::Publish(GolPublishError::Completion(
                GolError::Unavailable
            )))
        ));
        let state = fixture.state()?;
        assert!(state.prepared.is_none());
        assert!(state.native_authorization.is_none());
        assert!(!state.calls.contains(&"seal_native"));
        assert!(
            state
                .calls
                .iter()
                .filter(|call| **call == "replay_native_completion")
                .count() >
                1
        );
        assert_eq!(state.published, [WorkerDestination::Lineage]);
        Ok(())
    })
    .await
}

#[tokio::test]
async fn unconfirmed_native_running_retains_the_gateway_hold()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture
        .native_delivery_unconfirmed
        .store(true, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let (catalogue, binding, wire) = native_forward_fixture()?;
        let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
        attest_fixture_input(&fixture, &command)?;
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;
        let outcome = service
            .handle(&catalogue, ResourceClass::Cpu, command, &binding)
            .await;
        assert!(matches!(
            outcome,
            Err(WorkerServiceError::Publish(GolPublishError::Broker {
                error: BrokerFailure::Unconfirmed,
                completion: None,
            }))
        ));
        let state = fixture.state()?;
        assert!(state.native_permit);
        assert!(!state.calls.contains(&"finish"));
        assert!(state.prepared.is_none());
        assert!(state.native_authorization.is_none());
        Ok(())
    })
    .await
}

#[tokio::test]
async fn native_recovery_rejects_a_candidate_that_differs_from_recomputed_output()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture.lose_issue.store(true, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let (catalogue, binding, mut wire) = native_forward_fixture()?;
        let payload = wire
            .get_mut("payload")
            .and_then(Value::as_object_mut)
            .ok_or("payload required")?;
        payload.insert("data".to_owned(), serde_json::from_str("-0.0")?);
        let bytes = serde_json::to_vec(&wire)?;
        let initial = PipelineCommand::decode(&bytes)?;
        attest_fixture_input(&fixture, &initial)?;
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;
        assert!(matches!(
            service
                .handle(&catalogue, ResourceClass::Cpu, initial, &binding)
                .await,
            Err(WorkerServiceError::Authorization(GolError::Unavailable))
        ));
        {
            let mut state = fixture.state()?;
            let (_, wire) =
                state.prepared.as_mut().ok_or("candidate required")?;
            let mut candidate: Value = serde_json::from_str(wire)?;
            let output = candidate
                .get_mut("output")
                .and_then(Value::as_object_mut)
                .ok_or("result output required")?;
            output.insert("data".to_owned(), serde_json::from_str("0.0")?);
            *wire = serde_json::to_string(&candidate)?;
        }

        fixture.gateway_restarted.store(true, Ordering::Relaxed);
        let restarted = PipelineCommand::decode(&bytes)?;
        assert!(matches!(
            service
                .handle(&catalogue, ResourceClass::Cpu, restarted, &binding)
                .await,
            Err(WorkerServiceError::InvalidResult)
        ));
        let state = fixture.state()?;
        assert_eq!(
            state
                .calls
                .iter()
                .filter(|&&call| call == "seal_native")
                .count(),
            1
        );
        assert!(state.completed.is_none());
        assert_eq!(state.published, [WorkerDestination::Lineage]);
        Ok(())
    })
    .await
}

#[tokio::test]
async fn identity_uses_fenced_output_and_defers_if_a_tenant_owner_is_busy()
-> Result<(), TestError> {
    for identity_scenario in [
        IdentityScenario::Replay,
        IdentityScenario::LostReply,
        IdentityScenario::Busy,
        IdentityScenario::SettlementDenied,
    ] {
        let already_committed = identity_scenario == IdentityScenario::Replay;
        let busy = identity_scenario == IdentityScenario::Busy;
        let fixture = Fixture {
            identity_scenario,
            ..Fixture::default()
        };
        with_test_gateway(&fixture, |gate| async {
            let mut wire = serde_json::to_value(
                command().map_err(|error| io::Error::other(error.to_string()))?,
            )?;
            let envelope = wire.as_object_mut().ok_or("command envelope is missing")?;
            envelope.insert("step".to_owned(), json!("resolve"));
            envelope.insert("step_type".to_owned(), json!("resolve"));
            envelope.insert("resource_class".to_owned(), json!("cpu"));
            let record = envelope
                .get_mut("payload")
                .and_then(|payload| payload.get_mut("record"))
                .and_then(Value::as_object_mut)
                .ok_or("no original record")?;
            record.insert(
                "spatial".to_owned(),
                serde_json::from_str(r#"{"latitude":0.000000001}"#)?,
            );
            let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
            let record = command.payload().get("record").ok_or("no original record")?;
            let result = Map::from_iter([
                ("record".to_owned(), record.clone()),
                ("data".to_owned(), identity_data()),
            ]);
            if already_committed {
                let mut journal_record = record.as_object().ok_or("invalid record")?.clone();
                journal_record.insert(
                    "spatial".to_owned(),
                    serde_json::from_str(r#"{"latitude":1e-9}"#)?,
                );
                assert_ne!(record, &Value::Object(journal_record.clone()));

                let mut state = fixture.state()?;
                state.sink_effect_committed = true;
                state.identity_output = Some(Map::from_iter([
                    ("record".to_owned(), Value::Object(journal_record)),
                    ("data".to_owned(), identity_data()),
                ]));
            }

            let publication = Publication::from_runtime_definition(
                command.identity().clone(),
                serde_json::to_string(&json!({
                    "sources": [{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
                    "pipeline": [{
                        "step":"resolve","type":"resolve","input_from":["mail"],
                        "params":{"gol_transfer_symbol_key":"mail::Document"}
                    }],
                }))?.as_bytes(),
            )?;
            let catalogue = PublicationCatalog::new([publication])?;
            let binding = ScientificBinding::identity_resolution(
                command.identity().clone(),
                RuntimeName::try_from("resolve")?,
                RuntimeName::try_from("approved-identity")?,
                Requirements::try_from(
                    vision_orchestration::wire::ResourceVector::new(1_000, 1_024, 0, 0),
                )?,
            );
            let service = WorkerService::with_clock(
                &fixture,
                &fixture,
                &fixture,
                gate,
                LeaseDuration::new(Duration::from_secs(30))?,
                Duration::from_secs(5), crate::clock::SystemClock)?;
            let outcome = service.handle(&catalogue, ResourceClass::Cpu, command, &binding).await;

            let state = fixture.state()?;
            assert!(state.calls.contains(&"read_identity"));
            assert_eq!(state.calls.contains(&"compute"), !already_committed);
            assert_eq!(state.identity_deferred, busy);
            if busy {
                assert!(matches!(outcome, Err(WorkerServiceError::Backpressure)));
                assert!(state.completed.is_none());
            } else {
                assert_eq!(outcome?, DeliveryOutcome::Completed);
                let (wire, _) = state.completed.as_ref().ok_or("no completed result")?;
                let stored: Value = serde_json::from_str(wire)?;
                assert_eq!(stored.get("output"), Some(&Value::Object(result)));
            }

            Ok(())
        })
        .await?;
    }

    Ok(())
}

fn identity_data() -> Value {
    json!([{"resolution_probability":0.95}])
}

#[tokio::test]
async fn sink_lost_reply_recovers_a_fenced_commit_without_redispatch()
-> Result<(), TestError> {
    for already_committed in [false, true] {
        let fixture = Fixture::default();
        fixture.state()?.sink_effect_committed = already_committed;
        with_test_gateway(&fixture, |gate| async {
            let catalogue = published_catalogue()
                .map_err(|error| io::Error::other(error.to_string()))?;
            let template = command()
                .map_err(|error| io::Error::other(error.to_string()))?;
            let mut wire = serde_json::to_value(template)?;
            let envelope =
                wire.as_object_mut().ok_or("command envelope is missing")?;
            envelope.insert("step".to_owned(), json!("sink"));
            envelope.insert("step_type".to_owned(), json!("sink"));
            envelope.insert("resource_class".to_owned(), json!("cpu"));
            let payload = envelope
                .get_mut("payload")
                .and_then(Value::as_object_mut)
                .ok_or("payload is missing")?;
            payload.insert("data".to_owned(), json!([{"entity_id":"one"}]));
            let command =
                PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
            let binding = ScientificBinding::transactional_sink(
                command.identity().clone(),
                RuntimeName::try_from("sink")?,
                RuntimeName::try_from("approved-sink")?,
                Requirements::try_from(
                    vision_orchestration::wire::ResourceVector::new(
                        1_000, 1_024, 0, 0,
                    ),
                )?,
            );
            let service = WorkerService::with_clock(
                &fixture,
                &fixture,
                &fixture,
                gate,
                LeaseDuration::new(Duration::from_secs(30))?,
                Duration::from_secs(5),
                crate::clock::SystemClock,
            )?;
            let outcome = service
                .handle(&catalogue, ResourceClass::Cpu, command, &binding)
                .await?;
            assert_eq!(outcome, DeliveryOutcome::Completed);

            let state = fixture.state()?;
            assert!(state.sink_effect_committed);
            assert!(!state.permit);
            assert_eq!(
                state
                    .calls
                    .iter()
                    .filter(|&&call| call == "compute")
                    .count(),
                usize::from(!already_committed)
            );
            assert_eq!(
                state.calls.contains(&"check_sink_commit"),
                !already_committed
            );
            assert_eq!(
                state
                    .completed
                    .as_ref()
                    .and_then(
                        |(wire, _)| serde_json::from_str::<Value>(wire).ok()
                    )
                    .and_then(|event| event.pointer("/output/data").cloned())
                    .as_ref(),
                Some(&json!({"persisted": true}))
            );
            assert_eq!(
                state.published,
                [
                    WorkerDestination::Lineage,
                    WorkerDestination::Results,
                    WorkerDestination::Lineage,
                ]
            );
            Ok(())
        })
        .await?;
    }
    Ok(())
}

#[tokio::test]
async fn memory_replays_the_committed_receipt_without_worker_redispatch()
-> Result<(), TestError> {
    for already_committed in [false, true] {
        let fixture = Fixture::default();
        if already_committed {
            let mut state = fixture.state()?;
            state.sink_effect_committed = true;
            state.effect_result =
                Some(Map::from_iter([("indexed_units".to_owned(), json!(2))]));
        }
        with_test_gateway(&fixture, |gate| async {
            let source = command().map_err(|error| io::Error::other(error.to_string()))?;
            let identity = source.identity().clone();
            let graph = json!({
                "sources":[{"id":"mail","topic":"raw","schema_path":"record.avsc"}],
                "pipeline":[{
                    "step":"memory","type":"sink","input_from":["mail"],
                    "capability_id":"core.output.hipporag2","capability_version":"1.0.0",
                    "params":{"gol_transfer_symbol_key":"mail::Document"}
                }],
            });
            let publication = Publication::from_runtime_definition(identity, &serde_json::to_vec(&graph)?)?;
            let binding = ScientificBinding::hipporag2_sink(
                &publication, RuntimeName::try_from("memory")?, RuntimeName::try_from("approved-memory")?,
                Requirements::try_from(vision_orchestration::wire::ResourceVector::new(1_000, 1_024, 0, 0))?,
            )?;
            let catalogue = PublicationCatalog::new([publication])?;
            let mut encoded = serde_json::to_value(source)?;
            let envelope = encoded.as_object_mut().ok_or("command envelope is missing")?;
            envelope.insert("step".to_owned(), json!("memory"));
            envelope.insert("step_type".to_owned(), json!("sink"));
            envelope.insert("resource_class".to_owned(), json!("cpu"));
            let command = PipelineCommand::decode(&serde_json::to_vec(&encoded)?)?;
            let record = command.payload().get("record").cloned().ok_or("record required")?;
            let service = WorkerService::with_clock(&fixture, &fixture, &fixture, gate,
                LeaseDuration::new(Duration::from_secs(30))?,
                Duration::from_secs(5), crate::clock::SystemClock)?;
            assert_eq!(service.handle(&catalogue, ResourceClass::Cpu, command, &binding).await?,
                DeliveryOutcome::Completed);

            let state = fixture.state()?;
            assert_eq!(state.calls.iter().filter(|&&call| call == "compute").count(), usize::from(!already_committed));
            let (wire, _checkpoint) = state.completed.as_ref().ok_or("missing signed result")?;
            let body: Value = serde_json::from_str(wire)?;
            assert_eq!(body.pointer("/output/record"), Some(&record));
            assert_eq!(body.pointer("/output/indexed_units"), Some(&json!(2)));
            assert!(!state.permit);
            Ok(())
        }).await?;
    }
    Ok(())
}

#[tokio::test]
async fn discovery_replays_only_proven_investigations_and_always_stores()
-> Result<(), TestError> {
    for (findings, investigate) in [
        (json!([]), Some(false)),
        (json!([{"active":false}]), Some(false)),
        (json!([{"active":false},{"active":true}]), Some(true)),
        (json!([{"active":true},{"active":"false"}]), None),
        (Value::Null, None),
    ] {
        let fixture = Fixture::default();
        fixture.state()?.discovery = Some(json!({
            "investigate":true, "discovery":{"findings":findings}
        }));
        with_test_gateway(&fixture, |gate| async {
            let identity = command()
                .map_err(|error| io::Error::other(error.to_string()))?
                .identity()
                .clone();
            let graph = json!({"sources":[], "pipeline":[
                {"step":"embed","type":"inference","input_from":[],
                 "model":"encoder","ontology_required":true,
                 "params":{"trigger":"cron","cron":"@hourly",
                    "gol_transfer_symbol_key":"mail::Document",
                    "gol_symbol_key":"mail::Input","investigate":true,
                    "partition":{"version":"1","features":["x"],
                        "axes":[{"kind":"category","field":"group"}],
                        "discovery":{"series":"x"}}}},
                {"step":"sink","type":"sink","input_from":["embed"],
                 "ontology_required":true,
                 "params":{"gol_event_symbol_key":"mail::Document",
                    "gol_transfer_symbol_key":"mail::Document"}},
                {"step":"analyse","type":"causal","input_from":["embed"],
                 "params":{"gol_transfer_symbol_key":"mail::Document"}}
            ]});
            let publication = Publication::from_runtime_definition(
                identity.clone(),
                &serde_json::to_vec(&graph)?,
            )?;
            let catalogue = PublicationCatalog::new([publication])?;
            let due = "2026-12-07T10:00:00+00:00".parse()?;
            let (correlation, event) =
                crate::schedule::occurrence_ids(&identity, "embed", None, due);
            let wire = serde_json::to_vec(&json!({
                "schema_version":1,"event_id":event,"occurred_at":due,
                "correlation_id":correlation,"causation_id":correlation,
                "tenant_id":"tenant","pipeline":identity.execution_identity(),
                "step":"embed","step_type":"inference","resource_class":"gpu",
                "attempt":0,"lineage":"server-proof",
                "payload":{"scheduled_for":"2026-12-07T10:00:00+00:00",
                    "record":{"tenant_id":"tenant",
                        "storage_path":"s3://lake/tenant/raw/file"}}
            }))?;
            let binding = ScientificBinding::new(
                identity,
                RuntimeName::try_from("embed")?,
                RuntimeName::try_from("approved-profile")?,
                Requirements::try_from(
                    vision_orchestration::wire::ResourceVector::new(
                        1_000, 1_024, 0, 0,
                    ),
                )?,
            );
            let service = WorkerService::with_clock(
                &fixture,
                &fixture,
                &fixture,
                gate,
                LeaseDuration::new(Duration::from_secs(30))?,
                Duration::from_secs(5),
                crate::clock::SystemClock,
            )?;
            let handle = async || {
                service
                    .handle(
                        &catalogue,
                        ResourceClass::Gpu,
                        PipelineCommand::decode(&wire)?,
                        &binding,
                    )
                    .await
            };
            let first = handle().await;
            let Some(active) = investigate else {
                assert!(matches!(first, Err(WorkerServiceError::Routing(_))));
                assert!(fixture.state()?.completed.is_none());
                return Ok(());
            };
            assert_eq!(first?, DeliveryOutcome::Completed);
            assert_eq!(handle().await?, DeliveryOutcome::Replayed);
            let state = fixture.state()?;
            let count =
                |name| state.calls.iter().filter(|&&c| c == name).count();
            assert_eq!(count("compute"), 1);
            assert_eq!(count("strict_resume"), 2);
            let commands = state
                .published
                .iter()
                .filter_map(|event| match event {
                    WorkerDestination::Commands(lane) => Some(*lane),
                    _ => None,
                })
                .collect::<Vec<_>>();
            let mut expected = vec![ResourceClass::Cpu];
            if active {
                expected.push(ResourceClass::Causal);
            }
            assert_eq!(commands, expected.repeat(2));
            Ok(())
        })
        .await?;
    }
    Ok(())
}

#[tokio::test]
async fn scheduled_causal_failure_requires_exact_handoff_and_terminal_receipt()
-> Result<(), TestError> {
    for (rejected, causal_receipt, skipped) in [
        (true, CausalReceiptTiming::BeforeDispatch, false),
        (false, CausalReceiptTiming::BeforeDispatch, false),
        (false, CausalReceiptTiming::BeforeReplyLoss, false),
        (false, CausalReceiptTiming::Absent, false),
        (false, CausalReceiptTiming::BeforeDispatch, true),
    ] {
        let fixture = Fixture {
            causal_receipt,
            ..Fixture::default()
        };
        fixture.reject_scheduled.store(rejected, Ordering::Relaxed);
        let temporal_skip = json!({
            "status":"skipped",
            "cache_key":"a".repeat(64),
            "reason":"insufficient_temporal_support"
        });
        if skipped {
            let mut state = fixture.state()?;
            state.sink_effect_committed = true;
            state.effect_result = Some(
                temporal_skip.as_object().ok_or("missing receipt")?.clone(),
            );
        } else if causal_receipt == CausalReceiptTiming::BeforeDispatch {
            fixture.state()?.record_causal_failure();
        }
        with_test_gateway(&fixture, |gate| async {
            let identity = command().map_err(|error| io::Error::other(error.to_string()))?.identity().clone();
            let graph = json!({"sources":[], "pipeline":[{
                "step":"causal", "type":"causal", "input_from":[],
                "params":{"trigger":"cron","cron":"@hourly","gol_transfer_symbol_key":"mail::Document"}
            }]});
            let publication = Publication::from_runtime_definition(identity.clone(), &serde_json::to_vec(&graph)?)?;
            let catalogue = PublicationCatalog::new([publication])?;
            let time = chrono::DateTime::parse_from_rfc3339("2026-12-07T10:00:00+00:00")?.with_timezone(&Utc);
            let correlation = Uuid::new_v5(
                &Uuid::NAMESPACE_URL,
                format!("{}:causal:-:2026-12-07T10:00:00+00:00", identity.execution_identity()).as_bytes(),
            );
            let wire = json!({
                "schema_version": 1,
                "event_id": Uuid::new_v5(&correlation, b"step:causal"),
                "correlation_id": correlation,
                "causation_id": correlation,
                "occurred_at": time,
                "tenant_id": identity.tenant_id(),
                "pipeline": identity.execution_identity(),
                "step":"causal","step_type":"causal","resource_class":"causal",
                "attempt":0, "lineage":"server-proof",
                "payload":{"scheduled_for":"2026-12-07T10:00:00+00:00","record":{"tenant_id":"tenant","storage_path":"s3://lake/tenant/raw/file"}}
            });
            let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
            let binding = ScientificBinding::causal(
                identity, RuntimeName::try_from("causal")?, RuntimeName::try_from("approved-causal")?,
                Requirements::try_from(vision_orchestration::wire::ResourceVector::new(1_000, 1_024, 0, 0))?,
            );
            let service = WorkerService::with_clock(&fixture, &fixture, &fixture, gate,
                LeaseDuration::new(Duration::from_secs(30))?,
                Duration::from_secs(5), crate::clock::SystemClock)?;
            let outcome = service.handle(&catalogue, ResourceClass::Causal, command, &binding).await;
            let state = fixture.state()?;
            if rejected {
                assert!(matches!(outcome, Err(WorkerServiceError::Authorization(_))));
                assert_eq!(state.calls, ["strict_resume"]);
                assert!(state.published.is_empty());
            } else if skipped {
                assert_eq!(outcome?, DeliveryOutcome::Completed);
                assert!(!state.causal_failed);
                let (wire, _) = state.completed.as_ref().ok_or("missing signed abstention")?;
                let body: Value = serde_json::from_str(wire)?;
                assert_eq!(body.pointer("/output/data"), Some(&temporal_skip));
            } else if causal_receipt == CausalReceiptTiming::Absent {
                assert!(matches!(outcome, Err(WorkerServiceError::CessationUnconfirmed)));
                assert!(!state.causal_failed);
                assert!(state.completed.is_none());
                assert_eq!(state.published, [WorkerDestination::Lineage]);
            } else {
                assert_eq!(outcome?, DeliveryOutcome::FailurePublished);
                assert!(state.causal_failed);
                assert_eq!(state.published, [
                    WorkerDestination::Lineage, WorkerDestination::DeadLetter, WorkerDestination::Lineage
                ]);
            }
            let dispatches = state.calls.iter().filter(|&&call| call == "compute").count();
            assert_eq!(dispatches, usize::from(causal_receipt != CausalReceiptTiming::BeforeDispatch));
            Ok(())
        }).await?;
    }
    Ok(())
}

#[tokio::test]
async fn lost_lease_drops_queued_dispatch_before_the_runtime_can_start()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture.hold_queued_execution.store(true, Ordering::Relaxed);
    with_test_gateway(&fixture, |gate| async {
        let catalogue = published_catalogue()
            .map_err(|error| io::Error::other(error.to_string()))?;
        let command =
            command().map_err(|error| io::Error::other(error.to_string()))?;
        attest_fixture_input(&fixture, &command)?;
        let binding = ScientificBinding::new(
            command.identity().clone(),
            RuntimeName::try_from("embed")?,
            RuntimeName::try_from("approved-profile")?,
            Requirements::try_from(
                vision_orchestration::wire::ResourceVector::new(
                    1_000, 1_024, 0, 0,
                ),
            )?,
        );
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_millis(10),
            crate::clock::SystemClock,
        )?;
        let outcome = tokio::time::timeout(
            Duration::from_secs(1),
            service.handle(&catalogue, ResourceClass::Gpu, command, &binding),
        )
        .await?;

        assert!(matches!(
            outcome,
            Err(WorkerServiceError::Ledger(LedgerError::LeaseLost))
        ));
        assert!(fixture.runtime_queued.load(Ordering::Relaxed));
        assert!(fixture.runtime_dropped.load(Ordering::Relaxed));
        let state = fixture.state()?;
        assert!(!state.calls.contains(&"compute"));
        assert_eq!(state.published, [WorkerDestination::Lineage]);
        Ok(())
    })
    .await
}

async fn with_test_gateway<F, Application>(
    fixture: &Fixture,
    application: F,
) -> Result<(), TestError>
where
    F: FnOnce(GolPublicationGate<GatewayGolClient>) -> Application,
    Application: Future<Output = Result<(), TestError>>,
{
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let origin = format!("http://{}", listener.local_addr()?);
    let key_path = std::env::temp_dir()
        .join(format!("vision-fixture-{}.key", Uuid::new_v4()));
    std::fs::write(&key_path, [0; 32])?;
    let gate = GatewayGolClient::new(&origin, key_path.clone())
        .map(GolPublicationGate::new);
    let (close, shutdown) = oneshot::channel();

    let (application, server) = tokio::join!(
        async {
            let result = match gate {
                Ok(gate) => application(gate).await,
                Err(error) => Err(error.into()),
            };
            drop(close);
            result
        },
        serve_gateway(listener, fixture, shutdown),
    );
    std::fs::remove_file(key_path)?;
    server?;
    application
}

async fn serve_gateway(
    listener: TcpListener,
    fixture: &Fixture,
    mut shutdown: oneshot::Receiver<()>,
) -> Result<(), TestError> {
    loop {
        tokio::select! {
            _ = &mut shutdown => return Ok(()),
            accepted = listener.accept() => {
                let (stream, _) = accepted?;
                gateway_exchange(stream, fixture).await?;
            }
        }
    }
}

async fn gateway_exchange(
    stream: TcpStream,
    fixture: &Fixture,
) -> Result<(), TestError> {
    let mut stream = BufReader::new(stream);
    let mut size = None;
    loop {
        let mut line = String::new();
        if stream.read_line(&mut line).await? == 0 {
            return Err("incomplete test HTTP request".into());
        }
        if line == "\r\n" {
            break;
        }
        if let Some(length) =
            line.to_ascii_lowercase().strip_prefix("content-length:")
        {
            size = Some(length.trim().parse::<usize>()?);
        }
    }
    let size = size
        .filter(|size| *size <= 72 * 1024)
        .ok_or("invalid test HTTP body length")?;
    let mut body = vec![0; size];
    stream.read_exact(&mut body).await?;
    let response =
        fixture.gateway_response(&serde_json::from_slice(&body)?)?;
    if response.is_null() {
        return Ok(());
    }
    let response = response.to_string();
    let reply = format!(
        "HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{response}",
        response.len(),
    );
    stream.get_mut().write_all(reply.as_bytes()).await?;
    Ok(())
}

#[tokio::test]
async fn resolver_entry_requires_exact_attestation_before_ledger_access()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    with_test_gateway(&fixture, |gate| async {
        let identity = PublicationId::new("tenant", "mail", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")?;
        let artifact = "a".repeat(64);
        let definition = json!({
            "sources": [{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
            "pipeline": [{
                "step":"lookup", "type":"algorithm", "input_from":["mail"],
                "capability_id":"fixture.algorithm.lookup", "capability_version":"1.0.0",
                "capability_binding":{"artifact_sha256":artifact,"projection_version":1,
                    "input_path":"record.raw_payload.query","output_key":"lookup"},
                "resource_resolver": {
                    "capability_id":"fixture.resource.search", "capability_version":"1.0.0"
                },
                "params":{"gol_transfer_symbol_key":"mail::Document"}
            }]
        });
        let publication = Publication::from_runtime_definition(
            identity.clone(),
            &serde_json::to_vec(&definition)?,
        )?;
        let binding = ScientificBinding::plugin_algorithm(
            &publication,
            RuntimeName::try_from("lookup".to_owned())?,
            RuntimeName::try_from("cpu".to_owned())?,
            Requirements::try_from(vision_orchestration::wire::ResourceVector::new(1_000, 1_024, 0, 0))?,
            &artifact,
        )?;
        let catalogue = PublicationCatalog::new([publication])?;
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5), crate::clock::SystemClock)?;
        let wire = json!({
            "schema_version":1,
            "event_id":"51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
            "correlation_id":"7ff83e87-5017-40f3-b3d7-048ad68c89cd",
            "causation_id":"7ff83e87-5017-40f3-b3d7-048ad68c89cd",
            "occurred_at":"2026-12-05T10:00:00Z", "tenant_id":"tenant",
            "pipeline":identity.execution_identity(), "step":"lookup",
            "step_type":"algorithm", "resource_class":"cpu",
            "lineage":"server-proof", "attributes":{"source_id":"mail"},
            "payload":{"record":{"storage_path":"s3://lake/tenant/raw/file","tenant_id":"tenant","raw_payload":{"query":"expected"}}}
        });
        let decode = |value: &Value| -> Result<_, TestError> {
            Ok(PipelineCommand::decode(&serde_json::to_vec(value)?)?)
        };
        let genuine = decode(&wire)?;
        attest_fixture_input(&fixture, &genuine)?;
        let verified = service
            .handle(&catalogue, ResourceClass::Cpu, genuine, &binding)
            .await;
        assert!(matches!(verified, Err(WorkerServiceError::UnsupportedStep)),
            "An exact digest must be verified before classifying the missing resolver runtime: {verified:?}");

        *fixture.attested_input.lock().map_err(|_| LedgerError::Storage)? = None;
        for explicit_false in [false, true] {
            fixture.explicit_unverified_input.store(explicit_false, Ordering::Relaxed);
            let unsigned = service
                .handle(&catalogue, ResourceClass::Cpu, decode(&wire)?, &binding)
                .await;
            assert!(matches!(
                unsigned,
                Err(WorkerServiceError::Authorization(GolError::Denied))
            ), "Missing digest verification must deny before ledger access: {unsigned:?}");
        }
        attest_fixture_input(&fixture, &decode(&wire)?)?;

        let mut tampered = wire;
        let record = tampered
            .pointer_mut("/payload/record/raw_payload")
            .and_then(Value::as_object_mut)
            .ok_or("Missing fixture payload")?;
        record.insert("query".to_owned(), json!("altered"));
        let denied = service
            .handle(&catalogue, ResourceClass::Cpu, decode(&tampered)?, &binding)
            .await;
        assert!(matches!(denied, Err(WorkerServiceError::Authorization(GolError::Denied))));
        assert_eq!(fixture.state()?.calls, ["authorize_lookup"; 4]);
        Ok(())
    })
    .await
}

#[tokio::test]
async fn neutral_algorithm_dispatches_only_the_approved_data_projection()
-> Result<(), TestError> {
    let identity = PublicationId::new(
        "tenant",
        "mail",
        "0123456789abcdef0123456789abcdef",
    )?;
    let artifact = "a".repeat(64);
    let publication = Publication::from_runtime_definition(
        identity.clone(),
        &serde_json::to_vec(&json!({
            "sources":[{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
            "pipeline":[{"step":"count","type":"algorithm","input_from":["mail"],
                "capability_id":"signalprobe.algorithm.count","capability_version":"7.2.1",
                "capability_binding":{"artifact_sha256":artifact,"projection_version":1,
                    "input_path":"record.raw_payload.content","output_key":"count"},
                "params":{"gol_transfer_symbol_key":"mail::Document"}}]
        }))?,
    )?;
    let binding = ScientificBinding::plugin_algorithm(
        &publication,
        RuntimeName::try_from("count")?,
        RuntimeName::try_from("isolated-test-profile")?,
        Requirements::try_from(
            vision_orchestration::wire::ResourceVector::new(1000, 4096, 0, 0),
        )?,
        &artifact,
    )?;
    let catalogue = PublicationCatalog::new([publication])?;
    let record = json!({
        "storage_path":"s3://lake/tenant/raw/file","tenant_id":"tenant",
        "raw_payload":{"content":"one two","credentials":"never dispatched"}
    });
    let wire = json!({
        "schema_version":1,"event_id":"51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
        "correlation_id":"7ff83e87-5017-40f3-b3d7-048ad68c89cd","occurred_at":"2026-12-05T10:00:00Z",
        "tenant_id":"tenant","pipeline":identity.execution_identity(),"step":"count",
        "step_type":"algorithm","resource_class":"cpu","lineage":"server-proof",
        "payload":{"record":record}
    });
    let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
    let fixture = Fixture::default();
    with_test_gateway(&fixture, |gate| async {
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;
        let unsigned = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
        let denied = service
            .handle(&catalogue, ResourceClass::Cpu, unsigned, &binding)
            .await;
        assert!(matches!(
            denied,
            Err(WorkerServiceError::Authorization(GolError::Denied))
        ));
        attest_fixture_input(&fixture, &command)?;
        let mut tampered = wire;
        *tampered
            .pointer_mut("/payload/record/raw_payload/content")
            .ok_or("Missing input")? = json!("substituted");
        let tampered =
            PipelineCommand::decode(&serde_json::to_vec(&tampered)?)?;
        let denied = service
            .handle(&catalogue, ResourceClass::Cpu, tampered, &binding)
            .await;
        assert!(matches!(
            denied,
            Err(WorkerServiceError::Authorization(GolError::Denied))
        ));
        assert_eq!(fixture.state()?.calls, ["authorize_lookup"; 2]);
        let completed = service
            .handle(&catalogue, ResourceClass::Cpu, command, &binding)
            .await?;
        assert_eq!(completed, DeliveryOutcome::Completed);
        let state = fixture.state()?;
        assert!(state.calls.contains(&"plugin_compute"));
        assert!(!state.calls.contains(&"compute"));

        let (wire, _) = state
            .completed
            .as_ref()
            .ok_or("missing signed plugin result")?;
        let result: Value = serde_json::from_str(wire)?;
        assert_eq!(
            result.get("output").and_then(|output| output.get("record")),
            Some(&record)
        );
        assert_eq!(
            result
                .get("output")
                .and_then(|output| output.get("algorithm_results")),
            Some(&json!({"count":{"words":2}}))
        );
        Ok(())
    })
    .await
}

#[tokio::test]
async fn indirect_inference_rechecks_live_source_before_model_dispatch()
-> Result<(), TestError> {
    let fixture = Fixture::default();
    fixture
        .revoke_transfer_symbol
        .store(true, Ordering::Relaxed);
    let command =
        command().map_err(|error| io::Error::other(error.to_string()))?;
    let graph = json!({
        "sources":[{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
        "pipeline":[
            {"step":"prepare","type":"forward","input_from":["mail"],
             "params":{"gol_transfer_symbol_key":"mail::Document"}},
            {"step":"embed","type":"inference","input_from":["prepare"],
             "model":"encoder","params":{"gol_transfer_symbol_key":"mail::Document"}},
            {"step":"classify","type":"route","routing":"slm","input_from":["prepare"],
             "params":{"gol_transfer_symbol_key":"mail::Document"},
             "branches":{"legal":["yes"],"archive":["no"]}},
            {"step":"yes","type":"sink","input_from":["classify"]},
            {"step":"no","type":"sink","input_from":["classify"]}
        ]
    });
    let publication = Publication::from_runtime_definition(
        command.identity().clone(),
        &serde_json::to_vec(&graph)?,
    )?;
    let requirements = Requirements::try_from(
        vision_orchestration::wire::ResourceVector::new(1_000, 1_024, 0, 0),
    )?;
    let slm = ScientificBinding::slm_route(
        &publication,
        RuntimeName::try_from("classify")?,
        RuntimeName::try_from("approved-profile")?,
        requirements,
    )?;
    let catalogue = PublicationCatalog::new([publication])?;
    with_test_gateway(&fixture, |gate| async {
        let mut parent = serde_json::to_value(&command)?;
        *parent.get_mut("step").ok_or("missing step")? = json!("prepare");
        *parent.get_mut("step_type").ok_or("missing type")? = json!("forward");
        *parent.get_mut("resource_class").ok_or("missing lane")? =
            json!("cpu");
        parent
            .pointer_mut("/payload/record")
            .and_then(Value::as_object_mut)
            .ok_or("missing record")?
            .insert("raw_payload".into(), json!({"content":"approved"}));
        let parent = PipelineCommand::decode(&serde_json::to_vec(&parent)?)?;
        let admitted = admit_command(&catalogue, &parent, ResourceClass::Cpu)?;
        let output = parent.payload().clone();
        let result = ResultEvent::completed(&parent, Duration::ZERO, output)?;
        let mut children = result.successors(&admitted)?;
        let [child, route] = children.as_mut_slice() else {
            return Err("expected both consumers".into());
        };
        route.release("server-proof".into())?;
        let mut altered_route = serde_json::to_value(route)?;
        child.release("server-proof".into())?;
        let child_wire = serde_json::to_value(child)?;
        let binding = ScientificBinding::new(
            command.identity().clone(),
            RuntimeName::try_from("embed")?,
            RuntimeName::try_from("approved-profile")?,
            Requirements::try_from(
                vision_orchestration::wire::ResourceVector::new(
                    1_000, 1_024, 0, 0,
                ),
            )?,
        );
        let service = WorkerService::with_clock(
            &fixture,
            &fixture,
            &fixture,
            gate,
            LeaseDuration::new(Duration::from_secs(30))?,
            Duration::from_secs(5),
            crate::clock::SystemClock,
        )?;
        let decode = |body: &Value| -> Result<PipelineCommand, TestError> {
            Ok(PipelineCommand::decode(&serde_json::to_vec(body)?)?)
        };
        let mut altered = child_wire.clone();
        for body in [&mut altered, &mut altered_route] {
            *body
                .pointer_mut("/payload/record/raw_payload/content")
                .ok_or("missing inline input")? = json!("forged");
        }
        let stored = result.body().to_string();
        for (parent, body) in [
            (None, &child_wire),
            (Some((stored.clone(), None)), &child_wire),
            (Some((stored.clone(), Some(CHECKPOINT.into()))), &altered),
        ] {
            fixture.state()?.parent = parent;
            let denied = service
                .handle(
                    &catalogue,
                    ResourceClass::Gpu,
                    decode(body)?,
                    &binding,
                )
                .await;
            assert!(matches!(denied, Err(WorkerServiceError::InvalidResult)));
            assert_eq!(
                fixture.state()?.calls,
                ["authorize_lookup", "lookup_parent"]
            );
            fixture.state()?.calls.clear();
        }
        let denied = service
            .handle(
                &catalogue,
                ResourceClass::Cpu,
                decode(&altered_route)?,
                &slm,
            )
            .await;
        assert!(matches!(denied, Err(WorkerServiceError::InvalidResult)));
        assert_eq!(
            fixture.state()?.calls,
            ["authorize_lookup", "lookup_parent"]
        );
        fixture.state()?.calls.clear();
        let denied = service
            .handle(&catalogue, ResourceClass::Gpu, command, &binding)
            .await;
        assert!(matches!(denied, Err(WorkerServiceError::InvalidResult)));
        assert_eq!(fixture.state()?.calls, ["authorize_lookup"]);
        fixture.state()?.calls.clear();
        let denied = service
            .handle(
                &catalogue,
                ResourceClass::Gpu,
                decode(&child_wire)?,
                &binding,
            )
            .await;
        assert!(matches!(
            denied,
            Err(WorkerServiceError::Authorization(GolError::Denied))
        ));
        assert_eq!(
            fixture.state()?.calls,
            [
                "authorize_lookup",
                "lookup_parent",
                "lookup_completed",
                "resume",
                "open"
            ]
        );
        fixture
            .revoke_transfer_symbol
            .store(false, Ordering::Relaxed);
        let accepted = service
            .handle(
                &catalogue,
                ResourceClass::Gpu,
                decode(&child_wire)?,
                &binding,
            )
            .await?;
        assert_eq!(accepted, DeliveryOutcome::Completed);
        let replay = service
            .handle(
                &catalogue,
                ResourceClass::Gpu,
                decode(&child_wire)?,
                &binding,
            )
            .await?;
        assert_eq!(replay, DeliveryOutcome::Replayed);
        let denied = service
            .handle(
                &catalogue,
                ResourceClass::Gpu,
                decode(&altered)?,
                &binding,
            )
            .await;
        assert!(matches!(denied, Err(WorkerServiceError::InvalidResult)));
        let state = fixture.state()?;
        assert_eq!(state.calls.iter().filter(|&&c| c == "compute").count(), 1);
        assert!(
            state
                .calls
                .ends_with(&["authorize_lookup", "lookup_parent"])
        );
        Ok(())
    })
    .await
}

#[tokio::test]
async fn typed_plugin_rejects_bad_inputs_before_dispatch_and_bad_proposals_before_sealing()
-> Result<(), TestError> {
    use galadril_registry::gol::projection::ProjectionApproval;
    let identity = PublicationId::new(
        "tenant",
        "mail",
        "0123456789abcdef0123456789abcdef",
    )?;
    let artifact = "a".repeat(64);
    let approval = || {
        serde_json::from_value::<ProjectionApproval>(json!({
            "schema":r#"module fixture.linkage version "1.0.0"; refine Percent = i64[0..100] @label(Public) @requires(transfer);"#,
            "input_port":"Percent","read":"Percent","write":"Percent","output_port":"Percent"
        }))
    };
    let profile = approval()?.compile().ok_or("missing profile")?;
    let publication = Publication::from_runtime_definition(
        identity.clone(),
        &serde_json::to_vec(&json!({
            "sources":[{"id":"mail","topic":"raw","schema_path":"mail.avsc"}],
            "pipeline":[{"step":"count","type":"algorithm","input_from":["mail"],
                "capability_id":"signalprobe.algorithm.count","capability_version":"7.2.1",
                "capability_binding":{"artifact_sha256":artifact,"projection_version":2,
                    "input_path":"record.raw_payload.content","output_key":"count","gol_projection_sha256":profile.pin()},
                "ontology_required":true,"params":{"gol_transfer_symbol_key":"mail::Document"}}]
        }))?,
    )?;
    let binding = ScientificBinding::plugin_algorithm_with_projection(
        &publication,
        RuntimeName::try_from("count")?,
        RuntimeName::try_from("isolated-test-profile")?,
        Requirements::try_from(
            vision_orchestration::wire::ResourceVector::new(1000, 4096, 0, 0),
        )?,
        &artifact,
        Some(approval()?),
    )?;
    let catalogue = PublicationCatalog::new([publication])?;
    for (input, reply, dispatched, accepted) in [
        (-1, 5, false, false),
        (1, 101, true, false),
        (0, 100, true, true),
    ] {
        let fixture = Fixture {
            typed_io: Some((input, reply)),
            ..Fixture::default()
        };
        let wire = json!({
            "schema_version":1,"event_id":"51bfe5cd-5d50-4490-bb92-4ecfe01d0d83",
            "correlation_id":"7ff83e87-5017-40f3-b3d7-048ad68c89cd","occurred_at":"2026-12-05T10:00:00Z",
            "tenant_id":"tenant","pipeline":identity.execution_identity(),"step":"count",
            "step_type":"algorithm","resource_class":"cpu","lineage":"server-proof",
            "payload":{"record":{"storage_path":"s3://lake/tenant/raw/file","tenant_id":"tenant",
                "raw_payload":{"content":input,"credentials":"never dispatched"}}}
        });
        let command = PipelineCommand::decode(&serde_json::to_vec(&wire)?)?;
        attest_fixture_input(&fixture, &command)?;
        with_test_gateway(&fixture, |gate| async {
            let service = WorkerService::with_clock(
                &fixture,
                &fixture,
                &fixture,
                gate,
                LeaseDuration::new(Duration::from_secs(30))?,
                Duration::from_secs(5),
                crate::clock::SystemClock,
            )?;
            let result = service
                .handle(&catalogue, ResourceClass::Cpu, command, &binding)
                .await?;
            assert_eq!(
                result,
                if accepted {
                    DeliveryOutcome::Completed
                } else {
                    DeliveryOutcome::FailurePublished
                }
            );
            let state = fixture.state()?;
            assert_eq!(state.calls.contains(&"plugin_compute"), dispatched);
            assert_eq!(
                state.calls.contains(&"rejected_projection"),
                !accepted
            );
            assert_eq!(state.completed.is_some(), accepted);
            assert_eq!(state.issued.is_some(), accepted);
            Ok(())
        })
        .await?;
    }
    Ok(())
}
