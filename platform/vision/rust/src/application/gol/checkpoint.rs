//! Private Gateway checkpoint requests bound to an exact broker command.

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use uuid::Uuid;

use super::{
    Admission, AdmittedGolCommand, GolError, GolTransferScope,
    MAX_LINEAGE_BYTES, Resource, Rpc, open, valid_bounded_text,
};
use crate::authorization::AuthorizationPort;
use crate::command_input::CommandInputDigest;
use crate::ledger::{NativeAuthorization, NativePreparationCapability};
use crate::publication::PublicationId;

const MAX_CHECKPOINT_BYTES: usize = 64 * 1024;

#[derive(Clone, Copy)]
pub(crate) struct CheckpointCommand<'a> {
    command_id: Uuid,
    lineage: &'a str,
}

impl<'a> CheckpointCommand<'a> {
    pub(crate) fn new(
        command_id: Uuid,
        lineage: &'a str,
    ) -> Result<Self, GolError> {
        if command_id.is_nil() ||
            !valid_bounded_text(lineage, MAX_LINEAGE_BYTES)
        {
            return Err(GolError::Invalid);
        }

        Ok(Self {
            command_id,
            lineage,
        })
    }
}

#[derive(Clone, Copy)]
pub(crate) struct NativeRecoveryRequest<'a> {
    pub(crate) command: CheckpointCommand<'a>,
    pub(crate) input_digest: CommandInputDigest,
    pub(crate) attempt: u32,
    pub(crate) capability: NativePreparationCapability,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct NativeRunning<'a> {
    lineage: &'a str,
    input_digest: CommandInputDigest,
    attempt: u32,
    capability: &'static str,
}

impl<'a> NativeRecoveryRequest<'a> {
    pub(super) fn running(self) -> NativeRunning<'a> {
        NativeRunning {
            lineage: self.command.lineage,
            input_digest: self.input_digest,
            attempt: self.attempt,
            capability: self.capability.as_str(),
        }
    }
}

pub(crate) struct VerifiedInputDigest {
    digest: CommandInputDigest,
    scope: [u8; 32],
}

impl VerifiedInputDigest {
    pub(crate) fn for_command(
        self,
        publication: &PublicationId,
        step: &str,
        command_id: Uuid,
    ) -> Option<[u8; 32]> {
        let scope = verified_input_scope(
            publication.tenant_id(),
            publication.pipeline_id(),
            publication.revision_id(),
            step,
            command_id,
        );
        (scope == self.scope).then(|| self.digest.bytes())
    }
}

fn verified_input_scope(
    tenant: &str,
    pipeline: &str,
    revision: &str,
    step: &str,
    command_id: Uuid,
) -> [u8; 32] {
    let mut hash = Sha256::new();
    // These validated identifiers cannot contain NUL.
    for component in [tenant, pipeline, revision, step] {
        hash.update(component.as_bytes());
        hash.update([0]);
    }
    hash.update(command_id.as_bytes());
    hash.finalize().into()
}

pub(crate) struct GolCheckpoint(String);

impl GolCheckpoint {
    pub(crate) fn as_str(&self) -> &str {
        &self.0
    }

