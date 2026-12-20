//! One approved algorithm per ephemeral generation. The execution service
//! receives an opaque transcript. Vision alone knows the scientific protocol.
use std::collections::HashMap;
use std::num::NonZeroU64;
use std::path::Path;
use std::sync::Mutex;
use std::time::Duration;

use galadril_execution_protocol::client::{Client, configured_endpoint};
use galadril_execution_protocol::proto::Demand;
use galadril_execution_protocol::sealed::Permit;
use galadril_vision::ArtifactDigest;
use serde_json::json;
use vision_orchestration::supervisor::Supervisor;
use vision_orchestration::wire::{
    Operation, Outcome, Request, Response, RuntimeName, WorkerId,
};

use crate::{
    ConfigurationError, PluginLaunch, RunResult, RuntimeConfig,
    RuntimeDispatchError as Failure, WorkerInvocation, WorkerReply,
};

const FRAME: usize = 1024 * 1024;

/// A published capability and the independent issuer permission for it.
struct Deployment {
    launch: PluginLaunch,
    permit: Permit,
}

/// Vision's local accounting remains charged on cancellation or uncertain RPC.
pub(super) struct RemotePlugin {
    client: Client,
    deployments: HashMap<RuntimeName, Deployment>,
    reservations: Mutex<Supervisor>,
    timeout: Duration,
}

/// Match the entire published capability before sending any data to the pool.
fn accepts(
    launch: &PluginLaunch,
    invocation: &WorkerInvocation,
    approved: &ArtifactDigest,
) -> bool {
    &launch.artifact.artifact_sha256 == approved &&
        launch.step.as_str() == invocation.entrypoint.as_str() &&
        invocation.input.get("plugin_binding") ==
            Some(&json!({
                "capability_id":launch.capability_id,"capability_version":launch.capability_version,
                "publication_sha256":launch.publication_sha256,"artifact_sha256":approved,
            }))
}

/// Correlation records remain local. The pool sees only bounded bytes.
struct Transcript {
    requests: Vec<Request>,
    bytes: Vec<u8>,
}

impl Transcript {
    /// Encode the four operations for a fresh, never shared worker generation.
    fn new(worker: WorkerId, call: WorkerInvocation) -> RunResult<Self> {
        let operations = [
            Operation::Start {
                worker,
                profile: call.affinity.profile().clone().into(),
                resources: call.requirements,
            },
            Operation::Load {
                worker,
                model: call.affinity.model().clone().into(),
            },
            Operation::Execute {
                worker,
                entrypoint: call.entrypoint.into_runtime_name(),
                input: call.input,
            },
            Operation::Destroy { worker },
        ];
        let mut bytes = Vec::new();
        let mut requests = Vec::with_capacity(4);
        for (index, operation) in operations.into_iter().enumerate() {
            let id = NonZeroU64::try_from(u64::try_from(index)? + 1)?;
            let request = Request::new(id, operation);
            let start = bytes.len();
            serde_json::to_writer(&mut bytes, &request)?;
            if bytes.len() - start > FRAME {
                return Err(ConfigurationError::Document.into());
            }
            bytes.push(b'\n');
            requests.push(request);
        }
        Ok(Self { requests, bytes })
    }

    /// Reject truncated, unsolicited and mismatched frames before projection.
    fn decode(
        requests: &[Request],
        bytes: &[u8],
    ) -> Result<WorkerReply, Failure> {
        let mut frames = bytes
            .strip_suffix(b"\n")
            .ok_or(Failure::Unavailable)?
            .split(|b| *b == b'\n');
        let mut result = None;
        for request in requests {
            let frame = frames
                .next()
                .filter(|line| line.len() <= FRAME)
                .ok_or(Failure::Unavailable)?;
            let outcome = Response::decode(frame)
                .and_then(|r| r.correlate(request))
                .map_err(|_| Failure::Unavailable)?;
            match outcome {
                Outcome::Ack => {},
                Outcome::Result { output } => {
                    result = Some(WorkerReply::from(output))
                },
                _ => return Err(Failure::Unavailable),
            }
        }
        if frames.next().is_some() {
            return Err(Failure::Unavailable);
        }
        result.ok_or(Failure::Unavailable)
    }
}

impl RemotePlugin {
    /// Consume trusted settings at startup. No program, layout or host
    /// environment from the publication is forwarded to the service.
    pub(super) async fn connect(
        settings: RuntimeConfig,
        launches: HashMap<RuntimeName, &PluginLaunch>,
    ) -> RunResult<Self> {
        settings.check_execution_service()?;
        let (supervisor, timeout) = settings.execution_limits();
        let mut deployments = HashMap::with_capacity(launches.len());
        for (name, launch) in launches {
            let permit = Permit::load(&launch.artifact.permit)?;
            deployments.insert(
                name,
                Deployment {
                    launch: launch.clone(),
                    permit,
                },
            );
        }
        let client = Client::connect(
            &configured_endpoint()?,
            "vision",
            "sealed.v1",
            Path::new("/run/credentials/caller-vision"),
        )
        .await?;
        Ok(Self {
            client,
            deployments,
            reservations: Mutex::new(supervisor),
            timeout,
        })
    }

