//! Worker transport carries intent; all authority remains in the host.

use std::collections::{BTreeMap, BTreeSet};
use std::fmt;

use anyhow::{Context, Result, ensure};
use galadril_ontology::authorization::Operation;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::receipts::{
    AttachmentClaim, CommandHandoff, CommandInputDigest, NativeCapability,
};

/// Payload-free errors prevent disclosure of private dependency metadata.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum RuntimeError {
    Invalid,
    Denied,
    Unavailable,
}

impl fmt::Display for RuntimeError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("GOL operation unavailable")
    }
}
impl std::error::Error for RuntimeError {}

/// A worker's expectation is only a constraint on Registry's live answer.
/// Explicit null, unknown versions and unversioned legacy responses fail
/// closed.
#[derive(Clone, PartialEq, Eq)]
pub(super) struct ProjectionDigest(Box<str>);

impl ProjectionDigest {
    pub(super) fn as_str(&self) -> &str {
        &self.0
    }

    fn parse<'de, D: serde::Deserializer<'de>>(
        input: D,
    ) -> Result<Option<Self>, D::Error> {
        let digest = Box::<str>::deserialize(input)?;
        if !crate::application::ports::capability_activation::valid_release_sha256(&digest) {
            return Err(serde::de::Error::custom("Invalid publication digest"));
        }
        Ok(Some(Self(digest)))
    }

    pub(super) fn matches(
        expected: Option<&Self>,
        binding: &galadril_registry::proto::GolBinding,
    ) -> bool {
        match (
            expected,
            binding.projection_version,
            binding.projection_publication_sha256.as_deref(),
        ) {
            (None, Some(1), None) => true,
            (Some(expected), Some(2), Some(active)) => {
                expected.as_str() == active
            },
            _ => false,
        }
    }
}

/// Authentication, classifications and authority remain host-owned.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct RuntimeRequest {
    #[serde(default, deserialize_with = "ProjectionDigest::parse")]
    pub(super) projection_publication_sha256: Option<ProjectionDigest>,
    pub tenant_id: String,
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    pub block_id: String,
    pub source_object_id: String,
    pub admission: String,
    pub metadata_target: Option<String>,
}

/// A projection can only narrow the immutable binding selected by Registry.
pub(super) fn worker_metadata_targets<'a>(
    binding: &'a BTreeSet<String>,
    requested: Option<&str>,
) -> Result<impl Iterator<Item = &'a String> + use<'a>> {
    let (target, all) = match requested {
        Some(key) => (
            Some(
                binding
                    .get(key)
                    .context("GOL metadata target unavailable")?,
            ),
            None,
        ),
        None => (None, Some(binding.iter())),
    };
    Ok(target.into_iter().chain(all.into_iter().flatten()))
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct ResumeRequest {
    #[serde(default, deserialize_with = "ProjectionDigest::parse")]
    pub(super) projection_publication_sha256: Option<ProjectionDigest>,
    pub tenant_id: String,
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    pub block_id: String,
    pub source_object_id: String,
    pub command_id: uuid::Uuid,
    pub lineage: String,
    #[serde(default)]
    pub require_exact_handoff: bool,
    pub(super) input_digest: Option<CommandInputDigest>,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum PartitionRead {
    Scope,
    Result,
}

/// Only an operation and the live calculation identity cross the worker
/// channel.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct PartitionRequest {
    pub tenant_id: String,
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    pub block_id: String,
    pub source_object_id: String,
    pub admission: String,
    pub context_id: String,
    pub partition_read: PartitionRead,
}

#[derive(Deserialize)]
#[serde(untagged)]
pub(crate) enum RuntimeOpenRequest {
    Open(RuntimeRequest),
    Partition(PartitionRequest),
    Resume(ResumeRequest),
    Checkpoint(StageCheckpointRequest),
}

#[derive(Serialize)]
pub(crate) struct ResumeResponse {
    pub admission: String,
}

/// Completes a calculation's provenance before a durable result is committed.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct IssueCheckpointRequest {
    pub tenant_id: String,
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    pub block_id: String,
    pub source_object_id: String,
    pub admission: String,
    pub context_id: String,
    pub command_id: uuid::Uuid,
    pub result_hash: [u8; 32],
    pub transfer_target: String,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct RestoreCheckpointRequest {
    #[serde(default, deserialize_with = "ProjectionDigest::parse")]
    pub(super) projection_publication_sha256: Option<ProjectionDigest>,
    pub tenant_id: String,
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    pub block_id: String,
    pub source_object_id: String,
    pub command_id: uuid::Uuid,
    pub checkpoint: String,
    pub command_proof_hash: [u8; 32],
    pub result_hash: [u8; 32],
    pub transfer_target: String,
}

/// Exact business input that the ingress had Gateway attest.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(super) struct NativeRunning {
    pub lineage: String,
    pub input_digest: CommandInputDigest,
    /// Exact Kafka attempt, starting at zero.
    pub attempt: u32,
    pub capability: NativeCapability,
}

