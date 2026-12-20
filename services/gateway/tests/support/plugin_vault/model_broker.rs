//! Exercise the full admission and release path with the deployed PG schema.
use std::sync::Arc;
use std::sync::atomic::{AtomicU8, Ordering};

use anyhow::{Context, Result, bail, ensure};
use galadril_registry::domain::models::{
    Capability, ExecutionTarget, ModelArtifact, ModelPlan, ModelProfile,
    ModelRoute, Origin, ProviderConnection,
};
use secrecy::ExposeSecret as _;
use serde_json::{Value, json};
use uuid::Uuid;

use super::super::Database;
use super::fixture::fixture;
use crate::adapters::outbound::database::model_executions::PgModelExecutions;
use crate::application::ports::models::{
    ModelRegistry, ModelTransport, Prediction, ProfileView, Usage, Workload,
};
use crate::application::usecases::control_plane::models::{
    ModelRequest, ModelService, RuntimeInput,
};
use crate::application::usecases::vault::Vault;
use crate::application::usecases::vault::envelope::PrivateText;
use crate::domain::models::CredentialScope;

const UNCHANGED: u8 = 0;
const STALE: u8 = 1;
const REBIND: u8 = 2;
const REVOKE: u8 = 3;
const WATCH_FINISH: u8 = 4;
const REBIND_ON_FINISH: u8 = 5;
const PRIVATE_REMOTE: u8 = 6;
const PRIVATE_RAY: u8 = 7;
const PRIVATE_TENANT: u8 = 8;
const PRIVATE_RUNTIME: u8 = 9;
const PRIVATE_ADAPTER: u8 = 10;
const PRIVATE_WRONG_SCHEMA: u8 = 11;

fn privacy_plan(plan: &mut ModelPlan, state: u8) {
    let run = &mut plan.execution;
    run.slot = "document.privacy".into();
    run.capability = Capability::Scientific;
    run.provider = "private".into();
    run.adapter = if state == PRIVATE_ADAPTER {
        "other"
    } else {
        "gliner"
    }
    .into();
    run.remote_weights_unverified = false;
    if state == PRIVATE_TENANT {
        run.origin = Origin::TenantDefault;
    }
    plan.definition.capabilities = vec![Capability::Scientific];
    if state != PRIVATE_WRONG_SCHEMA {
        plan.definition.input_schema = "private-sources".into();
    }
    plan.definition.output_schema = "pseudonymized-text".into();
    let artifact = ModelArtifact {
        version: "one".into(),
        license: "MIT".into(),
        weights: "a".repeat(64),
        tokenizer: "b".repeat(64),
        preprocessing: "c".repeat(64),
    };
    plan.target = match state {
        PRIVATE_REMOTE => return,
        PRIVATE_RAY => ExecutionTarget::Ray {
            runtime: "gliner".into(),
            artifact,
            cpus: 1,
            gpus: 0,
        },
        _ => ExecutionTarget::Private {
            runtime: if state == PRIVATE_RUNTIME {
                "other"
            } else {
                "gliner"
            }
            .into(),
            artifact,
        },
    };
}

struct Registry {
    plan: ModelPlan,
    state: AtomicU8,
    database: Database,
}

#[async_trait::async_trait]
impl ModelRegistry for Registry {
    async fn profile(&self, _: Option<&str>) -> Result<ProfileView> {
        bail!("unexpected read")
    }

    async fn save(
        &self,
        _: Option<&str>,
        _: &str,
        _: ModelProfile,
        _: Option<String>,
    ) -> Result<ProfileView> {
        bail!("unexpected write")
    }

    async fn resolve(
        &self,
        tenant: &str,
        capability: Capability,
        slot: &str,
    ) -> Result<ModelPlan> {
        let mut plan = self.plan.clone();
        if capability == Capability::Scientific {
            privacy_plan(&mut plan, self.state.load(Ordering::SeqCst));
        }
        if capability == Capability::Embedding {
            plan.execution.capability = capability;
            plan.execution.slot = "document.embedding".into();
            plan.execution.model = "example-index".into();
            plan.execution.deployment = "index".into();
            plan.embedding_profile = Some(
                crate::application::usecases::embedding::tests::fixture_profile(
                    2, "one",
                )?,
            );
        }
        let run = &mut plan.execution;
        ensure!(
            tenant == run.tenant &&
                capability == run.capability &&
                slot == run.slot
        );
        run.execution_id = Uuid::new_v4().to_string();
        if capability == Capability::Embedding {
            let mut execution = run.clone();
            execution.deployment = "query".into();
            execution.model = "example-query".into();
            plan.query = Some(ModelRoute {
                execution,
                definition: plan.definition.clone(),
                target: plan.target.clone(),
            });
        }
        let state = self.state.load(Ordering::SeqCst);
        let rebound = if state == REBIND_ON_FINISH {
            let mut tx = self.database.tenant(tenant).await?;
            let settled: bool = sqlx::query_scalar(
                "SELECT finished_at IS NOT NULL FROM model_executions WHERE tenant_id=$1 AND started_at IS NOT NULL ORDER BY started_at DESC LIMIT 1"
            ).bind(tenant).fetch_one(&mut *tx).await?;
            tx.commit().await?;
            settled
        } else {
            false
        };
        if state == STALE || rebound {
            run.profile_revision = "b".repeat(40);
        }
        Ok(plan)
    }
}

