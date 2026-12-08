//! Operator admission ingress for preissued, exact scheduled command proofs.

use std::collections::HashMap;
use std::fs::File;
use std::future::{Future, ready};
use std::io::Read;
use std::num::NonZeroUsize;
use std::path::Path;

use chrono::{DateTime, Utc};
use serde::Deserialize;
use uuid::Uuid;

use crate::domain::schedule::{ScheduledInstant, StepId, TargetId};
use crate::execution_policy::ExecutionCommandId;
use crate::gol::source_object_id;
use crate::publication::PublicationId;
use crate::schedule::{
    ScheduleError, ScheduledAdmissionProvider, ScheduledAuthorization,
    ScheduledOccurrence, occurrence_ids,
};

/// An opt-in file of already-issued Gateway proofs, indexed by exact command.
///
/// The file belongs to trusted operator configuration. The issuer must have
/// obtained each exact handoff from Gateway through an already authorized
/// release. The file grants no authority by itself. Dispatch asks Gateway to
/// verify the signature, exact handoff, current actor, source and publication.
/// A missing entry conveys no decision and remains eligible for bounded
/// replay. Unattended issuance requires a separately revocable Gateway grant
/// bound to the actor, immutable source, publication, targets and replay slot.
pub struct ScheduledProofFile {
    proofs: HashMap<ExecutionCommandId, ExactProof>,
}

impl ScheduledProofFile {
    /// Loads a bounded JSON file with a single "proofs" array.
    ///
    /// Each entry supplies tenant_id, pipeline_id, revision_id, step,
    /// scheduled_for, command_id, storage_uri, lineage and an optional target.
    /// The trusted raw bucket comes from service configuration.
    ///
    /// # Errors
    ///
    /// Rejects unreadable inputs, invalid JSON, duplicate commands, and
    /// entries whose source scope or recomputed command identity differs.
    pub fn load(
        path: &Path,
        raw_bucket: &str,
        max_bytes: NonZeroUsize,
    ) -> Result<Self, ScheduleError> {
        if !path.metadata().is_ok_and(|metadata| metadata.is_file()) {
            return Err(ScheduleError::ProofFile);
        }
        let file = File::open(path).map_err(|_| ScheduleError::ProofFile)?;
        Self::from_reader(file, raw_bucket, max_bytes)
    }

    fn from_reader(
        reader: impl Read,
        raw_bucket: &str,
        max_bytes: NonZeroUsize,
    ) -> Result<Self, ScheduleError> {
        if !(3..=63).contains(&raw_bucket.len()) ||
            !raw_bucket.bytes().all(|byte| {
                byte.is_ascii_lowercase() ||
                    byte.is_ascii_digit() ||
                    matches!(byte, b'-' | b'.')
            })
        {
            return Err(ScheduleError::ProofFile);
        }
        let read_limit = u64::try_from(max_bytes.get())
            .ok()
            .and_then(|limit| limit.checked_add(1))
            .ok_or(ScheduleError::ProofFile)?;
        let mut bytes = Vec::new();
        reader
            .take(read_limit)
            .read_to_end(&mut bytes)
            .map_err(|_| ScheduleError::ProofFile)?;
        if bytes.len() > max_bytes.get() {
            return Err(ScheduleError::ProofFile);
        }

        let manifest: ProofManifest = serde_json::from_slice(&bytes)
            .map_err(|_| ScheduleError::ProofFile)?;
        let mut proofs = HashMap::with_capacity(manifest.proofs.len());
        for entry in manifest.proofs {
            let (id, proof) = entry.validate(raw_bucket)?;
            if proofs.insert(id, proof).is_some() {
                return Err(ScheduleError::ProofFile);
            }
        }

        Ok(Self { proofs })
    }

    fn find(
        &self,
        identity: &PublicationId,
        step: &StepId,
        target: Option<&TargetId>,
        scheduled_for: ScheduledInstant,
        command_id: ExecutionCommandId,
    ) -> Option<&ScheduledAuthorization> {
        let proof = self.proofs.get(&command_id)?;
        if &proof.identity != identity ||
            &proof.step != step ||
            proof.target.as_ref() != target ||
            proof.scheduled_for != scheduled_for
        {
            return None;
        }

        Some(&proof.authorization)
    }
}

impl ScheduledAdmissionProvider for ScheduledProofFile {
    fn admission(
        &self,
        occurrence: &ScheduledOccurrence<'_>,
    ) -> impl Future<
        Output = Result<Option<ScheduledAuthorization>, ScheduleError>,
    > + Send {
        let (step, target, instant, command) = occurrence.exact_coordinates();
        let selected = self
            .find(occurrence.publication(), step, target, instant, command)
            .cloned();
        ready(
            selected
                .map(Some)
                .ok_or(ScheduleError::AuthorizationUnavailable),
        )
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ProofManifest {
    proofs: Vec<ProofEntry>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ProofEntry {
    tenant_id: String,
    pipeline_id: String,
    revision_id: String,
    step: String,
    target: Option<String>,
    scheduled_for: DateTime<Utc>,
    command_id: Uuid,
    storage_uri: String,
    lineage: String,
}

struct ExactProof {
    identity: PublicationId,
    step: StepId,
    target: Option<TargetId>,
    scheduled_for: ScheduledInstant,
    authorization: ScheduledAuthorization,
}

impl ProofEntry {
    fn validate(
        self,
        raw_bucket: &str,
    ) -> Result<(ExecutionCommandId, ExactProof), ScheduleError> {
        let identity = PublicationId::new(
            &self.tenant_id,
            &self.pipeline_id,
            &self.revision_id,
        )
        .map_err(|_| ScheduleError::ProofFile)?;
        let step = StepId::try_from(self.step)
            .map_err(|_| ScheduleError::ProofFile)?;
        let target = self
            .target
            .map(TargetId::parse)
            .transpose()
            .map_err(|_| ScheduleError::ProofFile)?;
        let scheduled_for = ScheduledInstant::parse(self.scheduled_for)
            .map_err(|_| ScheduleError::ProofFile)?;
        let (_, expected_id) = occurrence_ids(
            &identity,
            step.as_str(),
            target.as_ref().map(TargetId::as_str),
            scheduled_for.utc(),
        );
        let bucket = self
            .storage_uri
            .strip_prefix("s3://")
            .and_then(|address| address.split_once('/'))
            .map(|(bucket, _)| bucket);
        if self.command_id != expected_id || bucket != Some(raw_bucket) {
            return Err(ScheduleError::ProofFile);
        }
        source_object_id(&self.storage_uri, identity.tenant_id())
            .map_err(|_| ScheduleError::ProofFile)?;
        let authorization =
            ScheduledAuthorization::new(self.storage_uri, self.lineage)
                .map_err(|_| ScheduleError::ProofFile)?;
        let proof = ExactProof {
            identity,
            step,
            target,
            scheduled_for,
            authorization,
        };

        Ok((expected_id.into(), proof))
    }
}

#[cfg(test)]
#[path = "../../../tests/unit/schedule/proofs.rs"]
mod tests;
