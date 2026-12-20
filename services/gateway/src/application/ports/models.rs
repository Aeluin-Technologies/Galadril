//! Registry owns selection. Only a trusted transport can authenticate an API
//! call.
use anyhow::Result;
use galadril_registry::domain::models::{
    Capability, ModelExecution, ModelPlan, ModelProfile, ProviderConnection,
};
use serde::Serialize;
use serde_json::Value;

use crate::application::usecases::vault::envelope::PrivateText;

#[derive(Serialize)]
pub(crate) struct ProfileView {
    pub revision: Option<String>,
    pub profile: Option<ModelProfile>,
}

#[async_trait::async_trait]
pub(crate) trait ModelRegistry: Send + Sync {
    async fn profile(&self, tenant: Option<&str>) -> Result<ProfileView>;
    async fn save(
        &self,
        tenant: Option<&str>,
        author: &str,
        profile: ModelProfile,
        expected: Option<String>,
    ) -> Result<ProfileView>;
    async fn resolve(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
    ) -> Result<ModelPlan>;
}

#[async_trait::async_trait]
pub(crate) trait ModelTransport: Send + Sync {
    async fn probe(
        &self,
        tenant: &str,
        connection: &ProviderConnection,
        secret: &PrivateText,
        discover: bool,
    ) -> Result<Value>;
    async fn remote(
        &self,
        owner: &str,
        plan: &ModelPlan,
        connection: &ProviderConnection,
        secret: &PrivateText,
        input: Value,
    ) -> Result<Prediction>;
    async fn ray(&self, plan: &ModelPlan, input: Value) -> Result<Prediction>;
}

#[derive(Clone, Copy)]
pub(crate) enum Workload {
    Vision,
    Scribe,
}

impl Workload {
    /// Vision resolves deployed pipeline requirements. Scribe has fixed roles.
    pub(crate) fn permits(self, operation: Capability, slot: &str) -> bool {
        if slot == crate::domain::models::PRIVACY_SLOT {
            return matches!(self, Self::Scribe) &&
                operation == Capability::Scientific;
        }
        match self {
            Self::Vision => true,
            Self::Scribe => matches!(
                (operation, slot),
                (
                    Capability::Embedding,
                    "document.embedding" | "entity.embedding"
                ) | (Capability::Reranking, "document.reranking") |
                    (
                        Capability::Generation,
                        "scribe.generation" | "document.extraction"
                    ) |
                    (Capability::Ocr, "document.ocr")
            ),
        }
    }

    pub(crate) fn label(self) -> &'static str {
        match self {
            Self::Vision => "vision",
            Self::Scribe => "scribe",
        }
    }
}

#[derive(Default)]
pub(crate) struct Usage {
    pub tokens: Option<i64>,
    pub cost: Option<f64>,
    pub currency: Option<String>,
}

pub(crate) struct Prediction {
    pub output: Value,
    pub usage: Usage,
}

#[async_trait::async_trait]
pub(crate) trait ModelExecutions: Send + Sync {
    async fn reserve(
        &self,
        execution: &ModelExecution,
        workload: Workload,
    ) -> Result<()>;
    async fn claim(
        &self,
        execution: &ModelExecution,
        workload: Workload,
        effective: &ModelExecution,
        parameters: &crate::domain::models::ExecutionParameters,
    ) -> Result<()>;
    async fn finish(
        &self,
        execution: &ModelExecution,
        usage: Option<&Usage>,
    ) -> Result<()>;
    async fn usage(&self, tenant: &str) -> Result<Vec<Value>>;
}