struct Provider {
    vault: Arc<Vault>,
    registry: Arc<Registry>,
}

#[async_trait::async_trait]
impl ModelTransport for Provider {
    async fn ray(&self, _: &ModelPlan, _: Value) -> Result<Prediction> {
        bail!("Unexpected fallback")
    }

    async fn probe(
        &self,
        _: &str,
        _: &ProviderConnection,
        _: &PrivateText,
        _: bool,
    ) -> Result<Value> {
        bail!("Unexpected probe")
    }

    async fn remote(
        &self,
        owner: &str,
        _: &ModelPlan,
        connection: &ProviderConnection,
        secret: &PrivateText,
        _: Value,
    ) -> Result<Prediction> {
        ensure!(owner == "owner" && secret.expose_secret() == "recorded");
        match self.registry.state.load(Ordering::SeqCst) {
            REBIND => self.registry.state.store(STALE, Ordering::SeqCst),
            WATCH_FINISH => self
                .registry
                .state
                .store(REBIND_ON_FINISH, Ordering::SeqCst),
            REVOKE => {
                let scope = CredentialScope::new(owner, true, connection)?;
                self.vault
                    .edit_model_credential(&scope, None, Some(1), None)
                    .await?;
            },
            _ => {},
        }
        Ok(Prediction {
            output: json!({"text":"result"}),
            usage: Usage::default(),
        })
    }
}

async fn admit(service: &ModelService) -> Result<RuntimeInput> {
    let request = ModelRequest {
        tenant: "consumer".into(),
        capability: Capability::Generation,
        slot: "scribe.generation".into(),
    };
    let worker = service.resolve(request, Workload::Scribe).await?;
    ensure!(worker.get("target") == Some(&json!({"kind":"remote"})));
    let execution = serde_json::from_value(
        worker.get("execution").context("Missing receipt")?.clone(),
    )?;
    Ok(RuntimeInput {
        tenant: "consumer".into(),
        capability: Capability::Generation,
        slot: "scribe.generation".into(),
        execution,
        input: json!({"messages":[{"role":"user","content":"private"}]}),
    })
}

async fn asymmetric_receipts(
    service: &ModelService,
    database: &Database,
) -> Result<()> {
    for query in [true, false] {
        let worker = service
            .resolve(
                ModelRequest {
                    tenant: "consumer".into(),
                    capability: Capability::Embedding,
                    slot: "document.embedding".into(),
                },
                Workload::Scribe,
            )
            .await?;
        let admission =
            worker.get("execution").context("Missing admission")?;
        let encoder = worker
            .pointer("/query/execution")
            .context("Missing query")?;
        ensure!(encoder.get("deployment") != admission.get("deployment"));
        let request = RuntimeInput {
            tenant: "consumer".into(),
            capability: Capability::Embedding,
            slot: "document.embedding".into(),
            execution: serde_json::from_value(admission.clone())?,
            input: json!({"query":query,"texts":["test"],"purpose":"document"}),
        };
        let id = request.execution.execution_id.clone();
        let result = service.execute(request, Workload::Scribe).await?;
        let expected = if query { encoder } else { admission };
        ensure!(result.get("execution") == Some(expected));
        let mut tx = database.tenant("consumer").await?;
        let effective: Value = sqlx::query_scalar(
            "SELECT effective FROM model_executions WHERE tenant_id='consumer' AND execution_id=$1 AND succeeded"
        ).bind(id).fetch_one(&mut *tx).await?;
        tx.commit().await?;
        ensure!(&effective == expected);
    }
    Ok(())
}

