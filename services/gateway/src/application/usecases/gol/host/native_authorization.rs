//! Preserve the complete IFC context of a Native computation for exact replay.

use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::Instant;

use anyhow::{Context, Result, ensure};
use galadril_ontology::authorization::Flow;
use galadril_registry::proto::GetRuntimePipelineRequest;
use serde::Deserialize;
use sha2::{Digest, Sha256};

use super::super::receipts::{
    CommandHandoff, NativeAuthorizationBinding, NativeCapability,
    StageCheckpointBinding, StageCheckpointEvidence,
};
use super::super::runtime::{
    BeginEffects, NativeRunning, ResumeRequest, RuntimeError,
    SealNativeRecoveryRequest,
};
use super::checkpoint::worker_is_retained;
use super::{
    EffectHistory, GolService, Lease, SealedStage, Worker, worker_origin,
};

pub(super) struct NativeRunningAttestation<'a> {
    request: &'a BeginEffects,
    input: &'a NativeRunning,
    pub(super) target: &'a str,
    proof_hash: [u8; 32],
    command: CommandHandoff,
}

impl NativeRunningAttestation<'_> {
    pub(super) fn reservation<'a>(
        &self,
        request_hash: [u8; 32],
        authorization: &'a str,
    ) -> crate::application::ports::gol_native_settlements::NativePermitReservation<'a>
    where
        Self: 'a,
{
        crate::application::ports::gol_native_settlements::NativePermitReservation {
            tenant: &self.request.tenant_id,
            command: self.command.command_id,
            attempt: self.input.attempt,
            command_proof_hash: self.proof_hash,
            request_hash,
            authorization,
        }
    }
}

pub(super) struct NativeOwnerSeal<'a> {
    pub binding: StageCheckpointBinding<'a>,
    pub authorization_hash: [u8; 32],
    pub evidence: StageCheckpointEvidence<'a>,
}

#[derive(Deserialize)]
struct PublishedPipeline {
    pipeline: Vec<PublishedBlock>,
}

#[derive(Deserialize)]
struct PublishedBlock {
    step: String,
    #[serde(rename = "type")]
    kind: String,
    capability_id: Option<String>,
    routing: Option<String>,
    #[serde(default)]
    params: PublishedParameters,
}

#[derive(Default, Deserialize)]
struct PublishedParameters {
    gol_transfer_symbol_key: Option<String>,
}

impl PublishedPipeline {
    fn check_native(
        &self,
        block: &str,
        capability: NativeCapability,
        target: &str,
    ) -> Result<()> {
        let mut blocks =
            self.pipeline.iter().filter(|step| step.step == block);
        let step = blocks.next().context("GOL Native block unavailable")?;
        let operation = match (step.kind.as_str(), step.routing.as_deref()) {
            ("forward", None) => Some(NativeCapability::Forward),
            ("filter", None) => Some(NativeCapability::Filter),
            ("route", Some("metadata")) => Some(NativeCapability::Metadata),
            _ => None,
        };
        ensure!(
            blocks.next().is_none() &&
                step.capability_id.is_none() &&
                operation == Some(capability) &&
                step.params.gol_transfer_symbol_key.as_deref() ==
                    Some(target),
            "GOL Native block unavailable"
        );
        Ok(())
    }
}

