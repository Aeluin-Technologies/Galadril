//! Durable stage provenance stays distinct from a revocable release permit.

use std::collections::{BTreeMap, BTreeSet};
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::time::Instant;

use anyhow::{Context, Result, ensure};
use galadril_ontology::authorization::ExecutionContext;
use galadril_registry::proto::GetGolBindingRequest;
use sha2::{Digest, Sha256};

use super::super::receipts::{
    CommandHandoff, Dependency, LineageOrigin, StageCheckpointBinding,
    StageCheckpointEvidence,
};
use super::super::runtime::{
    IssueCheckpointRequest, ProjectionDigest, RestoreCheckpointRequest,
    ResumeRequest, ResumeResponse, RuntimeError, StageCheckpointRequest,
    StageCheckpointResponse,
};
use super::{
    DependencyAuthority, GolService, Lease, ResumeAuthority, ResumedScope,
    ResumedWorker, SealedStage, Worker, record_generation_pins, worker_origin,
    worker_runtime_failure,
};

impl GolService {
    /// Handles private requests that only authorize lookup, seal a result,
    /// or restore a sealed publication context.
    pub(crate) async fn runtime_checkpoint(
        &self,
        request: StageCheckpointRequest,
    ) -> Result<StageCheckpointResponse, RuntimeError> {
        let result = match request {
            StageCheckpointRequest::AuthorizeLookup(request) => self
                .authorize_checkpoint_lookup(request)
                .await
                .map(|input_verified| StageCheckpointResponse::Lookup {
                    allowed: true,
                    input_verified: input_verified.then_some(true),
                }),
            StageCheckpointRequest::SealNativeRecovery(request) => {
                self.seal_native_recovery(request).await.map(|checkpoint| {
                    StageCheckpointResponse::Issue { checkpoint }
                })
            },
            StageCheckpointRequest::Issue(request) => self
                .issue_worker_checkpoint(request)
                .await
                .map(|checkpoint| StageCheckpointResponse::Issue {
                    checkpoint,
                }),
            StageCheckpointRequest::Restore(request) => self
                .restore_worker_checkpoint(request)
                .await
                .map(|admission| {
                    StageCheckpointResponse::Restore(ResumeResponse {
                        admission,
                    })
                }),
        };
        result.map_err(|error| {
            let reason = worker_runtime_failure(&error);
            tracing::warn!(
                event.name = "gol.worker.checkpoint.denied",
                ?reason
            );
            reason
        })
    }

    async fn authorize_checkpoint_lookup(
        &self,
        request: ResumeRequest,
    ) -> Result<bool> {
        let mut receipt = self.command_lineage(&request)?;
        let input_verified = receipt.verify_lookup_input(
            &request.block_id,
            request.command_id,
            request.input_digest,
        )?;
        let origin = receipt.lineage.context("GOL lineage unavailable")?;
        let command = origin
            .handoff
            .as_ref()
            .context("Signed stage unavailable")?;
        let mut authority = self
            .resume_authority(&request.tenant_id, &origin, &receipt.flow)
            .await?;
        self.verify_checkpoint_state(
            &mut authority,
            &origin,
            command,
            &mut receipt.dependencies,
            None,
            request.projection_publication_sha256.as_ref(),
        )
        .await?;

        Ok(input_verified)
    }