/// Private recovery may seal the recomputed result for broker release only.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct SealNativeRecoveryRequest {
    pub tenant_id: String,
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    pub block_id: String,
    pub source_object_id: String,
    pub command_id: uuid::Uuid,
    pub(super) input_digest: CommandInputDigest,
    pub(super) capability: NativeCapability,
    /// Exact Kafka attempt, starting at zero.
    pub attempt: u32,
    pub command_proof_hash: [u8; 32],
    pub native_authorization: String,
    pub result_hash: [u8; 32],
    pub transfer_target: String,
}

#[derive(Deserialize)]
#[serde(tag = "checkpointAction", rename_all = "snake_case")]
pub(crate) enum StageCheckpointRequest {
    AuthorizeLookup(ResumeRequest),
    Issue(IssueCheckpointRequest),
    Restore(RestoreCheckpointRequest),
    SealNativeRecovery(SealNativeRecoveryRequest),
}

#[derive(Serialize)]
#[serde(untagged)]
pub(crate) enum StageCheckpointResponse {
    Lookup {
        allowed: bool,
        #[serde(
            rename = "inputVerified",
            skip_serializing_if = "Option::is_none"
        )]
        input_verified: Option<bool>,
    },
    Issue {
        checkpoint: String,
    },
    Restore(ResumeResponse),
}

/// The worker transport represents only intents implemented by the effect
/// host.
#[derive(Clone, Copy, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub(super) enum EffectOperation {
    Read,
    Write,
    Transfer,
}

impl From<EffectOperation> for Operation {
    fn from(operation: EffectOperation) -> Self {
        match operation {
            EffectOperation::Read => Self::Read,
            EffectOperation::Write => Self::Write,
            EffectOperation::Transfer => Self::Transfer,
        }
    }
}

/// Concrete values never occupy the host's reserved schema identity.
#[derive(Deserialize)]
#[serde(try_from = "String")]
struct EffectInstanceId(String);

impl TryFrom<String> for EffectInstanceId {
    type Error = RuntimeError;

    fn try_from(value: String) -> Result<Self, Self::Error> {
        if value.is_empty() || value == "__schema" || value.len() > 256 {
            return Err(RuntimeError::Invalid);
        }

        Ok(Self(value))
    }
}

/// An implicit instance is permitted only for transfer of the admitted source.
pub(super) enum EffectSubject<'a> {
    Concrete(&'a str),
    SourceTransfer,
}

/// Correlates a scoped transfer with a single resource in the admitted
/// primary.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(super) struct RelatedResourceRequest {
    pub symbol: String,
    pub index: usize,
    pub source_key: String,
    pub sha256: String,
    pub receiver: Option<AttachmentCall>,
}

/// The exact one-use transport correlation supplied at effect admission.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(super) struct AttachmentCall {
    pub request_id: String,
    pub deadline_ms: i64,
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum AttachmentReceiverAction {
    Consume,
    Finish,
}

/// Only the dedicated Scribe authentication path may decode this request.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct AttachmentReceiverRequest {
    pub action: AttachmentReceiverAction,
    pub grant: String,
    pub tenant_id: String,
    pub source_key: String,
    pub sha256: String,
    pub mime: String,
    pub request_id: String,
    pub deadline_ms: i64,
}

impl AttachmentReceiverRequest {
    pub(super) fn into_claim(
        self,
    ) -> (AttachmentReceiverAction, String, AttachmentClaim) {
        (
            self.action,
            self.grant,
            AttachmentClaim {
                tenant_id: self.tenant_id,
                source_key: self.source_key,
                sha256: self.sha256,
                mime: self.mime,
                request_id: self.request_id,
                deadline_ms: self.deadline_ms,
            },
        )
    }
}

fn is_sha256(value: &str) -> bool {
    value.len() == 64 &&
        value.bytes().all(|byte| {
            byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
        })
}

impl RelatedResourceRequest {
    fn validate(&self) -> Result<()> {
        ensure!(
            self.index < 32 &&
                (1..=1024).contains(&self.source_key.len()) &&
                is_sha256(&self.sha256),
            RuntimeError::Invalid
        );
        Ok(())
    }
}

/// Every operation in a transaction is checked before any effect begins.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct RequestedEffect {
    pub(super) operation: EffectOperation,
    pub target: String,
    pub destination: String,
    pub purpose: String,
    instance_id: Option<EffectInstanceId>,
    pub proposal: Option<Value>,
    pub receipt: Option<String>,
    pub(super) handoff: Option<CommandHandoff>,
    pub(super) read_fields: Option<Vec<String>>,
    pub(super) related_resource: Option<RelatedResourceRequest>,
    pub(super) embedding_space_id: Option<String>,
}

impl RequestedEffect {
    fn scoped_transfer(&self) -> bool {
        self.related_resource.is_some() || self.embedding_space_id.is_some()
    }

    /// Establish the subject and verify that any handoff names a broker
    /// release.
    pub(super) fn subject(&self) -> Result<EffectSubject<'_>> {
        let subject = match (&self.instance_id, self.operation) {
            (Some(id), _) => EffectSubject::Concrete(id.0.as_str()),
            (None, EffectOperation::Transfer) => EffectSubject::SourceTransfer,
            (None, _) => anyhow::bail!("GOL concrete instance is required"),
        };

