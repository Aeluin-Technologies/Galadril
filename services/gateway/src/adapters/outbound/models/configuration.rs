//! Workload keys come exclusively from dedicated deployment mounts.
use std::fmt::Write as _;
use std::io::Read as _;
use std::sync::Arc;

use anyhow::{Result, ensure};
use secrecy::zeroize::Zeroizing;
use secrecy::{ExposeSecret, SecretString};

use super::http::ModelHttp;
use crate::application::ports::models::{
    ModelExecutions, ModelRegistry, Workload,
};
use crate::application::usecases::control_plane::models::ModelService;
use crate::application::usecases::vault::Vault;

fn optional(name: &str) -> Result<Option<String>> {
    match std::env::var(name) {
        Ok(value) if !value.is_empty() => Ok(Some(value)),
        Ok(_) | Err(std::env::VarError::NotPresent) => Ok(None),
        Err(_) => anyhow::bail!("Invalid model configuration"),
    }
}

fn key(setting: &str, approved: &'static str) -> Result<Option<SecretString>> {
    let Some(path) = optional(setting)? else {
        return Ok(None);
    };
    ensure!(path == approved, "Invalid model key mount");
    let mut buffer = Zeroizing::new([0u8; 32]);
    let mut file = std::fs::File::open(approved)?;
    ensure!(
        file.metadata()?.is_file() && file.metadata()?.len() == 32,
        "Invalid model key"
    );
    file.read_exact(&mut *buffer)?;
    let mut value = Zeroizing::new(String::with_capacity(64));
    for byte in buffer.iter() {
        write!(value, "{byte:02x}")?;
    }
    Ok(Some(std::mem::take(&mut *value).into()))
}

/// # Errors
/// Invalid or cross-wired credentials abort composition.
pub(crate) fn compose(
    registry: Arc<dyn ModelRegistry>,
    vault: Arc<Vault>,
    ledger: Box<dyn ModelExecutions>,
) -> Result<ModelService> {
    let scribe = key(
        "GALADRIL_MODEL_SCRIBE_KEY_FILE",
        "/run/model-secrets/scribe-key",
    )?;
    let vision = key(
        "GALADRIL_MODEL_VISION_KEY_FILE",
        "/run/model-secrets/vision-key",
    )?;
    let ray =
        key("GALADRIL_MODEL_RAY_KEY_FILE", "/run/model-secrets/ray-key")?;
    let workers: Vec<_> = [
        scribe.map(|k| (Workload::Scribe, k)),
        vision.map(|k| (Workload::Vision, k)),
    ]
    .into_iter()
    .flatten()
    .collect();
    if let Some(key) = &ray {
        ensure!(
            workers
                .iter()
                .all(|(_,other)| other.expose_secret() != key.expose_secret()),
            "Duplicate model key"
        );
    }
    let url = optional("GALADRIL_MODEL_RAY_URL")?;
    let routes = optional("GALADRIL_MODEL_PRIVATE_ROUTES")?;
    let transport = ModelHttp::new(url, ray, routes.as_deref())?;
    ModelService::new(
        registry,
        vault,
        Box::new(transport),
        optional("GALADRIL_MODEL_PLATFORM_OWNER")?,
        ledger,
        workers,
    )
}
