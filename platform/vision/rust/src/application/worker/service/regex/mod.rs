//! Constrains the trusted Python regex decision to the published Rust route.

use std::collections::BTreeMap;

use serde::Deserialize;
use serde_json::{Map, Value};
use thiserror::Error;

use super::native::value_at;
use crate::publication::{StepDecision, StepRoute};

const MAX_GROUPS: usize = 32;
const MAX_PATTERN_CHARS: usize = 4_096;
const MAX_TEXT_CHARS: usize = 262_144;
const DEFAULT_FIELD: &str = "record.raw_payload.content";

#[derive(Debug, Error)]
#[error("invalid regex route or decision")]
pub(super) struct InvalidRegexDecision;

pub(super) struct RegexAuthority {
    path: Vec<Box<str>>,
    matched: Box<str>,
    fallback: Box<str>,
}

impl RegexAuthority {
    pub(super) fn compile(
        step: &StepRoute,
    ) -> Result<Self, InvalidRegexDecision> {
        let parameters = step.parameters();
        let matched = branch(step, "match_branch")?;
        let fallback = branch(step, "default_branch")?;
        let field = match parameters.get("field") {
            None => DEFAULT_FIELD,
            Some(Value::String(field))
                if (1..=256).contains(&field.chars().take(257).count()) =>
            {
                field.as_str()
            },
            _ => return Err(InvalidRegexDecision),
        };

        Ok(Self {
            path: field.split('.').map(Box::from).collect(),
            matched: matched.into(),
            fallback: fallback.into(),
        })
    }

    pub(super) fn project(
        &self,
        original: &Map<String, Value>,
        decision: Map<String, Value>,
    ) -> Result<Map<String, Value>, InvalidRegexDecision> {
        let decision: Decision =
            serde_json::from_value(Value::Object(decision))
                .map_err(|_| InvalidRegexDecision)?;
        let text = value_at(original, &self.path)
            .and_then(Value::as_str)
            .ok_or(InvalidRegexDecision)?;
        if text.len() > MAX_TEXT_CHARS &&
            text.chars().take(MAX_TEXT_CHARS + 1).count() > MAX_TEXT_CHARS
        {
            return Err(InvalidRegexDecision);
        }
        let permitted = decision.branch.as_str() == self.matched.as_ref() ||
            decision.branch.as_str() == self.fallback.as_ref() &&
                decision.extractions.is_empty();
        if !permitted ||
            decision.extractions.len() > MAX_GROUPS ||
            !decision.extractions.iter().all(|(name, capture)| {
                valid_group(name) &&
                    capture
                        .as_deref()
                        .is_none_or(|capture| text.contains(capture))
            })
        {
            return Err(InvalidRegexDecision);
        }

        let extractions = decision
            .extractions
            .into_iter()
            .map(|(name, capture)| {
                (name, capture.map_or(Value::Null, Value::String))
            })
            .collect();
        let mut output = original.clone();
        output.insert("branch".to_owned(), Value::String(decision.branch));
        output.insert("extractions".to_owned(), Value::Object(extractions));
        Ok(output)
    }
}

fn branch<'a>(
    step: &'a StepRoute,
    parameter: &str,
) -> Result<&'a str, InvalidRegexDecision> {
    let label = step
        .parameters()
        .get(parameter)
        .and_then(Value::as_str)
        .ok_or(InvalidRegexDecision)?;
    step.successors(StepDecision::Branch(label))
        .map_err(|_| InvalidRegexDecision)?;
    Ok(label)
}

fn valid_group(name: &str) -> bool {
    !name.is_empty() &&
        name.chars().take(MAX_PATTERN_CHARS + 1).count() <=
            MAX_PATTERN_CHARS &&
        !name.chars().any(|ch| ch.is_control() || ch.is_whitespace())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Decision {
    branch: String,
    extractions: BTreeMap<String, Option<String>>,
}

#[cfg(test)]
#[path = "../../../../../tests/unit/worker/regex.rs"]
mod tests;