        if let Some(attachment) = &self.related_resource {
            attachment.validate()?;
            ensure!(
                self.target == attachment.symbol &&
                    self.embedding_space_id.is_none(),
                RuntimeError::Invalid
            );
        }
        if let Some(space) = &self.embedding_space_id {
            ensure!(is_sha256(space), RuntimeError::Invalid);
        }
        if self.scoped_transfer() {
            ensure!(
                matches!(subject, EffectSubject::SourceTransfer) &&
                    self.destination == "llm" &&
                    self.purpose == "extraction" &&
                    self.proposal.is_none() &&
                    self.receipt.is_none() &&
                    self.handoff.is_none() &&
                    self.read_fields.is_none(),
                RuntimeError::Invalid
            );
        }

        if let Some(handoff) = &self.handoff {
            ensure!(
                matches!(subject, EffectSubject::SourceTransfer) &&
                    self.destination == "kafka" &&
                    self.purpose == "pipeline_dispatch" &&
                    self.proposal.is_none() &&
                    self.receipt.is_none() &&
                    !handoff.block_id.is_empty() &&
                    handoff.block_id.len() <= 128 &&
                    !handoff.command_id.is_nil(),
                "GOL command handoff requires a broker release"
            );
        }

        Ok(subject)
    }

    /// Frozen stages may release only the admitted source to the same broker
    /// target.
    pub(super) fn is_checkpoint_release(&self, transfer_target: &str) -> bool {
        self.target == transfer_target && self.is_broker_source_transfer()
    }

    /// The running notification must not create another command handoff.
    pub(super) fn is_native_running(&self) -> bool {
        self.handoff.is_none() && self.is_broker_source_transfer()
    }

    fn is_broker_source_transfer(&self) -> bool {
        self.operation == EffectOperation::Transfer &&
            self.destination == "kafka" &&
            self.purpose == "pipeline_dispatch" &&
            self.instance_id.is_none() &&
            self.proposal.is_none() &&
            self.receipt.is_none() &&
            self.read_fields.is_none() &&
            self.related_resource.is_none()
    }

    /// Selects fields only after the caller treats the whole proposal as
    /// signed input.
    pub(super) fn read_fields(&self) -> Result<impl Iterator<Item = &str>> {
        let value = self
            .proposal
            .as_ref()
            .and_then(Value::as_object)
            .context("GOL record provenance required")?;
        let (all, selected) = match &self.read_fields {
            None => (Some(value.keys()), None),
            Some(fields) => {
                ensure!(
                    self.operation == EffectOperation::Read &&
                        self.receipt.is_some() &&
                        !fields.is_empty() &&
                        fields.len() <= 128,
                    "GOL read projection unavailable"
                );
                let mut unique =
                    std::collections::HashSet::with_capacity(fields.len());
                ensure!(
                    fields.iter().all(|field| value.contains_key(field) &&
                        unique.insert(field.as_str())),
                    "GOL read projection unavailable"
                );
                (None, Some(fields.iter()))
            },
        };
        Ok(all
            .into_iter()
            .flatten()
            .chain(selected.into_iter().flatten())
            .map(String::as_str))
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct BeginEffects {
    pub tenant_id: String,
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    pub block_id: String,
    pub source_object_id: String,
    pub admission: String,
    pub context_id: String,
    pub generation_id: String,
    pub effects: Vec<RequestedEffect>,
    #[serde(default)]
    pub select_readable: bool,
    pub(super) native_running: Option<NativeRunning>,
}

/// Authenticated workload role for private effect requests.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(crate) enum EffectAuthority {
    Worker,
    BrokerIssuer,
}

impl BeginEffects {
    fn input_handoffs(&self) -> impl Iterator<Item = &CommandHandoff> {
        self.effects
            .iter()
            .filter_map(|effect| effect.handoff.as_ref())
            .filter(|handoff| handoff.input_digest.is_some())
    }

    pub(super) fn attests_input(&self) -> bool {
        self.input_handoffs().next().is_some()
    }

    /// The controller can attest only the active recipient's broker input.
    pub(super) fn require_handoff_issuer(
        &self,
        authority: EffectAuthority,
    ) -> Result<()> {
        if authority != EffectAuthority::Worker &&
            self.effects.iter().any(RequestedEffect::scoped_transfer)
        {
            return Err(RuntimeError::Denied.into());
        }
        if self.input_handoffs().any(|handoff| {
            authority != EffectAuthority::BrokerIssuer ||
                self.effects.len() != 1 ||
                handoff.block_id != self.block_id
        }) {
            return Err(RuntimeError::Denied.into());
        }

        Ok(())
    }

    /// Bounds effect admission before any lease or authorization work.
    pub(super) fn validate(&self) -> Result<()> {
        ensure!(
            (1..=64).contains(&self.effects.len()),
            "GOL effect budget exceeded"
        );
        ensure!(
            !self.select_readable ||
                self.effects.iter().all(|effect| {
                    effect.operation == EffectOperation::Read &&
                        effect.instance_id.is_some() &&
                        effect.proposal.is_some() &&
                        effect.receipt.is_some() &&
                        effect.handoff.is_none()
                }),
            "GOL read selection requires signed values"
        );
        if self.effects.iter().any(RequestedEffect::scoped_transfer) {
            let [effect] = self.effects.as_slice() else {
                anyhow::bail!(RuntimeError::Invalid);
            };
            effect.subject()?;
        }
        Ok(())
    }
}