impl GolService {
    /// A Native running notification is the sole, source-bound Kafka transfer
    /// under a confirmed ingress handoff. The boundary caller holds the gate.
    pub(super) async fn check_native_running<'a>(
        &self,
        worker: &'a Worker,
        request: &'a BeginEffects,
        lease: &Lease,
    ) -> Result<Option<NativeRunningAttestation<'a>>> {
        let Some(input) = &request.native_running else {
            return Ok(None);
        };
        let [effect] = request.effects.as_slice() else {
            anyhow::bail!("GOL Native running notification unavailable");
        };
        let scope = worker
            .resume
            .as_ref()
            .context("GOL Native admission unavailable")?;
        let digest: [u8; 32] = Sha256::digest(input.lineage.as_bytes()).into();
        ensure!(
            lease.execution_metadata_opened.load(Ordering::Acquire) &&
                scope.exact_handoff &&
                scope.proof_hash == digest &&
                scope.pipeline == request.pipeline_id &&
                scope.revision == request.pipeline_revision_id &&
                scope.block == request.block_id &&
                !request.select_readable &&
                effect.is_native_running(),
            "GOL Native running notification unavailable"
        );
        let command = self.verify_native_handoff(&ResumeRequest {
            projection_publication_sha256: None,
            tenant_id: request.tenant_id.clone(),
            source_object_id: request.source_object_id.clone(),
            pipeline_id: request.pipeline_id.clone(),
            pipeline_revision_id: request.pipeline_revision_id.clone(),
            block_id: request.block_id.clone(),
            command_id: scope.command_id,
            lineage: input.lineage.clone(),
            require_exact_handoff: true,
            input_digest: Some(input.input_digest),
        })?;
        self.require_published_native(
            &request.tenant_id,
            &scope.pipeline,
            &scope.revision,
            NativeBlock {
                block: &scope.block,
                capability: input.capability,
                target: &effect.target,
            },
        )
        .await?;

        Ok(Some(NativeRunningAttestation {
            request,
            input,
            target: &effect.target,
            proof_hash: digest,
            command,
        }))
    }

    /// The signed snapshot stays private inside the permit until the trusted
    /// broker reports success and Gateway accepts that exact completion.
    pub(super) fn sign_native_running(
        &self,
        worker: &Worker,
        lease: &Lease,
        attestation: &NativeRunningAttestation<'_>,
    ) -> Result<String> {
        let mut origin =
            worker_origin(worker, lease, &worker.admission.actor)?;
        origin.handoff = Some(attestation.command.clone());
        let flow = worker.admission.context.current_label()?;
        let dependencies = worker.dependencies.lock().map_err(|_| {
            anyhow::anyhow!("GOL Native authorization unavailable")
        })?;
        ensure!(
            Instant::now() < worker.expires,
            "GOL Native authorization unavailable"
        );
        self.backend()?
            .signer
            .as_ref()
            .context("GOL provenance unavailable")?
            .issue_native_authorization(
                &NativeAuthorizationBinding {
                    tenant: &attestation.request.tenant_id,
                    source: &attestation.request.source_object_id,
                    pipeline: &lease.pipeline,
                    revision: &lease.revision,
                    command: &attestation.command,
                    command_proof_hash: attestation.proof_hash,
                    attempt: attestation.input.attempt,
                    capability: attestation.input.capability,
                    transfer_target: attestation.target,
                },
                &StageCheckpointEvidence {
                    origin: &origin,
                    flow: &flow,
                    dependencies: &dependencies,
                },
            )
    }

    pub(super) async fn seal_native_recovery(
        &self,
        request: SealNativeRecoveryRequest,
    ) -> Result<String> {
        let proof_hash = request.command_proof_hash;
        let command = CommandHandoff {
            block_id: request.block_id,
            command_id: request.command_id,
            input_digest: Some(request.input_digest),
        };
        let signer = self
            .backend()?
            .signer
            .as_ref()
            .context("GOL provenance unavailable")?;
        let mut authorization = signer.verify_native_authorization(
            &request.native_authorization,
            &NativeAuthorizationBinding {
                tenant: &request.tenant_id,
                source: &request.source_object_id,
                pipeline: &request.pipeline_id,
                revision: &request.pipeline_revision_id,
                command: &command,
                command_proof_hash: proof_hash,
                attempt: request.attempt,
                capability: request.capability,
                transfer_target: &request.transfer_target,
            },
        )?;
        self.require_published_native(
            &request.tenant_id,
            &request.pipeline_id,
            &request.pipeline_revision_id,
            NativeBlock {
                block: &command.block_id,
                capability: request.capability,
                target: &request.transfer_target,
            },
        )
        .await?;
        let mut authority = self
            .resume_authority(
                &request.tenant_id,
                &authorization.origin,
                &authorization.flow,
            )
            .await?;
        self.verify_checkpoint_state(
            &mut authority,
            &authorization.origin,
            &command,
            &mut authorization.dependencies,
            Some(&request.transfer_target),
            None,
        )
        .await?;
        let mut origin = authorization.origin;
        let command = CommandHandoff {
            input_digest: None,
            ..command
        };
        origin.handoff = Some(command.clone());
        let seal = NativeOwnerSeal {
            binding: StageCheckpointBinding {
                projection_publication_sha256: None,
                tenant: &request.tenant_id,
                source: &request.source_object_id,
                pipeline: &request.pipeline_id,
                revision: &request.pipeline_revision_id,
                command: &command,
                command_proof_hash: proof_hash,
                result_hash: request.result_hash,
                transfer_target: &request.transfer_target,
            },
            authorization_hash: Sha256::digest(
                request.native_authorization.as_bytes(),
            )
            .into(),
            evidence: StageCheckpointEvidence {
                origin: &origin,
                flow: &authority.input.flow,
                dependencies: &authorization.dependencies,
            },
        };
        self.seal_live_native_owner(&seal, Instant::now(), |flow| {
            signer.issue_stage_checkpoint(
                &seal.binding,
                &StageCheckpointEvidence {
                    flow,
                    ..seal.evidence
                },
            )
        })
    }

    /// Join freshly authorized flow into the one existing Native owner. A
    /// restart produces only a signed checkpoint and leaves owner allocation
    /// to the ordinary sealed-stage restore gate.
    pub(super) fn seal_live_native_owner(
        &self,
        recovery: &NativeOwnerSeal<'_>,
        now: Instant,
        issue: impl FnOnce(&Flow) -> Result<String>,
    ) -> Result<String> {
        self.workers.permits.reap(now)?;
        let binding = &recovery.binding;
        let owner = {
            let entries = self.workers.entries.lock().map_err(|_| {
                anyhow::anyhow!("GOL Native ownership unavailable")
            })?;
            let mut owners =
                entries.values().filter(|worker| {
                    worker.resume.as_ref().is_some_and(|scope| {
                        scope.command_id == binding.command.command_id &&
                            scope.block == binding.command.block_id &&
                            scope.pipeline == binding.pipeline &&
                            scope.revision == binding.revision
                    }) && worker.admission.actor.tenant.as_ref() ==
                        binding.tenant &&
                        worker.admission.input.source_object_id.as_ref() ==
                            binding.source &&
                        worker_is_retained(worker, now)
                });
            let owner = owners.next().map(Arc::clone);
            ensure!(
                owners.next().is_none(),
                "GOL Native ownership unavailable"
            );
            owner
        };
        let Some(owner) = owner else {
            return issue(recovery.evidence.flow);
        };
        let _boundary = owner
            .gate
            .try_lock()
            .map_err(|_| RuntimeError::Unavailable)?;
        if Instant::now().max(now) >= owner.expires {
            return issue(recovery.evidence.flow);
        }
        owner.seal_recovered_native(recovery, issue)
    }

    fn verify_native_handoff(
        &self,
        request: &ResumeRequest,
    ) -> Result<CommandHandoff> {
        let receipt = self.command_lineage(request)?;
        ensure!(
            receipt.verify_lookup_input(
                &request.block_id,
                request.command_id,
                request.input_digest
            )?,
            "GOL exact Native input unavailable"
        );
        receipt
            .lineage
            .and_then(|origin| origin.handoff)
            .context("GOL Native command unavailable")
    }

    async fn require_published_native(
        &self,
        tenant: &str,
        pipeline: &str,
        revision: &str,
        block: NativeBlock<'_>,
    ) -> Result<()> {
        let response = self
            .registry
            .clone()
            .get_runtime_pipeline(GetRuntimePipelineRequest {
                tenant_id: tenant.to_owned(),
                pipeline_id: pipeline.to_owned(),
                revision_id: revision.to_owned(),
            })
            .await
            .context("GOL Native publication unavailable")?
            .into_inner();
        ensure!(
            response.pipeline_id == pipeline &&
                response.head_revision_id == revision,
            "GOL Native publication unavailable"
        );
        let definition: PublishedPipeline =
            serde_json::from_slice(&response.definition_json)
                .context("GOL Native publication unavailable")?;
        definition.check_native(block.block, block.capability, block.target)
    }
}