    fn validate(value: &str) -> Result<(), GolError> {
        if !valid_bounded_text(value, MAX_CHECKPOINT_BYTES) {
            return Err(GolError::Invalid);
        }

        Ok(())
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct CommandBody<'a> {
    #[serde(flatten)]
    resource: &'a Resource,
    command_id: Uuid,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct LookupBody<'a> {
    checkpoint_action: &'static str,
    #[serde(flatten)]
    command: CommandBody<'a>,
    lineage: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    input_digest: Option<CommandInputDigest>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct IssueBody<'a> {
    checkpoint_action: &'static str,
    #[serde(flatten)]
    command: CommandBody<'a>,
    admission: &'a Admission,
    context_id: &'a str,
    result_hash: [u8; 32],
    transfer_target: &'a str,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct RestoreBody<'a> {
    checkpoint_action: &'static str,
    #[serde(flatten)]
    command: CommandBody<'a>,
    checkpoint: &'a str,
    command_proof_hash: [u8; 32],
    result_hash: [u8; 32],
    transfer_target: &'a str,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct NativeSealBody<'a> {
    checkpoint_action: &'static str,
    #[serde(flatten)]
    command: CommandBody<'a>,
    input_digest: CommandInputDigest,
    attempt: u32,
    capability: &'static str,
    command_proof_hash: [u8; 32],
    native_authorization: &'a str,
    result_hash: [u8; 32],
    transfer_target: &'a str,
}

pub(super) async fn seal_native(
    gateway: &impl AuthorizationPort,
    scope: &GolTransferScope,
    request: NativeRecoveryRequest<'_>,
    result_hash: [u8; 32],
    authorization: &NativeAuthorization,
) -> Result<GolCheckpoint, GolError> {
    let response: IssueResponse = gateway
        .request(
            Rpc::CheckpointSealNative,
            &NativeSealBody {
                checkpoint_action: "seal_native_recovery",
                command: CommandBody {
                    resource: &scope.resource,
                    command_id: request.command.command_id,
                },
                input_digest: request.input_digest,
                attempt: request.attempt,
                capability: request.capability.as_str(),
                command_proof_hash: Sha256::digest(
                    request.command.lineage.as_bytes(),
                )
                .into(),
                native_authorization: authorization.as_str(),
                result_hash,
                transfer_target: &scope.target,
            },
        )
        .await?;
    GolCheckpoint::validate(&response.checkpoint)
        .map_err(|_| GolError::Unavailable)?;
    Ok(GolCheckpoint(response.checkpoint))
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct LookupResponse {
    allowed: bool,
    #[serde(default)]
    input_verified: bool,
}

#[derive(Deserialize)]
struct IssueResponse {
    checkpoint: String,
}

pub(super) async fn lookup(
    gateway: &impl AuthorizationPort,
    scope: &GolTransferScope,
    command: CheckpointCommand<'_>,
    input_digest: Option<CommandInputDigest>,
) -> Result<Option<VerifiedInputDigest>, GolError> {
    let result: LookupResponse = gateway
        .request(
            Rpc::CheckpointLookup,
            &LookupBody {
                checkpoint_action: "authorize_lookup",
                command: CommandBody {
                    resource: &scope.resource,
                    command_id: command.command_id,
                },
                lineage: command.lineage,
                input_digest,
            },
        )
        .await?;
    if !result.allowed || (result.input_verified && input_digest.is_none()) {
        return Err(GolError::Denied);
    }

    Ok(input_digest
        .filter(|_| result.input_verified)
        .map(|digest| {
            let resource = &scope.resource;
            let scope = verified_input_scope(
                &resource.tenant_id,
                &resource.pipeline_id,
                &resource.pipeline_revision_id,
                &resource.block_id,
                command.command_id,
            );
            VerifiedInputDigest { digest, scope }
        }))
}

pub(super) async fn issue(
    gateway: &impl AuthorizationPort,
    admitted: &AdmittedGolCommand,
    command: CheckpointCommand<'_>,
    result_hash: [u8; 32],
) -> Result<GolCheckpoint, GolError> {
    if admitted.publish_only {
        return Err(GolError::Denied);
    }
    let scope = &admitted.scope;
    let lease =
        open(gateway, scope, &admitted.admission, Some(&scope.target)).await?;
    let result: IssueResponse = gateway
        .request(
            Rpc::CheckpointIssue,
            &IssueBody {
                checkpoint_action: "issue",
                command: CommandBody {
                    resource: &scope.resource,
                    command_id: command.command_id,
                },
                admission: &admitted.admission,
                context_id: &lease.context_id,
                result_hash,
                transfer_target: &scope.target,
            },
        )
        .await?;
    GolCheckpoint::validate(&result.checkpoint)
        .map_err(|_| GolError::Unavailable)?;

    Ok(GolCheckpoint(result.checkpoint))
}

pub(super) async fn restore(
    gateway: &impl AuthorizationPort,
    scope: GolTransferScope,
    command: CheckpointCommand<'_>,
    result_hash: [u8; 32],
    checkpoint: &str,
) -> Result<AdmittedGolCommand, GolError> {
    GolCheckpoint::validate(checkpoint)?;
    let result: super::ResumedAdmission = gateway
        .request(
            Rpc::CheckpointRestore,
            &RestoreBody {
                checkpoint_action: "restore",
                command: CommandBody {
                    resource: &scope.resource,
                    command_id: command.command_id,
                },
                checkpoint,
                command_proof_hash: Sha256::digest(command.lineage.as_bytes())
                    .into(),
                result_hash,
                transfer_target: &scope.target,
            },
        )
        .await?;
    let admission = Admission::parse(&result.admission)
        .map_err(|_| GolError::Unavailable)?;

    Ok(AdmittedGolCommand {
        scope,
        admission,
        publish_only: true,
    })
}
