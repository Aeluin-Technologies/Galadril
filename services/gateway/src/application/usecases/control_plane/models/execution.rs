//! Re-admit immutable plans at dispatch and immediately before release.
use anyhow::{Context, Result, ensure};
use galadril_registry::domain::models::{
    Capability, ExecutionTarget, ModelExecution, ModelPlan, Origin,
    ProviderConnection,
};
use serde::Deserialize;
use serde_json::{Value, json};
use uuid::Uuid;

use super::ModelService;
use crate::application::ports::models::{Prediction, Usage, Workload};
use crate::application::usecases::vault::ModelCredential;
use crate::domain::models::{CredentialScope, validate_placement};
use crate::domain::plugin_vault::Handle;

/// Only the public revision survives dispatch. No credential material is
/// retained across metering or the final authorization check.
struct Completion {
    prediction: Prediction,
    credential: Option<(CredentialScope, Handle)>,
}

/// The private branch carries neither input nor a transport destination.
enum Dispatch<'a> {
    PrivateConfirmation,
    Ray(Value),
    Remote(&'a ProviderConnection, Value),
}

impl<'a> Dispatch<'a> {
    fn admit(target: &'a ExecutionTarget, input: Value) -> Result<Self> {
        Ok(match target {
            ExecutionTarget::Private { .. } => {
                ensure!(
                    input == json!({"verified":true}),
                    "Invalid confirmation"
                );
                Self::PrivateConfirmation
            },
            ExecutionTarget::Ray { .. } => Self::Ray(input),
            ExecutionTarget::Remote { connection } => {
                Self::Remote(connection, input)
            },
        })
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct ModelRequest {
    pub tenant: String,
    pub capability: Capability,
    pub slot: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct RuntimeInput {
    pub tenant: String,
    pub capability: Capability,
    pub slot: String,
    pub execution: ModelExecution,
    pub input: Value,
}

pub(crate) fn worker_target(target: &ExecutionTarget) -> Result<Value> {
    Ok(match target {
        ExecutionTarget::Remote { .. } => json!({"kind":"remote"}),
        ExecutionTarget::Ray { .. } | ExecutionTarget::Private { .. } => {
            serde_json::to_value(target)?
        },
    })
}

pub(crate) fn public_plan(plan: &ModelPlan) -> Result<Value> {
    let mut value = serde_json::Map::new();
    value.insert("execution".into(), serde_json::to_value(&plan.execution)?);
    value.insert("definition".into(), serde_json::to_value(&plan.definition)?);
    value.insert("target".into(), worker_target(&plan.target)?);
    if let Some(profile) = &plan.embedding_profile {
        value.insert(
            "embedding_profile".into(),
            serde_json::to_value(profile)?,
        );
    }
    if let Some(query) = &plan.query {
        value.insert(
            "query".into(),
            json!({
                "execution":query.execution,
                "definition":query.definition,
                "target":worker_target(&query.target)?
            }),
        );
    }
    Ok(Value::Object(value))
}

fn pin(plan: &mut ModelPlan, id: &str) {
    id.clone_into(&mut plan.execution.execution_id);
    if let Some(query) = &mut plan.query {
        id.clone_into(&mut query.execution.execution_id);
    }
}

impl ModelService {
    async fn admitted_plan(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
        workload: Workload,
    ) -> Result<ModelPlan> {
        ensure!(workload.permits(capability, slot), "Workload unavailable");
        let plan = self.registry.resolve(tenant, capability, slot).await?;
        ensure!(
            plan.execution.tenant == tenant &&
                plan.execution.capability == capability &&
                plan.execution.slot == slot,
            "Unexpected model resolution"
        );
        validate_placement(&plan)?;
        Ok(plan)
    }

    pub(crate) async fn resolve(
        &self,
        request: ModelRequest,
        workload: Workload,
    ) -> Result<Value> {
        let _permit = self.capacity.try_acquire()?;
        let plan = self
            .admitted_plan(
                &request.tenant,
                request.capability,
                &request.slot,
                workload,
            )
            .await?;
        self.ledger.reserve(&plan.execution, workload).await?;
        public_plan(&plan)
    }

    pub(crate) async fn execute(
        &self,
        request: RuntimeInput,
        workload: Workload,
    ) -> Result<Value> {
        let _permit = self.capacity.try_acquire()?;
        let id = Uuid::parse_str(&request.execution.execution_id)?;
        ensure!(
            id.get_version_num() == 4 &&
                id.to_string() == request.execution.execution_id,
            "Invalid execution"
        );
        let mut plan = self
            .admitted_plan(
                &request.tenant,
                request.capability,
                &request.slot,
                workload,
            )
            .await?;
        pin(&mut plan, &request.execution.execution_id);
        ensure!(plan.execution == request.execution, "Stale model binding");
        let query = request.capability == Capability::Embedding &&
            request.input.get("query") == Some(&Value::Bool(true));
        let (target, effective) = if query {
            let route =
                plan.query.as_ref().context("Missing query deployment")?;
            (&route.target, &route.execution)
        } else {
            (&plan.target, &plan.execution)
        };
        let parameters =
            crate::domain::models::ExecutionParameters::from_input(
                request.capability,
                &request.input,
            )?;
        let dispatch = Dispatch::admit(target, request.input)?;
        self.ledger
            .claim(&plan.execution, workload, effective, &parameters)
            .await?;
        let result = self.dispatch(&plan, dispatch, id).await;
        self.ledger
            .finish(
                &plan.execution,
                result.as_ref().ok().map(|p| &p.prediction.usage),
            )
            .await?;
        let completion = result?;
        self.authorize_release(&plan, completion.credential).await?;
        Ok(
            json!({"execution":effective,"output":completion.prediction.output}),
        )
    }

    async fn dispatch(
        &self,
        plan: &ModelPlan,
        dispatch: Dispatch<'_>,
        id: Uuid,
    ) -> Result<Completion> {
        let mut fence = None;
        let output = match dispatch {
            Dispatch::PrivateConfirmation => Prediction {
                output: json!({"confirmed":true}),
                usage: Usage::default(),
            },
            Dispatch::Ray(input) => self.transport.ray(plan, input).await?,
            Dispatch::Remote(connection, input) => {
                let platform = plan.execution.origin == Origin::Platform;
                let owner = if platform {
                    self.owner
                        .as_ref()
                        .context("Platform unavailable")?
                        .0
                        .as_str()
                } else {
                    &plan.execution.tenant
                };
                let scope = CredentialScope::new(owner, platform, connection)?;
                let ModelCredential { handle, value } =
                    self.vault.open_model_credential(&scope, id).await?;
                let result = self
                    .transport
                    .remote(owner, plan, connection, &value, input)
                    .await?;
                drop(value);
                fence = Some((scope, handle));
                result
            },
        };
        Ok(Completion {
            prediction: output,
            credential: fence,
        })
    }

    async fn authorize_release(
        &self,
        plan: &ModelPlan,
        fence: Option<(CredentialScope, Handle)>,
    ) -> Result<()> {
        let mut current = self
            .registry
            .resolve(
                &plan.execution.tenant,
                plan.execution.capability,
                &plan.execution.slot,
            )
            .await?;
        pin(&mut current, &plan.execution.execution_id);
        ensure!(&current == plan, "Model authorization changed");
        if let Some((scope, handle)) = fence {
            self.vault.check_model_credential(&scope, handle).await?;
        }
        Ok(())
    }
}