/// Completion can only release the boundary of its original calculation.
#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub(crate) struct CompleteEffects {
    pub tenant_id: String,
    pub pipeline_id: String,
    pub pipeline_revision_id: String,
    pub block_id: String,
    pub source_object_id: String,
    pub admission: String,
    pub context_id: String,
    pub generation_id: String,
    pub completion: String,
    pub succeeded: bool,
}

#[derive(Deserialize)]
#[serde(untagged)]
pub(crate) enum EffectRequest {
    Begin(BeginEffects),
    Complete(CompleteEffects),
}

/// Only admitted metadata crosses the worker boundary.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct RuntimeSymbol {
    pub key: String,
    pub name: String,
    pub kind: String,
    pub version: String,
    pub references: Vec<String>,
    pub properties: BTreeMap<String, Value>,
    pub roles: BTreeMap<String, String>,
}

/// Only an explicit journal decision settles an unrecoverable delivery.
/// Normal opens keep the original worker wire representation.
#[derive(Serialize)]
#[serde(untagged, rename_all_fields = "camelCase")]
pub(crate) enum OpenOutcome {
    Granted {
        #[serde(flatten)]
        lease: Box<RuntimeLease>,
        #[serde(skip_serializing_if = "Option::is_none")]
        delivery_admission: Option<String>,
    },
    Retired {
        delivery_retired: bool,
    },
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct RuntimeLease {
    /// Opaque cache namespace that grants no authority.
    pub computation_scope: String,
    pub tenant_id: String,
    pub ontology_id: String,
    pub ontology_version: String,
    pub source_revision: String,
    pub generation_id: String,
    pub context_id: String,
    pub symbols: Vec<RuntimeSymbol>,
    pub schemas: BTreeMap<String, Value>,
}

/// A permit retains a live exclusion boundary, not reusable permission.
#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct EffectResponse {
    pub allowed: bool,
    pub permit: Option<String>,
    pub receipts: Vec<Option<String>>,
    #[serde(rename = "allowedReads", skip_serializing_if = "Option::is_none")]
    pub allowed_reads: Option<Vec<bool>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub native_authorization: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub attachment_grant: Option<String>,
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    #[test]
    fn runtime_resume_preserves_legacy_wire_and_accepts_explicit_exact_scope()
    -> Result<()> {
        let mut wire = json!({
            "tenantId": "tenant",
            "pipelineId": "causal",
            "pipelineRevisionId": "immutable",
            "blockId": "forecast",
            "sourceObjectId": "raw:tenant/raw/source",
            "commandId": "71838468-7c41-547a-a8a9-c17e82e77c2c",
            "lineage": "server-proof"
        });
        let RuntimeOpenRequest::Resume(legacy) =
            serde_json::from_value(wire.clone())?
        else {
            anyhow::bail!("Expected a legacy resume request");
        };
        assert!(!legacy.require_exact_handoff);

        wire.as_object_mut()
            .context("Expected a worker resume body")?
            .insert("requireExactHandoff".to_owned(), json!(true));
        let RuntimeOpenRequest::Resume(exact) = serde_json::from_value(wire)?
        else {
            anyhow::bail!("Expected an exact resume request");
        };
        assert!(exact.require_exact_handoff);
        Ok(())
    }

    #[test]
    fn worker_metadata_projection_cannot_escape_the_declared_binding()
    -> Result<()> {
        let declared =
            BTreeSet::from(["mail::Message".into(), "mail::Thread".into()]);
        let selection =
            worker_metadata_targets(&declared, Some("mail::Message"))?;
        assert_eq!(selection.size_hint().0, 1);
        assert_eq!(
            worker_metadata_targets(&declared, Some("mail::Message"))?
                .map(String::as_str)
                .collect::<Vec<_>>(),
            ["mail::Message"]
        );
        assert!(
            worker_metadata_targets(&declared, Some("other::Message"))
                .is_err()
        );
        assert_eq!(worker_metadata_targets(&declared, None)?.count(), 2);
        Ok(())
    }

    #[test]
    fn worker_effect_decoding_accepts_only_supported_operations() -> Result<()>
    {
        let wire = |operation: &str| {
            json!({
                "operation": operation,
                "target": "example::Observation",
                "destination": "causal_state",
                "purpose": "causal_analysis",
            })
        };
        for supported in ["read", "write", "transfer"] {
            serde_json::from_value::<RequestedEffect>(wire(supported))?;
        }
        for unsupported in ["", "Read", "execute", "describe"] {
            assert!(
                serde_json::from_value::<RequestedEffect>(wire(unsupported))
                    .is_err()
            );
        }

        Ok(())
    }

