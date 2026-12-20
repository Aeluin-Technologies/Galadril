//! A deployment-pinned owner and dedicated keys authenticate distinct callers.
use std::sync::Arc;

use anyhow::{Context, Result, ensure};
use ring::hmac;
use secrecy::{ExposeSecret, SecretString};
use tokio::sync::Semaphore;

use super::super::ControlPlaneService;
use crate::application::ports::models::{
    ModelExecutions, ModelRegistry, ModelTransport, Workload,
};
use crate::application::usecases::vault::Vault;

pub(crate) struct ModelService {
    pub(super) registry: Arc<dyn ModelRegistry>,
    pub(super) vault: Arc<Vault>,
    pub(super) transport: Box<dyn ModelTransport>,
    pub(super) owner: Option<(String, String)>,
    pub(super) capacity: Semaphore,
    pub(super) ledger: Box<dyn ModelExecutions>,
    workers: Vec<(Workload, hmac::Tag)>,
    verifier: hmac::Key,
}

impl ModelService {
    pub(crate) fn new(
        registry: Arc<dyn ModelRegistry>,
        vault: Arc<Vault>,
        transport: Box<dyn ModelTransport>,
        owner: Option<String>,
        ledger: Box<dyn ModelExecutions>,
        workers: Vec<(Workload, SecretString)>,
    ) -> Result<Self> {
        let owner = owner
            .map(|value| -> Result<_> {
                let (tenant, user) = value
                    .split_once(':')
                    .context("Missing model administrator")?;
                ensure!(
                    crate::domain::validate_tenant_id(tenant)? == tenant &&
                        !user.is_empty() &&
                        user.len() <= 256,
                    "Invalid model administrator"
                );
                Ok((tenant.to_owned(), user.to_owned()))
            })
            .transpose()?;
        let verifier = hmac::Key::generate(
            hmac::HMAC_SHA256,
            &ring::rand::SystemRandom::new(),
        )
        .map_err(|_| {
            anyhow::anyhow!("Model verifier initialization failed")
        })?;
        let mut keys: Vec<(Workload, hmac::Tag)> = Vec::new();
        for (role, key) in workers {
            let tag = hmac::sign(&verifier, key.expose_secret().as_bytes());
            ensure!(
                !keys.iter().any(|(_, other)| other.as_ref() == tag.as_ref()),
                "Duplicate model worker"
            );
            keys.push((role, tag));
        }
        Ok(Self {
            registry,
            vault,
            transport,
            owner,
            workers: keys,
            ledger,
            verifier,
            capacity: Semaphore::new(32),
        })
    }

    pub(crate) fn authenticate(
        &self,
        bearer: &str,
    ) -> Result<(&Self, Workload)> {
        ensure!(bearer.len() == 64, "Invalid model workload");
        let (role, _) = self
            .workers
            .iter()
            .find(|(_, key)| {
                hmac::verify(&self.verifier, bearer.as_bytes(), key.as_ref())
                    .is_ok()
            })
            .context("Model workload unavailable")?;
        Ok((self, *role))
    }
}

impl ControlPlaneService {
    pub(crate) fn with_models(mut self, models: ModelService) -> Self {
        self.models = Some(models);
        self
    }

    pub(crate) fn models(&self) -> Result<&ModelService> {
        self.models.as_ref().context("Models unavailable")
    }
}