async fn privacy_confirmation(
    service: &ModelService,
    registry: &Registry,
    database: &Database,
) -> Result<()> {
    let request = || ModelRequest {
        tenant: "consumer".into(),
        capability: Capability::Scientific,
        slot: "document.privacy".into(),
    };
    ensure!(service.resolve(request(), Workload::Vision).await.is_err());
    let worker = service.resolve(request(), Workload::Scribe).await?;
    ensure!(worker.pointer("/target/kind") == Some(&json!("private")));
    ensure!(
        worker.pointer("/target/artifact/weights") ==
            Some(&json!("a".repeat(64)))
    );
    ensure!(worker.pointer("/target/connection").is_none());
    let receipt =
        worker.get("execution").context("Missing private receipt")?;
    let call = |input| -> Result<RuntimeInput> {
        Ok(RuntimeInput {
            tenant: "consumer".into(),
            capability: Capability::Scientific,
            slot: "document.privacy".into(),
            execution: serde_json::from_value(receipt.clone())?,
            input,
        })
    };
    let confirmed = || call(json!({"verified":true}));
    ensure!(
        service
            .execute(confirmed()?, Workload::Vision)
            .await
            .is_err()
    );
    for mode in [
        PRIVATE_REMOTE,
        PRIVATE_RAY,
        PRIVATE_TENANT,
        PRIVATE_RUNTIME,
        PRIVATE_ADAPTER,
        PRIVATE_WRONG_SCHEMA,
        STALE,
    ] {
        registry.state.store(mode, Ordering::SeqCst);
        if mode != STALE {
            ensure!(
                service.resolve(request(), Workload::Scribe).await.is_err()
            );
        }
        ensure!(
            service
                .execute(confirmed()?, Workload::Scribe)
                .await
                .is_err()
        );
    }
    registry.state.store(UNCHANGED, Ordering::SeqCst);
    for value in [
        json!({}),
        json!({"verified":false}),
        json!({"verified":"true"}),
        json!([true]),
        json!({"verified":true,"text":"private"}),
        json!({"features":[[1]]}),
    ] {
        ensure!(
            service
                .execute(call(value)?, Workload::Scribe)
                .await
                .is_err()
        );
    }
    let result = service.execute(confirmed()?, Workload::Scribe).await?;
    ensure!(
        result == json!({"execution":receipt,"output":{"confirmed":true}})
    );
    ensure!(
        service
            .execute(confirmed()?, Workload::Scribe)
            .await
            .is_err()
    );
    let mut tx = database.tenant("consumer").await?;
    let stored:Value=sqlx::query_scalar(
        "SELECT parameters FROM model_executions WHERE tenant_id='consumer' AND execution_id=$1 AND succeeded AND effective=admission"
    ).bind(receipt.get("execution_id").and_then(Value::as_str).context("No execution id")?)
        .fetch_one(&mut *tx).await?;
    tx.commit().await?;
    ensure!(stored == json!({}));
    Ok(())
}

pub(super) async fn admission(database: &Database) -> Result<()> {
    let vault = Arc::new(fixture(database, "first", true)?);
    let registry = Arc::new(Registry {
        plan: crate::application::usecases::embedding::tests::fixture_plan()?,
        state: AtomicU8::new(UNCHANGED),
        database: database.clone(),
    });
    let ExecutionTarget::Remote { connection } = &registry.plan.target else {
        bail!("Not remote")
    };
    let scope = CredentialScope::new("owner", true, connection)?;
    vault
        .edit_model_credential(
            &scope,
            Some("recorded".to_owned().into()),
            None,
            None,
        )
        .await?;
    let transport = Provider {
        registry: Arc::clone(&registry),
        vault: Arc::clone(&vault),
    };
    let service = ModelService::new(
        Arc::<Registry>::clone(&registry),
        vault,
        Box::new(transport),
        Some("owner:admin".into()),
        Box::new(PgModelExecutions(database.clone())),
        vec![(Workload::Scribe, "a".repeat(64).into())],
    )?;
    ensure!(service.authenticate(&"b".repeat(64)).is_err());
    let (_, workload) = service.authenticate(&"a".repeat(64))?;
    let output = service.execute(admit(&service).await?, workload).await?;
    ensure!(output.pointer("/output/text") == Some(&json!("result")));
    asymmetric_receipts(&service, database).await?;
    privacy_confirmation(&service, &registry, database).await?;
    for mode in [STALE, REBIND, WATCH_FINISH, REVOKE] {
        registry.state.store(UNCHANGED, Ordering::SeqCst);
        let receipt = admit(&service).await?;
        registry.state.store(mode, Ordering::SeqCst);
        ensure!(service.execute(receipt, workload).await.is_err());
    }
    registry.state.store(UNCHANGED, Ordering::SeqCst);
    ensure!(
        service
            .execute(admit(&service).await?, workload)
            .await
            .is_err()
    );
    Ok(())
}