    #[test]
    fn worker_instance_ids_are_bounded_at_decode() -> Result<()> {
        let effect = |operation: &str, id: Option<&str>| {
            json!({
                "operation": operation,
                "target": "example::Observation",
                "destination": "causal_state",
                "purpose": "causal_analysis",
                "instanceId": id,
            })
        };

        let maximum = "é".repeat(128);
        let accepted: RequestedEffect =
            serde_json::from_value(effect("read", Some(&maximum)))?;
        assert!(matches!(
            accepted.subject()?,
            EffectSubject::Concrete(id) if id == maximum,
        ));
        let broker_release: RequestedEffect =
            serde_json::from_value(effect("transfer", None))?;
        assert!(matches!(
            broker_release.subject()?,
            EffectSubject::SourceTransfer,
        ));

        let oversized = "é".repeat(129);
        for invalid in ["", "__schema", oversized.as_str()] {
            assert!(
                serde_json::from_value::<RequestedEffect>(effect(
                    "transfer",
                    Some(invalid)
                ))
                .is_err(),
                "invalid instance ID accepted",
            );
        }
        for operation in ["read", "write"] {
            let missing: RequestedEffect =
                serde_json::from_value(effect(operation, None))?;
            assert!(missing.subject().is_err());
        }

        Ok(())
    }

    #[test]
    fn embedding_selection_is_a_single_worker_source_transfer() -> Result<()> {
        let effect = json!({
            "operation":"transfer", "target":"example::Observation",
            "destination":"llm", "purpose":"extraction",
            "embeddingSpaceId":"a5".repeat(32),
        });
        let batch = |effects: serde_json::Value| {
            serde_json::from_value::<BeginEffects>(json!({
                "tenantId":"tenant_a", "pipelineId":"pipeline",
                "pipelineRevisionId":"revision", "blockId":"stage",
                "sourceObjectId":"raw:tenant_a/source", "admission":"admission",
                "contextId":"context", "generationId":"generation",
                "effects": effects
            }))
        };
        let request = batch(json!([effect]))?;
        request.validate()?;
        request.require_handoff_issuer(EffectAuthority::Worker)?;
        assert!(
            request
                .require_handoff_issuer(EffectAuthority::BrokerIssuer)
                .is_err()
        );
        assert!(batch(json!([effect, effect]))?.validate().is_err());
        for (field, value) in [
            ("destination", "kafka"),
            ("purpose", "dispatch"),
            ("embeddingSpaceId", "other"),
            ("instanceId", "other"),
        ] {
            let mut invalid = effect.clone();
            invalid
                .as_object_mut()
                .context("missing transfer")?
                .insert(field.to_owned(), json!(value));
            assert!(batch(json!([invalid]))?.validate().is_err());
        }
        Ok(())
    }

    #[test]
    fn exact_input_handoffs_require_an_authenticated_broker_issuer()
    -> Result<()> {
        let wire = json!({
            "tenantId":"tenant_a", "pipelineId":"pipeline",
            "pipelineRevisionId":"revision", "blockId":"stage",
            "sourceObjectId":"raw:tenant_a/source", "admission":"admission",
            "contextId":"context", "generationId":"generation",
            "effects":[{
                "operation":"transfer", "target":"example::Observation",
                "destination":"kafka", "purpose":"pipeline_dispatch",
                "handoff":{
                    "blockId":"stage", "commandId":uuid::Uuid::from_u128(42),
                    "inputDigest":{"version":1,"sha256":"a5".repeat(32)}
                }
            }]
        });
        let mut input: BeginEffects = serde_json::from_value(wire)?;
        assert!(input.attests_input());
        assert!(
            input
                .require_handoff_issuer(EffectAuthority::Worker)
                .is_err()
        );
        input.require_handoff_issuer(EffectAuthority::BrokerIssuer)?;
        input.block_id = "another-stage".into();
        assert!(
            input
                .require_handoff_issuer(EffectAuthority::BrokerIssuer)
                .is_err()
        );
        Ok(())
    }

    #[test]
    fn native_running_and_recovery_accept_the_same_zero_based_attempt()
    -> Result<()> {
        let digest = json!({"version": 1, "sha256": "a5".repeat(32)});
        let running = |attempt: i64| {
            json!({
                "tenantId":"tenant_a", "pipelineId":"pipeline",
                "pipelineRevisionId":"revision", "blockId":"stage",
                "sourceObjectId":"raw:tenant_a/source", "admission":"admission",
                "contextId":"context", "generationId":"generation",
                "effects":[{"operation":"transfer", "target":"example::Observation",
                            "destination":"kafka", "purpose":"pipeline_dispatch"}],
                "nativeRunning":{"lineage":"proof", "inputDigest":digest,
                                 "attempt":attempt, "capability":"filter"}
            })
        };
        let recovery = |attempt: i64| {
            json!({
                "checkpointAction":"seal_native_recovery",
                "tenantId":"tenant_a", "pipelineId":"pipeline",
                "pipelineRevisionId":"revision", "blockId":"stage",
                "sourceObjectId":"raw:tenant_a/source", "commandId":uuid::Uuid::from_u128(42),
                "inputDigest":digest, "attempt":attempt, "capability":"filter",
                "commandProofHash":vec![0; 32], "nativeAuthorization":"baseline",
                "resultHash":vec![1; 32], "transferTarget":"example::Observation"
            })
        };

        for attempt in [0, u32::MAX] {
            let EffectRequest::Begin(begin) =
                serde_json::from_value(running(attempt.into()))?
            else {
                anyhow::bail!("Expected a Native running effect");
            };
            begin.validate()?;
            assert_eq!(
                begin
                    .native_running
                    .context("Missing Native running input")?
                    .attempt,
                attempt
            );
            let RuntimeOpenRequest::Checkpoint(
                StageCheckpointRequest::SealNativeRecovery(seal),
            ) = serde_json::from_value(recovery(attempt.into()))?
            else {
                anyhow::bail!("Expected a Native recovery seal request");
            };
            assert_eq!(seal.attempt, attempt);
        }
        for invalid in [-1, i64::from(u32::MAX) + 1] {
            assert!(
                serde_json::from_value::<EffectRequest>(running(invalid))
                    .is_err()
            );
            assert!(
                serde_json::from_value::<RuntimeOpenRequest>(recovery(
                    invalid
                ))
                .is_err()
            );
        }
        Ok(())
    }

