//! Applies Scribe metadata only after checking a bounded published route.

use std::collections::BTreeSet;

use serde::Deserialize;
use serde_json::{Map, Value};

use super::WorkerServiceError;
use crate::publication::{StepDecision, StepRoute};

pub(super) struct SlmAuthority {
    primary: Option<Box<str>>,
    fallbacks: Option<BTreeSet<Box<str>>>,
}

impl SlmAuthority {
    pub(super) fn compile(
        step: &StepRoute,
    ) -> Result<Self, WorkerServiceError> {
        let primary = step
            .model()
            .map(|alias| {
                valid_alias(alias)
                    .then(|| Box::from(alias))
                    .ok_or(WorkerServiceError::InvalidNativeRoute)
            })
            .transpose()?;
        let fallbacks = match step.parameters().get("fallback_models") {
            None | Some(Value::Null) => None,
            Some(Value::Array(entries)) if entries.len() <= 8 => {
                let fallbacks = entries
                    .iter()
                    .map(|alias| {
                        alias
                            .as_str()
                            .filter(|alias| valid_alias(alias))
                            .map(Box::from)
                            .ok_or(WorkerServiceError::InvalidNativeRoute)
                    })
                    .collect::<Result<BTreeSet<_>, _>>()?;
                if fallbacks.len() != entries.len() {
                    return Err(WorkerServiceError::InvalidNativeRoute);
                }
                Some(fallbacks)
            },
            _ => return Err(WorkerServiceError::InvalidNativeRoute),
        };
        Ok(Self { primary, fallbacks })
    }

    pub(super) fn project(
        &self,
        step: &StepRoute,
        original: &Map<String, Value>,
        proposal: Map<String, Value>,
    ) -> Result<Map<String, Value>, WorkerServiceError> {
        let proposal: Proposal =
            serde_json::from_value(Value::Object(proposal))
                .map_err(|_| WorkerServiceError::InvalidResult)?;
        step.successors(StepDecision::Branch(&proposal.branch))
            .map_err(|_| WorkerServiceError::InvalidResult)?;
        if !self.valid_model(&proposal) {
            return Err(WorkerServiceError::InvalidResult);
        }

        let mut output = original.clone();
        output.insert("branch".to_owned(), Value::String(proposal.branch));
        output.insert(
            "routing_model".to_owned(),
            Value::String(proposal.routing_model),
        );
        output.insert(
            "routing_fallback".to_owned(),
            Value::Bool(proposal.routing_fallback),
        );
        Ok(output)
    }

    fn valid_model(&self, proposal: &Proposal) -> bool {
        let model = proposal.routing_model.as_str();
        valid_alias(model) &&
            self.primary.as_deref().is_none_or(|primary| {
                (primary != model) == proposal.routing_fallback
            }) &&
            (!proposal.routing_fallback ||
                self.fallbacks
                    .as_ref()
                    .is_none_or(|fallbacks| fallbacks.contains(model)))
    }
}

fn valid_alias(value: &str) -> bool {
    value.len() <= 128 &&
        value
            .as_bytes()
            .first()
            .is_some_and(u8::is_ascii_alphanumeric) &&
        value.bytes().all(|byte| {
            byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'.' | b'-')
        })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Proposal {
    branch: String,
    routing_model: String,
    routing_fallback: bool,
}

#[cfg(test)]
#[path = "../../../../../tests/unit/worker/slm.rs"]
mod tests;