    /// Admit after Registry and GOL checks. An interrupted future never
    /// reclaims local capacity without an authenticated remote receipt.
    pub(super) async fn run(
        &self,
        call: WorkerInvocation,
        approved: &ArtifactDigest,
    ) -> Result<WorkerReply, Failure> {
        let deployment = self
            .deployments
            .get(call.affinity.profile().as_str())
            .filter(|d| accepts(&d.launch, &call, approved))
            .ok_or(Failure::Unavailable)?;
        let tenant = call.affinity.tenant().as_str().to_owned();
        let (cpu, memory) = call
            .requirements
            .native_limits()
            .ok_or(Failure::Unavailable)?;
        let demand = Demand {
            cpu_millis: u64::from(cpu),
            memory_bytes: memory,
            scratch_bytes: 0,
        };
        let artifact = pin(approved.as_str())?;
        let publication = pin(&deployment.launch.publication_sha256)?;
        let worker = {
            let mut supervisor = self
                .reservations
                .lock()
                .map_err(|_| Failure::CessationUnconfirmed)?;
            let id = supervisor
                .reserve(call.affinity.clone(), call.requirements)
                .map_err(|_| Failure::Backpressure)?;
            supervisor
                .quarantine(id)
                .map_err(|_| Failure::CessationUnconfirmed)?;
            id
        };
        let prepared =
            Transcript::new(worker, call).ok().and_then(|transcript| {
                let grant = deployment
                    .permit
                    .bind(
                        "vision",
                        &tenant,
                        artifact,
                        publication,
                        demand,
                        &transcript.bytes,
                    )
                    .ok()?;
                Some((transcript, grant))
            });
        let Some((transcript, grant)) = prepared else {
            // Preparation failed before dispatch. No RPC owns this generation.
            self.release(worker)?;
            return Err(Failure::Unavailable);
        };
        let response = tokio::time::timeout(
            self.timeout,
            self.client.run(&tenant, grant, transcript.bytes),
        )
        .await
        .map_err(|_| Failure::CessationUnconfirmed)?
        .map_err(|_| Failure::CessationUnconfirmed)?;
        self.release(worker)?;
        Transcript::decode(&transcript.requests, &response)
    }

    /// Discharge one generation only after non-dispatch or verified
    /// completion.
    fn release(&self, worker: WorkerId) -> Result<(), Failure> {
        self.reservations
            .lock()
            .map_err(|_| Failure::CessationUnconfirmed)?
            .confirm_terminated(worker)
            .map_err(|_| Failure::CessationUnconfirmed)
    }

    /// A shutdown with outstanding calls must surface as unconfirmed.
    pub(super) fn shutdown(&self) -> RunResult {
        if self.reservations.lock().is_ok_and(|s| s.is_drained()) {
            Ok(())
        } else {
            Err(ConfigurationError::UnconfirmedShutdown.into())
        }
    }
}