    async fn issue_worker_checkpoint(
        &self,
        request: IssueCheckpointRequest,
    ) -> Result<String> {
        let worker = self.worker(
            &request.admission,
            &request.tenant_id,
            &request.source_object_id,
        )?;
        let resumed =
            worker.resume.as_ref().context("Signed stage unavailable")?;
        ensure!(
            resumed.exact_handoff &&
                resumed.command_id == request.command_id &&
                resumed.pipeline == request.pipeline_id &&
                resumed.revision == request.pipeline_revision_id &&
                resumed.block == request.block_id,
            "GOL checkpoint command unavailable"
        );

        // An incomplete effect owns this gate. Failure or expiry poisons the
        // worker before it can be sealed.
        let _boundary = self.worker_boundary(&worker).await?;
        ensure!(
            worker.accepts_checkpoint(
                &request.context_id,
                &request.transfer_target
            )?,
            "GOL Native checkpoint binding unavailable"
        );
        let lease = checkpoint_lease(&worker, &request)?;
        if lease.projection.is_some() {
            self.recheck_effect_binding(&request.tenant_id, &lease)
                .await?;
        }
        self.verify_worker(&worker, &request.pipeline_id).await?;
        if lease.binding_pipeline != lease.pipeline {
            self.verify_pipeline_execute(&worker, &lease.binding_pipeline)
                .await?;
        }
        let dependencies = self
            .recheck_dependencies(&worker, &mut BTreeMap::new(), None)
            .await?;
        ensure!(
            !worker.invalid.load(Ordering::Acquire) &&
                Instant::now() < worker.expires,
            "GOL checkpoint calculation unavailable"
        );
        let mut sealed = worker
            .sealed
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL checkpoint unavailable"))?;
        if let Some(existing) = sealed.as_ref() {
            ensure!(
                existing.projection == lease.projection,
                RuntimeError::Denied
            );
            return Ok(existing.checkpoint.clone());
        }

        let flow = worker.admission.context.current_label()?;
        let command = CommandHandoff {
            block_id: request.block_id.clone(),
            command_id: request.command_id,
            input_digest: None,
        };
        let mut origin =
            worker_origin(&worker, &lease, &worker.admission.actor)?;
        origin.handoff = Some(command.clone());
        let checkpoint = self
            .backend()?
            .signer
            .as_ref()
            .context("GOL checkpoint signing unavailable")?
            .issue_stage_checkpoint(
                &StageCheckpointBinding {
                    projection_publication_sha256: lease
                        .projection
                        .as_ref()
                        .map(ProjectionDigest::as_str),
                    tenant: &request.tenant_id,
                    source: &request.source_object_id,
                    pipeline: &request.pipeline_id,
                    revision: &request.pipeline_revision_id,
                    command: &command,
                    command_proof_hash: resumed.proof_hash,
                    result_hash: request.result_hash,
                    transfer_target: &request.transfer_target,
                },
                &StageCheckpointEvidence {
                    origin: &origin,
                    flow: &flow,
                    dependencies: &dependencies,
                },
            )?;

        ensure!(
            !worker.invalid.load(Ordering::Acquire) &&
                Instant::now() < worker.expires,
            "GOL checkpoint calculation unavailable"
        );
        *sealed = Some(SealedStage {
            projection: lease.projection.clone(),
            result_hash: request.result_hash,
            transfer_target: request.transfer_target,
            checkpoint: checkpoint.clone(),
        });
        Ok(checkpoint)
    }

    async fn restore_worker_checkpoint(
        &self,
        request: RestoreCheckpointRequest,
    ) -> Result<String> {
        let command = CommandHandoff {
            block_id: request.block_id,
            command_id: request.command_id,
            input_digest: None,
        };
        let mut checkpoint = self
            .backend()?
            .signer
            .as_ref()
            .context("GOL checkpoint signing unavailable")?
            .verify_stage_checkpoint(
                &request.checkpoint,
                &StageCheckpointBinding {
                    projection_publication_sha256: request
                        .projection_publication_sha256
                        .as_ref()
                        .map(ProjectionDigest::as_str),
                    tenant: &request.tenant_id,
                    source: &request.source_object_id,
                    pipeline: &request.pipeline_id,
                    revision: &request.pipeline_revision_id,
                    command: &command,
                    command_proof_hash: request.command_proof_hash,
                    result_hash: request.result_hash,
                    transfer_target: &request.transfer_target,
                },
            )?;
        let origin = checkpoint.origin;
        let mut authority = self
            .resume_authority(&request.tenant_id, &origin, &checkpoint.flow)
            .await?;
        self.verify_checkpoint_state(
            &mut authority,
            &origin,
            &command,
            &mut checkpoint.dependencies,
            Some(&request.transfer_target),
            request.projection_publication_sha256.as_ref(),
        )
        .await?;

        let mut key = Sha256::new();
        key.update(b"galadril.gol.stage-resume.v1");
        key.update(request.checkpoint.as_bytes());
        self.admit_resumed(ResumedWorker {
            authority,
            scope: ResumedScope {
                key: key.finalize().into(),
                command_id: request.command_id,
                proof_hash: request.command_proof_hash,
                exact_handoff: true,
                producer: None,
                pipeline: request.pipeline_id,
                revision: request.pipeline_revision_id,
                block: command.block_id,
            },
            dependencies: checkpoint.dependencies,
            pins: origin.pins,
            source_marker: origin.source_marker,
            sealed: Some(SealedStage {
                projection: request.projection_publication_sha256,
                result_hash: request.result_hash,
                transfer_target: request.transfer_target,
                checkpoint: request.checkpoint,
            }),
        })
    }

