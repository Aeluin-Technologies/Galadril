//! Published worker outputs whose authority is limited to one domain
//! projection.

use serde::Deserialize;
use serde_json::{Map, Value};

use super::WorkerServiceError;

#[derive(Clone, Copy, Eq, PartialEq)]
pub(super) enum Algorithm {
    Email,
    LawDossier,
}

impl Algorithm {
    pub(super) fn from_id(id: &str) -> Option<Self> {
        match id {
            "utils.algorithm.email" => Some(Self::Email),
            "law.algorithm.dossier" => Some(Self::LawDossier),
            _ => None,
        }
    }

    pub(super) fn project(
        self,
        original: &Map<String, Value>,
        mut proposal: Map<String, Value>,
    ) -> Result<Map<String, Value>, WorkerServiceError> {
        let owned: &[&str] = match self {
            Self::Email => &["record", "data"],
            Self::LawDossier => &["law_dossier"],
        };
        if !unchanged_except(original, &proposal, owned) {
            return Err(WorkerServiceError::InvalidResult);
        }

        let mut output = original.clone();
        match self {
            Self::Email => {
                let record = proposal
                    .remove("record")
                    .filter(Value::is_object)
                    .ok_or(WorkerServiceError::InvalidResult)?;
                let data = proposal
                    .remove("data")
                    .filter(valid_participants)
                    .ok_or(WorkerServiceError::InvalidResult)?;
                let record = email_record(original, &record)?;
                output.insert("record".to_owned(), record);
                output.insert("data".to_owned(), data);
            },
            Self::LawDossier => {
                let dossier = proposal
                    .remove("law_dossier")
                    .filter(Value::is_object)
                    .ok_or(WorkerServiceError::InvalidResult)?;
                output.insert("law_dossier".to_owned(), dossier);
            },
        }
        Ok(output)
    }
}

fn unchanged_except(
    original: &Map<String, Value>,
    proposal: &Map<String, Value>,
    owned: &[&str],
) -> bool {
    let owned = |name: &str| owned.contains(&name);
    original.iter().all(|(name, value)| {
        owned(name) ||
            proposal
                .get(name)
                .is_some_and(|candidate| same_json(value, candidate))
    }) && proposal
        .keys()
        .all(|name| owned(name) || original.contains_key(name))
}

fn same_json(left: &Value, right: &Value) -> bool {
    match (left, right) {
        (Value::Object(left), Value::Object(right)) => {
            unchanged_except(left, right, &[])
        },
        (Value::Array(left), Value::Array(right)) => {
            left.len() == right.len() &&
                left.iter()
                    .zip(right)
                    .all(|(left, right)| same_json(left, right))
        },
        (Value::Number(left), Value::Number(right)) => {
            let left = left.as_str();
            let right = right.as_str();
            let float = |number: &str| number.contains(['.', 'e', 'E']);
            if float(left) && float(right) {
                left.parse::<f64>()
                    .ok()
                    .zip(right.parse::<f64>().ok())
                    .is_some_and(|(left, right)| left == right)
            } else {
                left == right ||
                    matches!((left, right), ("-0", "0") | ("0", "-0"))
            }
        },
        _ => left == right,
    }
}

fn email_record(
    original: &Map<String, Value>,
    proposed: &Value,
) -> Result<Value, WorkerServiceError> {
    const OWNED_FIELDS: &[&str] =
        &["timestamp", "event_type", "gol_symbol_key", "gol_value"];

    let old = original
        .get("record")
        .and_then(Value::as_object)
        .ok_or(WorkerServiceError::InvalidResult)?;
    let new = proposed
        .as_object()
        .ok_or(WorkerServiceError::InvalidResult)?;
    if !unchanged_except(old, new, OWNED_FIELDS) ||
        new.get("event_type").and_then(Value::as_str) != Some("Observation") ||
        new.get("gol_symbol_key").and_then(Value::as_str) !=
            Some("communication.mail::Message") ||
        !new.get("gol_value").is_some_and(Value::is_object) ||
        (new.get("timestamp") != old.get("timestamp") &&
            !new.get("timestamp").is_some_and(Value::is_string))
    {
        return Err(WorkerServiceError::InvalidResult);
    }

    let mut record = old.clone();
    record.extend(OWNED_FIELDS.iter().filter_map(|&name| {
        new.get(name).map(|value| (name.to_owned(), value.clone()))
    }));
    Ok(Value::Object(record))
}

fn valid_participants(value: &Value) -> bool {
    value.as_array().is_some_and(|entries| {
        !entries.is_empty() &&
            entries.iter().all(|entry| {
                entry.get("state_type").and_then(Value::as_str) ==
                    Some("email_participant") &&
                    entry
                        .get("resolved_entity_id")
                        .and_then(Value::as_str)
                        .is_some_and(|id| {
                            id.strip_prefix("email_party_")
                                .is_some_and(valid_digest)
                        })
            })
    })
}

pub(super) enum CausalStatus {
    Completed,
    Failed,
}

#[derive(Deserialize)]
#[serde(tag = "status", rename_all = "snake_case", deny_unknown_fields)]
enum CausalReceipt<'a> {
    Success {
        cache_key: &'a str,
    },
    Skipped {
        cache_key: &'a str,
        reason: SkipReason,
    },
    Failed {
        cache_key: &'a str,
    },
}

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum SkipReason {
    CacheHit,
    EmptySlice,
    UnsupportedTarget,
}

pub(super) fn validate_causal_receipt(
    receipt: &Map<String, Value>,
) -> Result<CausalStatus, WorkerServiceError> {
    // The effect journal owns the exact receipt. Decode the closed schema
    // while preserving its original values for the signed result.
    let wire = Value::Object(receipt.clone());
    let receipt = CausalReceipt::deserialize(&wire)
        .map_err(|_| WorkerServiceError::InvalidResult)?;
    let (cache_key, status) = match receipt {
        CausalReceipt::Success { cache_key } => {
            (cache_key, CausalStatus::Completed)
        },
        CausalReceipt::Skipped { cache_key, reason } => match reason {
            SkipReason::CacheHit |
            SkipReason::EmptySlice |
            SkipReason::UnsupportedTarget => {
                (cache_key, CausalStatus::Completed)
            },
        },
        CausalReceipt::Failed { cache_key } => {
            (cache_key, CausalStatus::Failed)
        },
    };
    if !valid_digest(cache_key) {
        return Err(WorkerServiceError::InvalidResult);
    }
    Ok(status)
}

fn valid_digest(value: &str) -> bool {
    value.len() == 64 &&
        value
            .bytes()
            .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
}

pub(super) fn hipporag2_projection(
    original: &Map<String, Value>,
    receipt: Map<String, Value>,
) -> Result<Map<String, Value>, WorkerServiceError> {
    // At most 262,144 Unicode scalars are partitioned into 2,048-scalar
    // passages.
    let count = receipt
        .get("indexed_units")
        .and_then(Value::as_u64)
        .filter(|count| (1..=128).contains(count))
        .ok_or(WorkerServiceError::InvalidResult)?;
    if receipt.len() != 1 {
        return Err(WorkerServiceError::InvalidResult);
    }

    let mut output = original.clone();
    output.insert("indexed_units".to_owned(), Value::from(count));
    Ok(output)
}

#[cfg(test)]
#[path = "worker_service_extensions_tests.rs"]
mod tests;