    #[test]
    fn checkpoint_actions_have_distinct_private_wire_shapes() -> Result<()> {
        let scope = || {
            json!({
                "tenantId":"tenant_a", "pipelineId":"pipeline",
                "pipelineRevisionId":"revision", "blockId":"stage",
                "sourceObjectId":"raw:tenant_a/source", "commandId":uuid::Uuid::from_u128(42)
            })
        };
        let with_fields = |fields: serde_json::Value| -> Result<_> {
            let mut value = scope();
            value.as_object_mut().context("missing scope")?.extend(
                fields.as_object().context("missing action fields")?.clone(),
            );
            Ok(value)
        };
        let lookup = with_fields(json!({
            "checkpointAction":"authorize_lookup", "lineage":"proof"
        }))?;
        assert!(matches!(
            serde_json::from_value::<RuntimeOpenRequest>(lookup)?,
            RuntimeOpenRequest::Checkpoint(
                StageCheckpointRequest::AuthorizeLookup(_)
            )
        ));
        let exact_lookup = with_fields(json!({
            "checkpointAction":"authorize_lookup",
            "lineage":"proof",
            "inputDigest":{"version":1,"sha256":"a5".repeat(32)}
        }))?;
        let RuntimeOpenRequest::Checkpoint(
            StageCheckpointRequest::AuthorizeLookup(exact),
        ) = serde_json::from_value::<RuntimeOpenRequest>(exact_lookup)?
        else {
            anyhow::bail!("Expected an exact input lookup");
        };
        assert!(exact.input_digest.is_some());
        let issue = with_fields(json!({
            "checkpointAction":"issue", "admission":"admission",
            "contextId":"context", "resultHash": vec![0; 32],
            "transferTarget":"example::Observation"
        }))?;
        assert!(matches!(
            serde_json::from_value::<RuntimeOpenRequest>(issue)?,
            RuntimeOpenRequest::Checkpoint(StageCheckpointRequest::Issue(_))
        ));
        let restore = with_fields(json!({
            "checkpointAction":"restore", "checkpoint":"proof",
            "commandProofHash":vec![1; 32], "resultHash":vec![0; 32],
            "transferTarget":"example::Observation"
        }))?;
        assert!(matches!(
            serde_json::from_value::<RuntimeOpenRequest>(restore)?,
            RuntimeOpenRequest::Checkpoint(StageCheckpointRequest::Restore(_))
        ));

        let invalid = with_fields(json!({
            "checkpointAction":"authorize_lookup", "lineage":"proof", "admission":"extra"
        }))?;
        assert!(
            serde_json::from_value::<RuntimeOpenRequest>(invalid).is_err()
        );
        assert_eq!(
            serde_json::to_value(StageCheckpointResponse::Lookup {
                allowed: true,
                input_verified: None,
            })?,
            json!({"allowed":true})
        );
        assert_eq!(
            serde_json::to_value(StageCheckpointResponse::Lookup {
                allowed: true,
                input_verified: Some(true),
            })?,
            json!({"allowed":true,"inputVerified":true})
        );
        Ok(())
    }

    #[test]
    fn sealed_stage_can_only_release_the_original_source_to_its_broker_target()
    -> Result<()> {
        let wire = json!({
            "operation": "transfer",
            "target": "example::Observation",
            "destination": "kafka",
            "purpose": "pipeline_dispatch",
        });
        let accepted: RequestedEffect = serde_json::from_value(wire.clone())?;
        assert!(accepted.is_checkpoint_release("example::Observation"));
        assert!(!accepted.is_checkpoint_release("example::Other"));
        for changed in [
            json!({"operation":"read"}),
            json!({"operation":"write"}),
            json!({"destination":"other"}),
            json!({"instanceId":"document"}),
            json!({"proposal":{"private":"field"}}),
            json!({"receipt":"other-proof"}),
            json!({"readFields":["private"]}),
        ] {
            let mut effect = wire.clone();
            effect
                .as_object_mut()
                .context("missing effect object")?
                .extend(
                    changed
                        .as_object()
                        .context("missing override object")?
                        .clone(),
                );
            let rejected: RequestedEffect = serde_json::from_value(effect)?;
            assert!(!rejected.is_checkpoint_release("example::Observation"));
        }

        Ok(())
    }