    pub(super) async fn verify_checkpoint_state(
        &self,
        authority: &mut ResumeAuthority,
        origin: &LineageOrigin,
        command: &CommandHandoff,
        dependencies: &mut BTreeSet<Dependency>,
        target: Option<&str>,
        projection: Option<&ProjectionDigest>,
    ) -> Result<()> {
        let actor = &authority.actor;
        let binding = self
            .registry
            .clone()
            .get_gol_binding(super::binding_request(
                GetGolBindingRequest {
                    tenant_id: actor.tenant.to_string(),
                    pipeline_id: origin.pipeline_id.clone(),
                    pipeline_revision_id: origin.pipeline_revision_id.clone(),
                    block_id: command.block_id.clone(),
                },
                projection,
            ))
            .await
            .context("GOL checkpoint binding unavailable")?
            .into_inner();
        ensure!(
            binding.head_revision_id == origin.pipeline_revision_id &&
                ProjectionDigest::matches(projection, &binding),
            "GOL checkpoint publication unavailable"
        );
        if binding.pipeline_id != origin.pipeline_id {
            self.verify_actor_execute(
                actor,
                &authority.facts,
                &binding.pipeline_id,
            )
            .await?;
        }
        let backend = self.backend()?;
        let archive = backend
            .open(
                &actor.tenant,
                &binding.ontology_id,
                Some(&binding.generation),
            )
            .await?;
        let provenance = archive
            .provenance()
            .context("GOL checkpoint binding unavailable")?;
        ensure!(
            provenance.source_revision.as_ref() == binding.source_revision &&
                target.is_none_or(|target| binding
                    .symbols
                    .iter()
                    .any(|key| key == target)),
            "GOL checkpoint binding unavailable"
        );
        let mut pins = origin.pins.clone();
        record_generation_pins(
            &mut pins,
            std::iter::once((binding.ontology_id, binding.generation)).chain(
                provenance.dependencies.iter().map(|(name, generation)| {
                    (name.to_string(), generation.to_string())
                }),
            ),
        )?;
        ensure!(
            target.is_none() || pins == origin.pins,
            "GOL checkpoint pins unavailable"
        );
        self.recheck_checkpoint_dependencies(authority, dependencies)
            .await
    }

    async fn recheck_checkpoint_dependencies(
        &self,
        authority: &mut ResumeAuthority,
        dependencies: &mut BTreeSet<Dependency>,
    ) -> Result<()> {
        let actor = &authority.actor;
        let state = Arc::new(ExecutionContext::from_inputs(
            &actor.principal(),
            actor.clearance.clone(),
            authority.input.flow.clone(),
        )?);
        let added = self
            .recheck_dependency_set(
                DependencyAuthority {
                    actor,
                    calculation: &state,
                    facts: &authority.facts,
                },
                dependencies,
                &mut BTreeMap::new(),
                None,
            )
            .await?;
        ensure!(
            super::detached_budget(dependencies, &added),
            RuntimeError::Denied
        );
        dependencies.extend(added);
        authority.input.flow = state.current_label()?;

        Ok(())
    }
}