impl Worker {
    fn seal_recovered_native(
        &self,
        recovery: &NativeOwnerSeal<'_>,
        issue: impl FnOnce(&Flow) -> Result<String>,
    ) -> Result<String> {
        let binding = &recovery.binding;
        let origin = recovery.evidence.origin;
        ensure!(
            !self.invalid.load(Ordering::Acquire) &&
                self.resume.as_ref().is_some_and(|scope| {
                    scope.exact_handoff &&
                        scope.proof_hash == binding.command_proof_hash
                }) &&
                self.admission.actor.issuer.as_ref() == origin.issuer &&
                self.admission.actor.subject_id.as_ref() ==
                    origin.subject_id &&
                self.admission.input.revision.as_ref() ==
                    origin.source_revision &&
                self.source_marker == origin.source_marker,
            "GOL Native ownership unavailable"
        );
        let mut sealed = self
            .sealed
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL checkpoint unavailable"))?;
        if let Some(existing) = sealed.as_ref() {
            ensure!(
                existing.projection.is_none() &&
                    existing.result_hash == binding.result_hash &&
                    existing.transfer_target == binding.transfer_target,
                "GOL Native result unavailable"
            );
            self.admission
                .context
                .include_input(recovery.evidence.flow)?;
            ensure!(
                Instant::now() < self.expires,
                "GOL Native ownership unavailable"
            );
            return Ok(existing.checkpoint.clone());
        }
        ensure!(
            matches!(
                &*self.effects.lock().map_err(|_| anyhow::anyhow!("GOL effect history unavailable"))?,
                EffectHistory::NativeRunning { transfer_target, authorization_hash, .. }
                    if transfer_target == binding.transfer_target && *authorization_hash == recovery.authorization_hash
            ),
            "GOL Native ownership unavailable"
        );
        self.admission
            .context
            .include_input(recovery.evidence.flow)?;
        drop(
            self.retain_dependencies(recovery.evidence.dependencies.clone())?,
        );
        let checkpoint = issue(&self.admission.context.current_label()?)?;
        ensure!(
            Instant::now() < self.expires,
            "GOL Native ownership unavailable"
        );
        *sealed = Some(SealedStage {
            projection: None,
            result_hash: binding.result_hash,
            transfer_target: binding.transfer_target.to_owned(),
            checkpoint: checkpoint.clone(),
        });
        Ok(checkpoint)
    }
}

