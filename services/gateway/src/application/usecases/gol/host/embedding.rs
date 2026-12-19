//! Resolve authorized indexing contracts under the live effect boundary.

use anyhow::{Result, ensure};
use galadril_registry::domain::embedding::EmbeddingProfile;
use galadril_registry::domain::models::{Capability, ModelRequirement};
use galadril_registry::proto::GetRuntimePipelineRequest;
use serde::Deserialize;
use serde_json::Value;

use super::super::runtime::EffectOperation;
use super::{BeginEffects, GolService, RequestedEffect, RuntimeError};

#[derive(Deserialize)]
struct Publication {
    pipeline: Vec<Block>,
}

#[derive(Deserialize)]
struct Block {
    step: String,
    #[serde(rename = "type")]
    kind: String,
    model: Option<String>,
    model_requirement: Option<ModelRequirement>,
    capability_id: Option<String>,
    #[serde(default)]
    ontology_required: bool,
    #[serde(default)]
    input_from: Vec<String>,
    #[serde(default)]
    params: Parameters,
}

#[derive(Default, Deserialize)]
struct Parameters {
    gol_transfer_symbol_key: Option<String>,
    embedding_space_id: Option<String>,
}

enum Selection<'a> {
    Slot(&'a str),
    Pin(&'a str),
}

impl Publication {
    fn block(&self, id: &str) -> Result<&Block> {
        let mut blocks = self.pipeline.iter().filter(|block| block.step == id);
        let block = blocks.next().ok_or(RuntimeError::Denied)?;
        ensure!(blocks.next().is_none(), RuntimeError::Denied);
        Ok(block)
    }

    /// Attribute a sink write only to an unambiguous upstream encoder.
    /// A join needs explicit input provenance before it can qualify.
    fn selection(
        &self,
        id: &str,
        transfer_target: Option<&str>,
    ) -> Result<Selection<'_>> {
        let mut block = self.block(id)?;
        if let Some(target) = transfer_target {
            ensure!(
                block.params.gol_transfer_symbol_key.as_deref() ==
                    Some(target),
                RuntimeError::Denied
            );
        } else {
            ensure!(block.kind == "sink", RuntimeError::Denied);
            for _ in 0..self.pipeline.len() {
                let [parent] = block.input_from.as_slice() else {
                    anyhow::bail!(RuntimeError::Denied);
                };
                block = self.block(parent)?;
                if block.kind == "inference" {
                    break;
                }
                // A plugin transform cannot retain the inference receipt.
                ensure!(block.kind == "resolve", RuntimeError::Denied);
            }
        }
        ensure!(
            block.kind == "inference" &&
                block.ontology_required &&
                block.params.gol_transfer_symbol_key.is_some(),
            RuntimeError::Denied
        );
        if let Some(requirement) = &block.model_requirement {
            ensure!(
                requirement.capability == Capability::Embedding &&
                    block.model.is_none() &&
                    block.capability_id.is_none() &&
                    block.params.embedding_space_id.is_none(),
                RuntimeError::Denied
            );
            return Ok(Selection::Slot(&requirement.slot));
        }
        ensure!(
            block.model.as_deref() ==
                Some("galadril_scribe.retrieval_models.ProfiledEmbeddings") &&
                block
                    .capability_id
                    .as_deref()
                    .is_none_or(|id| id == "core.model.entity_embedding"),
            RuntimeError::Denied
        );
        let pin = block
            .params
            .embedding_space_id
            .as_deref()
            .ok_or(RuntimeError::Denied)?;
        Ok(Selection::Pin(pin))
    }

    fn resolve<'a>(
        &self,
        id: &str,
        transfer_target: Option<&str>,
        approved: &'a [EmbeddingProfile],
    ) -> Result<&'a EmbeddingProfile> {
        let Selection::Pin(pin) = self.selection(id, transfer_target)? else {
            anyhow::bail!(RuntimeError::Denied)
        };
        let mut candidates =
            approved.iter().filter(|profile| profile.space_id() == pin);
        let profile = candidates.next().ok_or(RuntimeError::Denied)?;
        ensure!(candidates.next().is_none(), RuntimeError::Denied);
        Ok(profile)
    }
}

fn indexed_proposal(effect: &RequestedEffect) -> Option<(&str, &Value)> {
    let proposal = effect.proposal.as_ref()?;
    (effect.operation == EffectOperation::Write &&
        effect.destination == "eskg" &&
        proposal.get("embedding").is_some() &&
        [
            "embedding_profile",
            "embedding_execution_id",
            "embedding_artifact_sha256",
            "embedding_remote_identity_sha256",
        ]
        .iter()
        .any(|key| proposal.get(*key).is_some()))
    .then_some((effect.purpose.as_str(), proposal))
}