fn checkpoint_lease(
    worker: &Worker,
    request: &IssueCheckpointRequest,
) -> Result<Arc<Lease>> {
    ensure!(
        worker
            .sealed
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL checkpoint unavailable"))?
            .as_ref()
            .is_none_or(|sealed| {
                sealed.result_hash == request.result_hash &&
                    sealed.transfer_target == request.transfer_target
            }),
        "GOL checkpoint result unavailable"
    );

    let lease = worker
        .leases
        .lock()
        .map_err(|_| anyhow::anyhow!("GOL checkpoint unavailable"))?
        .get(&request.context_id)
        .cloned()
        .context("GOL checkpoint calculation unavailable")?;
    ensure!(
        lease.pipeline == request.pipeline_id &&
            lease.revision == request.pipeline_revision_id &&
            lease.block == request.block_id &&
            lease.targets.contains(&request.transfer_target),
        "GOL checkpoint binding unavailable"
    );
    Ok(lease)
}

/// Retains an expired worker while its effect owner still holds the gate.
pub(super) fn worker_is_retained(worker: &Worker, now: Instant) -> bool {
    now < worker.expires || worker.gate.try_lock().is_err()
}

/// Keeps one effect owner for a command when its signed stage is restored.
pub(super) fn current_admission(
    entries: &mut BTreeMap<String, Arc<Worker>>,
    pending: &ResumedWorker,
    now: Instant,
) -> Result<Option<String>> {
    let mut retired = Vec::new();
    for (token, worker) in entries.iter() {
        let Some(scope) = &worker.resume else {
            continue;
        };
        if scope.command_id != pending.scope.command_id ||
            scope.block != pending.scope.block ||
            scope.revision != pending.scope.revision ||
            scope.pipeline != pending.scope.pipeline ||
            worker.admission.actor.tenant != pending.authority.actor.tenant ||
            worker.admission.input.source_object_id !=
                pending.authority.input.source_object_id
        {
            continue;
        }

        let sealed = worker
            .sealed
            .lock()
            .map_err(|_| anyhow::anyhow!("GOL checkpoint unavailable"))?;
        let same_authority = worker
            .matches_background(&pending.authority.facts) &&
            worker.admission.actor.clearance ==
                pending.authority.actor.clearance &&
            worker.admission.actor.subject_id ==
                pending.authority.actor.subject_id &&
            worker.admission.actor.issuer == pending.authority.actor.issuer &&
            worker.admission.input.revision ==
                pending.authority.input.revision &&
            worker.source_marker == pending.source_marker;
        match (pending.sealed.as_ref(), sealed.as_ref()) {
            (None, _) if scope.key == pending.scope.key => {
                ensure!(
                    !worker.invalid.load(Ordering::Acquire) &&
                        now < worker.expires,
                    "GOL admission unavailable"
                );
                if same_authority {
                    return Ok(Some(token.clone()));
                }
                let _drained = worker
                    .gate
                    .try_lock()
                    .map_err(|_| RuntimeError::Unavailable)?;
                ensure!(
                    sealed.is_none() && worker.accepts_effect(false)?,
                    RuntimeError::Denied
                );
                worker.invalid.store(true, Ordering::Release);
                retired.push(token.clone());
            },
            (None, None)
                if !scope.exact_handoff && !pending.scope.exact_handoff => {},
            (Some(expected), Some(existing))
                if existing.checkpoint == expected.checkpoint &&
                    existing.projection == expected.projection =>
            {
                // Do not admit a competing release while an earlier
                // broker effect with the same ledger record is unresolved.
                let _drained = worker
                    .gate
                    .try_lock()
                    .map_err(|_| RuntimeError::Unavailable)?;
                if same_authority &&
                    !worker.invalid.load(Ordering::Acquire) &&
                    now < worker.expires
                {
                    worker
                        .admission
                        .context
                        .include_input(&pending.authority.input.flow)?;
                    drop(
                        worker.retain_dependencies(
                            pending.dependencies.clone(),
                        )?,
                    );
                    return Ok(Some(token.clone()));
                }
                worker.invalid.store(true, Ordering::Release);
                retired.push(token.clone());
            },
            _ => anyhow::bail!("GOL stage ownership unavailable"),
        }
    }

    for token in retired {
        entries.remove(&token);
    }

    Ok(None)
}