/// Parse an existing canonical publication or artifact identity.
fn pin(value: &str) -> Result<[u8; 32], Failure> {
    let mut bytes = [0; 32];
    hex::decode_to_slice(value, &mut bytes)
        .map_err(|_| Failure::Unavailable)?;
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use serde_json::{Value, json};
    use vision_orchestration::model::{
        Affinity, Requirements, ResourceVector,
    };

    use super::{
        ArtifactDigest, PluginLaunch, RunResult, RuntimeName, Transcript,
        WorkerId, WorkerInvocation, accepts, pin,
    };

    /// Build the same correlation and capability identity as a published step.
    fn binding() -> RunResult<(WorkerInvocation, PluginLaunch)> {
        bound_invocation(&"a".repeat(64), "/approved")
    }

    /// Keep publication and invocation identities synchronized for both
    /// fixtures.
    fn bound_invocation(
        pin: &str,
        permit: &str,
    ) -> RunResult<(WorkerInvocation, PluginLaunch)> {
        let launch = PluginLaunch {
            artifact: serde_json::from_value(
                json!({"artifact_sha256":pin,"permit":permit}),
            )?,
            step: RuntimeName::try_from("count_words")?,
            capability_id: "signalprobe.algorithm.count".into(),
            capability_version: "7.2.1".into(),
            publication_sha256: "b".repeat(64),
        };
        let call = WorkerInvocation {
            affinity: Affinity::new(
                "one".try_into()?,
                "binding".try_into()?,
                "signalprobe".try_into()?,
                "no-model".try_into()?,
            ),
            requirements: Requirements::try_from(ResourceVector::new(
                500, 268435456, 0, 0,
            ))?,
            entrypoint: launch.step.clone().into(),
            input: serde_json::from_value(json!({"plugin_binding":{
                "capability_id":launch.capability_id,"capability_version":launch.capability_version,
                "publication_sha256":launch.publication_sha256,"artifact_sha256":launch.artifact.artifact_sha256
            },"data":"one two","parameters":{}}))?,
        };
        Ok((call, launch))
    }

    /// The ordinary test has no permit. Docker repeats this exact test with
    /// a published Signalprobe binary, independent credentials and a real
    /// slot.
    #[tokio::test]
    async fn sealed_invocation_requires_a_deployment_and_a_receipt()
    -> RunResult {
        let limits = json!({"cpu_millis":500,"memory_bytes":268435456_u64,"gpu_millis":0,"vram_bytes":0});
        let settings = serde_json::from_value(json!({
            "mode":"execution", "args":[], "environment":{},
            "capacity":limits, "tenant_capacity":limits, "worker_limit":1,
            "queue_capacity":1,"idle_seconds":10,"lifecycle_seconds":30,"execution_seconds":15
        }))?;
        let connected = std::env::var("SIGNALPROBE_QUALIFICATION")
            .is_ok_and(|flag| flag == "1");
        let (call, launch) = if connected {
            let pin = std::fs::read_to_string("/run/credentials/artifact")?;
            bound_invocation(&pin, "/run/credentials/permit.json")?
        } else {
            binding()?
        };
        let deployments = std::collections::HashMap::from([(
            RuntimeName::try_from("signalprobe")?,
            &launch,
        )]);
        let connection =
            super::RemotePlugin::connect(settings, deployments).await;
        if !connected {
            assert!(connection.is_err());
            return Ok(());
        }
        let plugin = connection?;
        let response = plugin
            .run(call, &launch.artifact.artifact_sha256)
            .await
            .map_err(|_| super::ConfigurationError::Document)?;
        let result = response.into_object();
        assert_eq!(
            result.get("output"),
            Some(&json!({"proposal":{"words":2}}))
        );
        plugin.shutdown()?;
        println!("Signalprobe reservation retired");
        Ok(())
    }

    /// The publication and requested entrypoint must both match the lease.
    #[test]
    fn changed_publication_artifact_and_entrypoint_are_rejected() -> RunResult
    {
        let (mut call, mut launch) = binding()?;
        let pin_a = launch.artifact.artifact_sha256.clone();
        assert_eq!(pin(pin_a.as_str()).ok(), Some([0xaa; 32]));
        assert!(pin("1234").is_err());
        assert!(accepts(&launch, &call, &pin_a));
        assert!(!accepts(
            &launch,
            &call,
            &ArtifactDigest::try_from("b".repeat(64))?
        ));
        launch.publication_sha256 = "c".repeat(64);
        assert!(!accepts(&launch, &call, &pin_a));
        launch.publication_sha256 = "b".repeat(64);
        call.entrypoint = RuntimeName::try_from("other")?.into();
        assert!(!accepts(&launch, &call, &pin_a));
        assert!(
            Requirements::try_from(ResourceVector::new(500, 4096, 1, 1))?
                .native_limits()
                .is_none()
        );
        Ok(())
    }

    /// Require exactly four correlated replies before publishing any result.
    #[test]
    fn truncated_extra_reordered_or_malformed_replies_never_project()
    -> RunResult {
        let (call, _) = binding()?;
        let worker: WorkerId = serde_json::from_value(json!(
            "00000000-0000-4000-8000-000000000001"
        ))?;
        let transcript = Transcript::new(worker, call)?;
        let frames = std::str::from_utf8(&transcript.bytes)?
            .lines()
            .map(serde_json::from_str::<Value>)
            .collect::<Result<Vec<_>, _>>()?;
        assert_eq!(frames.len(), 4);
        for (frame, kind) in
            frames.iter().zip(["start", "load", "execute", "destroy"])
        {
            assert_eq!(
                frame.pointer("/operation/type").and_then(Value::as_str),
                Some(kind)
            );
            assert_eq!(
                frame.pointer("/operation/worker"),
                Some(&json!(worker))
            );
        }
        let ack = |id: u8| {
            format!(
                "{}\n",
                json!({"version":1,"id":id,"outcome":{"type":"ack"}})
            )
        };
        let result = format!(
            "{}\n",
            json!({"version":1,"id":3,"outcome":{"type":"result","output":{"words":2}}})
        );
        let body = format!("{}{}{}", ack(1), ack(2), result);
        let full = format!("{body}{}", ack(4));
        let decode = |input: &str| {
            Transcript::decode(&transcript.requests, input.as_bytes())
        };
        assert_eq!(
            decode(&full)
                .ok()
                .and_then(|r| r.into_object().remove("words")),
            Some(json!(2))
        );
        for bad in [
            body,
            full.trim_end().to_owned(),
            format!("{full}{}", ack(5)),
            full.replacen(&ack(1), &ack(2), 1),
            full.replace(&result, &ack(3)),
            String::from("invalid\n"),
        ] {
            assert!(decode(&bad).is_err());
        }
        Ok(())
    }
}
