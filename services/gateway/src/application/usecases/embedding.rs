//! Verify observed inference against the operator-approved encoder for this
//! role.

use anyhow::{Result, ensure};
use galadril_registry::domain::embedding::{EmbeddingProfile, EncoderProfile};
use serde::Deserialize;
use serde_json::Value;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Execution {
    profile_id: String,
    encoder: EncoderProfile,
    vectors: Vec<Vec<f32>>,
}

/// Returns only unit vectors produced by the exact approved execution.
///
/// # Errors
///
/// Rejects missing or divergent provenance, wrong roles, malformed vectors
/// and reply cardinality drift. Diagnostics contain no inference payloads.
pub(crate) fn verify_response(
    value: Value,
    profile: &EmbeddingProfile,
    query: bool,
    count: usize,
) -> Result<Vec<Vec<f32>>> {
    let result: Execution = serde_json::from_value(value).map_err(|_| {
        anyhow::anyhow!("Invalid embedding execution response")
    })?;
    let expected = if query {
        profile.query()
    } else {
        profile.index()
    };
    ensure!(
        &result.encoder == expected &&
            result.profile_id == expected.execution_id() &&
            (1..=32).contains(&count) &&
            result.vectors.len() == count,
        "Embedding execution mismatch"
    );
    for vector in &result.vectors {
        let norm_squared = vector
            .iter()
            .map(|value| f64::from(*value).powi(2))
            .sum::<f64>();
        ensure!(
            vector.len() == profile.dimension() &&
                (norm_squared - 1.).abs() <= 1e-4,
            "Invalid embedding vector"
        );
    }
    Ok(result.vectors)
}

#[cfg(test)]
#[path = "../../../tests/support/document_profiles.rs"]
pub(crate) mod tests;
