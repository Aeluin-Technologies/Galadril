//! Private Gateway checkpoint requests bound to an exact broker command.

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use uuid::Uuid;

use super::{
    Admission, AdmittedGolCommand, GolError, GolTransferScope,
    MAX_LINEAGE_BYTES, Resource, Rpc, Transport, open, valid_bounded_text,
};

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

#[derive(Deserialize)]
struct LookupResponse {
    allowed: bool,
}

#[derive(Deserialize)]
struct IssueResponse {
    checkpoint: String,
}

pub(super) async fn lookup(
    gateway: &impl Transport,
    scope: &GolTransferScope,
    command: CheckpointCommand<'_>,
) -> Result<(), GolError> {
    let result: LookupResponse = gateway
        .post(
            Rpc::CheckpointLookup,
            &LookupBody {
                checkpoint_action: "authorize_lookup",
                command: CommandBody {
                    resource: &scope.resource,
                    command_id: command.command_id,
                },
                lineage: command.lineage,
            },
        )
        .await?;
    if !result.allowed {
        return Err(GolError::Denied);
    }

    Ok(())
}

pub(super) async fn issue(
    gateway: &impl Transport,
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
        .post(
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
    gateway: &impl Transport,
    scope: GolTransferScope,
    command: CheckpointCommand<'_>,
    result_hash: [u8; 32],
    checkpoint: &str,
) -> Result<AdmittedGolCommand, GolError> {
    GolCheckpoint::validate(checkpoint)?;
    let result: super::ResumedAdmission = gateway
        .post(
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