    #[test]
    fn related_resource_requires_one_exact_transfer_without_discretionary_authority()
    -> Result<()> {
        let wire = json!({
            "tenantId": "tenant", "pipelineId": "pipeline",
            "pipelineRevisionId": "revision", "blockId": "block",
            "sourceObjectId": "raw:tenant/raw/email/trigger", "admission": "admission",
            "contextId": "context", "generationId": "generation",
            "effects": [{
                "operation": "transfer", "target": "samples.files::Report",
                "destination": "llm", "purpose": "extraction",
                "relatedResource": {
                    "symbol": "samples.files::Report", "index": 0, "sourceKey": "tenant/raw/email/attachment",
                    "sha256": "a".repeat(64),
                }
            }]
        });
        let accepted: BeginEffects = serde_json::from_value(wire.clone())?;
        accepted.validate()?;
        accepted.require_handoff_issuer(EffectAuthority::Worker)?;
        assert!(
            accepted
                .require_handoff_issuer(EffectAuthority::BrokerIssuer)
                .is_err()
        );
        let (first, _) =
            accepted.effects.split_first().context("missing effect")?;
        assert!(first.subject().is_ok());
        assert!(!first.is_checkpoint_release("samples.files::Report"));

        for altered in [
            json!({"operation":"read"}),
            json!({"destination":"kafka"}),
            json!({"purpose":"pipeline_dispatch"}),
            json!({"target":"communication.mail::Message"}),
            json!({"instanceId":"caller-resource"}),
            json!({"proposal":{"private":"field"}}),
            json!({"receipt":"extraneous-proof"}),
            json!({"readFields":["name"]}),
            json!({"relatedResource":{"symbol":"samples.files::Report","index":32,"sourceKey":"invalid","sha256":"a".repeat(64)}}),
            json!({"relatedResource":{"symbol":"samples.files::Report","index":1,"sourceKey":"invalid","sha256":"z".repeat(64)}}),
        ] {
            let mut effect = wire
                .get("effects")
                .and_then(Value::as_array)
                .and_then(|values| values.first())
                .cloned()
                .context("missing fixture")?;
            effect
                .as_object_mut()
                .context("invalid effect fixture")?
                .extend(
                    altered.as_object().context("invalid change")?.clone(),
                );
            let mut request = wire.clone();
            *request.get_mut("effects").context("missing array")? =
                json!([effect]);
            let checked: BeginEffects = serde_json::from_value(request)?;
            assert!(
                checked.validate().is_err(),
                "accepted an unsupported attachment effect"
            );
        }
        let mut duplicate = wire;
        let effects = duplicate
            .get_mut("effects")
            .and_then(Value::as_array_mut)
            .context("missing mutable fixture effects")?;
        effects.push(
            effects
                .first()
                .cloned()
                .context("missing original effect")?,
        );
        let invalid: BeginEffects = serde_json::from_value(duplicate)?;
        assert!(invalid.validate().is_err());
        Ok(())
    }

    #[test]
    fn worker_handoff_requires_a_command_bound_broker_release() -> Result<()> {
        let wire = json!({
            "operation": "transfer",
            "target": "example::Observation",
            "destination": "kafka",
            "purpose": "pipeline_dispatch",
            "handoff": {
                "blockId": "compute",
                "commandId": "83570c00-07d5-437d-be1e-3e465ade25a1",
            },
        });
        let accepted: RequestedEffect = serde_json::from_value(wire.clone())?;
        assert!(matches!(accepted.subject()?, EffectSubject::SourceTransfer));

        for invalid in [
            json!({"operation": "read", "instanceId": "record"}),
            json!({"instanceId": "record"}),
            json!({"destination": "causal_state"}),
            json!({"purpose": "causal_analysis"}),
            json!({"proposal": {"value": 1}}),
            json!({"receipt": "signed"}),
            json!({"handoff": {
                "blockId": "",
                "commandId": "83570c00-07d5-437d-be1e-3e465ade25a1",
            }}),
            json!({"handoff": {
                "blockId": "é".repeat(65),
                "commandId": "83570c00-07d5-437d-be1e-3e465ade25a1",
            }}),
            json!({"handoff": {
                "blockId": "compute",
                "commandId": uuid::Uuid::nil(),
            }}),
        ] {
            let mut rejected = wire.clone();
            rejected
                .as_object_mut()
                .context("fixture is not an object")?
                .extend(
                    invalid
                        .as_object()
                        .context("invalid fixture patch")?
                        .clone(),
                );
            let rejected: RequestedEffect = serde_json::from_value(rejected)?;
            assert!(
                rejected.subject().is_err(),
                "invalid broker release accepted"
            );
        }

        Ok(())
    }