struct NativeBlock<'a> {
    block: &'a str,
    capability: NativeCapability,
    target: &'a str,
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn immutable_publication_binds_pure_native_capability_and_transfer_target()
    -> Result<()> {
        let target = "archive::Document";
        let wire = json!({"pipeline": [
            {"step": "selected", "type": "route", "routing": "metadata",
             "params": {"gol_transfer_symbol_key": target}},
            {"step": "scientific", "type": "route", "routing": "slm",
             "params": {"gol_transfer_symbol_key": target}},
            {"step": "plugin", "type": "filter", "capability_id": "custom",
             "params": {"gol_transfer_symbol_key": target}},
            {"step": "ambiguous", "type": "forward", "params": {"gol_transfer_symbol_key": target}},
            {"step": "ambiguous", "type": "forward", "params": {"gol_transfer_symbol_key": target}}
        ]});
        let published: PublishedPipeline = serde_json::from_value(wire)?;
        published.check_native(
            "selected",
            NativeCapability::Metadata,
            target,
        )?;

        for (block, capability, target) in [
            ("selected", NativeCapability::Metadata, "archive::Other"),
            ("selected", NativeCapability::Forward, target),
            ("scientific", NativeCapability::Metadata, target),
            ("plugin", NativeCapability::Filter, target),
            ("ambiguous", NativeCapability::Forward, target),
        ] {
            assert!(
                published.check_native(block, capability, target).is_err()
            );
        }
        Ok(())
    }
}