fn check_write(
    value: &Value,
    tenant: &str,
    profile: &EmbeddingProfile,
) -> Result<()> {
    let field = |key: &str| {
        value
            .get(key)
            .and_then(Value::as_str)
            .ok_or(RuntimeError::Denied)
    };
    let modality = field("modality")?;
    ensure!(
        field("tenant_id")? == tenant &&
            profile
                .index()
                .modalities()
                .iter()
                .any(|input| input == modality) &&
            field("embedding_profile")? == profile.space_id() &&
            field("model_name")? == profile.index().model() &&
            field("model_version")? == profile.index().revision() &&
            (value.get("embedding_artifact_sha256").is_some() !=
                value.get("embedding_remote_identity_sha256").is_some()) &&
            profile.verify_execution(
                false,
                field("embedding_execution_id")?,
                value
                    .get("embedding_artifact_sha256")
                    .and_then(Value::as_str),
                value
                    .get("embedding_remote_identity_sha256")
                    .and_then(Value::as_str)
            ),
        RuntimeError::Denied
    );
    let vector = value
        .get("embedding")
        .and_then(Value::as_array)
        .ok_or(RuntimeError::Denied)?;
    ensure!(vector.len() == profile.dimension(), RuntimeError::Denied);
    let mut norm = 0.0;
    for component in vector {
        let number = component.as_f64().ok_or(RuntimeError::Denied)?;
        norm += number * number;
    }
    ensure!((norm - 1.0).abs() <= 1e-4, RuntimeError::Denied);
    Ok(())
}

fn release_profile(
    profile: &EmbeddingProfile,
    selector: Option<&str>,
    receipts: &mut [Option<String>],
) -> Result<()> {
    let [receipt] = receipts else {
        anyhow::bail!(RuntimeError::Invalid);
    };
    ensure!(
        receipt.is_none() &&
            selector == Some(profile.space_id()) &&
            profile
                .index()
                .modalities()
                .iter()
                .any(|input| input == "text"),
        RuntimeError::Denied
    );
    let payload = serde_json::to_string(profile)
        .map_err(|_| RuntimeError::Unavailable)?;
    ensure!(payload.len() <= 65536, RuntimeError::Unavailable);
    *receipt = Some(payload);
    Ok(())
}

impl GolService {
    /// Called only after authorization of every effect and live lease
    /// revalidation. The private transfer result carries the profile,
    /// never a write receipt.
    pub(super) async fn resolve_embedding_effects(
        &self,
        request: &BeginEffects,
        receipts: &mut [Option<String>],
    ) -> Result<()> {
        let transfer = match request.effects.as_slice() {
            [effect] if effect.embedding_space_id.is_some() => Some(effect),
            _ => None,
        };
        let writes = request.effects.iter().filter_map(indexed_proposal);
        if transfer.is_none() && writes.clone().next().is_none() {
            return Ok(());
        }
        let pipeline = self
            .registry
            .clone()
            .get_runtime_pipeline(GetRuntimePipelineRequest {
                tenant_id: request.tenant_id.clone(),
                pipeline_id: request.pipeline_id.clone(),
                revision_id: request.pipeline_revision_id.clone(),
            })
            .await
            .map_err(|_| RuntimeError::Unavailable)?
            .into_inner();
        ensure!(
            pipeline.pipeline_id == request.pipeline_id &&
                pipeline.head_revision_id == request.pipeline_revision_id,
            RuntimeError::Denied
        );
        let publication: Publication =
            serde_json::from_slice(&pipeline.definition_json)
                .map_err(|_| RuntimeError::Denied)?;
        let target = transfer.map(|effect| effect.target.as_str());
        let approved;
        let selected;
        let profile = match publication.selection(&request.block_id, target)? {
            Selection::Slot(slot) => {
                selected = self
                    .registry
                    .model_plan(
                        &request.tenant_id,
                        Capability::Embedding,
                        slot,
                    )
                    .await
                    .map_err(|_| RuntimeError::Unavailable)?
                    .embedding_profile
                    .ok_or(RuntimeError::Denied)?;
                &selected
            },
            Selection::Pin(_) => {
                approved = self
                    .registry
                    .embedding_profiles(&request.tenant_id)
                    .await
                    .map_err(|_| RuntimeError::Unavailable)?;
                publication.resolve(&request.block_id, target, &approved)?
            },
        };
        if let Some(effect) = transfer {
            release_profile(
                profile,
                effect.embedding_space_id.as_deref(),
                receipts,
            )?;
        }
        for (purpose, proposal) in writes {
            ensure!(purpose == "persistence", RuntimeError::Denied);
            check_write(proposal, &request.tenant_id, profile)?;
        }
        Ok(())
    }
}

#[cfg(test)]
#[path = "../../../../../tests/support/gol_embedding.rs"]
mod tests;