    #[test]
    fn read_selection_requires_only_concrete_signed_reads() -> Result<()> {
        let wire = json!({
            "tenantId": "tenant", "pipelineId": "pipeline",
            "pipelineRevisionId": "revision", "blockId": "block",
            "sourceObjectId": "raw:tenant/key", "admission": "admission",
            "contextId": "context", "generationId": "generation",
            "selectReadable": true,
            "effects": [{
                "operation": "read", "target": "example::Prototype",
                "destination": "identity_state", "purpose": "identity_resolution",
                "instanceId": "entity", "proposal": {"embedding": [1.0]},
                "receipt": "signed-prototype"
            }]
        });
        let mut empty = wire.clone();
        *empty.get_mut("effects").context("Missing effects")? = json!([]);
        assert!(
            serde_json::from_value::<BeginEffects>(empty)?
                .validate()
                .is_err()
        );

        let mut oversized = wire.clone();
        let effect = wire.pointer("/effects/0").context("Missing effect")?;
        *oversized.get_mut("effects").context("Missing effects")? =
            json!(vec![effect.clone(); 65]);
        assert!(
            serde_json::from_value::<BeginEffects>(oversized)?
                .validate()
                .is_err()
        );

        let mut batch: BeginEffects = serde_json::from_value(wire)?;
        assert!(batch.select_readable);
        batch.validate()?;
        let effect = batch.effects.first_mut().context("missing effect")?;
        effect.operation = EffectOperation::Write;
        assert!(batch.validate().is_err());
        let effect = batch.effects.first_mut().context("missing effect")?;
        effect.operation = EffectOperation::Read;
        effect.receipt = None;
        assert!(batch.validate().is_err());
        Ok(())
    }

    #[test]
    fn signed_projection_selects_only_existing_fields_of_a_read()
    -> anyhow::Result<()> {
        let mut effect: RequestedEffect = serde_json::from_value(json!({
            "operation": "read",
            "target": "example::Observation",
            "destination": "causal_state",
            "purpose": "causal_analysis",
            "instanceId": "observation-1",
            "proposal": {"time": "now", "measurement": 1.5, "private_note": "secret"},
            "receipt": "signed-value",
            "readFields": ["time", "measurement"]
        }))?;
        assert!(effect.read_fields()?.eq(["time", "measurement"]));
        effect.read_fields = None;
        assert_eq!(
            effect.read_fields()?.collect::<BTreeSet<_>>(),
            BTreeSet::from(["measurement", "private_note", "time"])
        );
        effect.read_fields = Some(vec!["unknown".into()]);
        assert!(effect.read_fields().is_err());
        effect.read_fields = Some(vec!["time".into(), "time".into()]);
        assert!(effect.read_fields().is_err());
        effect.read_fields = Some(vec![]);
        assert!(effect.read_fields().is_err());
        effect.read_fields = Some(vec!["time".into()]);
        effect.operation = EffectOperation::Write;
        assert!(effect.read_fields().is_err());
        effect.operation = EffectOperation::Read;
        effect.receipt = None;
        assert!(effect.read_fields().is_err());
        Ok(())
    }
}

#[cfg(test)]
mod projection_tests {
    use galadril_registry::proto::GolBinding;
    use serde_json::json;

    use super::*;

    #[test]
    fn projection_admission_requires_explicit_matching_protocol_and_octets()
    -> Result<()> {
        let mut wire = json!({"tenantId":"tenant","pipelineId":"pipeline","pipelineRevisionId":"revision",
            "blockId":"step","sourceObjectId":"raw:source","admission":"token"});
        let old: RuntimeRequest = serde_json::from_value(wire.clone())?;
        let mut active = GolBinding::default();
        assert!(!ProjectionDigest::matches(
            old.projection_publication_sha256.as_ref(),
            &active
        ));
        active.projection_version = Some(1);
        assert!(ProjectionDigest::matches(None, &active));
        for invalid in [
            Value::Null,
            json!(""),
            json!("A".repeat(64)),
            json!("a".repeat(63)),
        ] {
            wire.as_object_mut()
                .context("request")?
                .insert("projectionPublicationSha256".into(), invalid);
            assert!(
                serde_json::from_value::<RuntimeRequest>(wire.clone())
                    .is_err()
            );
        }
        wire.as_object_mut().context("request")?.insert(
            "projectionPublicationSha256".into(),
            json!("a".repeat(64)),
        );
        let typed: RuntimeRequest = serde_json::from_value(wire)?;
        let expected = typed.projection_publication_sha256.as_ref();
        assert!(!ProjectionDigest::matches(expected, &active));
        active.projection_version = Some(2);
        assert!(!ProjectionDigest::matches(None, &active));
        assert!(!ProjectionDigest::matches(expected, &active));
        active.projection_publication_sha256 = Some("a".repeat(64));
        assert!(ProjectionDigest::matches(expected, &active));
        assert!(!ProjectionDigest::matches(None, &active));
        active.projection_publication_sha256 = Some("b".repeat(64));
        assert!(!ProjectionDigest::matches(expected, &active));
        for version in [None, Some(1), Some(3)] {
            active.projection_version = version;
            assert!(!ProjectionDigest::matches(None, &active));
            assert!(!ProjectionDigest::matches(expected, &active));
        }
        Ok(())
    }
}
