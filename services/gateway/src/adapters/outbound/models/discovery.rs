//! Project documented model metadata. Discovery never grants capabilities.
use anyhow::{Context, Result, ensure};
use galadril_registry::domain::models::ModelDefinition;
use serde_json::{Value, json};

fn label(text: &str) -> bool {
    (1..=64).contains(&text.len()) &&
        text.bytes().all(|b| {
            b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-')
        })
}

fn capabilities(field: Option<&Value>) -> Vec<&str> {
    let mut names: Vec<_> = match field {
        Some(Value::Array(entries)) => entries
            .iter()
            .filter_map(Value::as_str)
            .filter(|s| label(s))
            .take(32)
            .collect(),
        Some(Value::Object(map)) => map
            .iter()
            .filter(|(k, v)| label(k) && v.as_bool() == Some(true))
            .map(|(k, _)| k.as_str())
            .take(32)
            .collect(),
        _ => Vec::new(),
    };
    names.sort_unstable();
    names.dedup();
    names
}

pub(super) fn catalog(body: &Value) -> Result<Value> {
    let models = body
        .get("data")
        .or_else(|| body.get("models"))
        .and_then(Value::as_array)
        .context("Missing model catalog")?;
    let mut result = Vec::with_capacity(models.len().min(100));
    for model in models.iter().take(100) {
        let id = model
            .get("id")
            .or_else(|| model.get("name"))
            .and_then(Value::as_str)
            .context("Missing model identifier")?;
        ensure!(
            ModelDefinition::valid_provider_model(id),
            "Invalid model identifier"
        );
        let context =
            ["max_context_length", "context_length", "max_model_len"]
                .into_iter()
                .find_map(|key| model.get(key).and_then(Value::as_u64))
                .filter(|n| (1..=u64::from(u32::MAX)).contains(n));
        result.push(json!({"id":id,"capabilities":capabilities(model.get("capabilities")),"context":context}));
    }
    Ok(Value::Array(result))
}

#[cfg(test)]
#[path = "../../../../tests/support/model_discovery.rs"]
mod tests;
