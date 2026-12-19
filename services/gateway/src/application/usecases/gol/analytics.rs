//! Analytical reads and versioned dashboard commands. A saved projection is
//! a request to repeat admission, never an authorization or a stored result.

mod plan;
#[cfg(test)]
mod tests;

use std::collections::BTreeMap;
use std::sync::{Arc, Mutex, Weak};
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use futures::{StreamExt, TryStreamExt, stream};
use galadril_registry::proto::{
    AnalyticArtifact, GetAnalyticArtifactRequest,
    ListAnalyticArtifactsRequest, PutAnalyticArtifactRequest,
};
use plan::{Plan, Snapshot};
use serde_json::{Value, json};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

use super::{GolService, Permission, QueryContext};

/// Commands accepted from an authenticated, tenant-bound session.
pub(crate) enum Analysis {
    Snapshot {
        definition: String,
        known: Option<String>,
    },
    Scope {
        definition: String,
        snapshot: String,
        selection: String,
    },
    List {
        after: Option<String>,
        limit: u32,
    },
    Get {
        id: String,
        revision: Option<String>,
        known: Option<String>,
    },
    Save {
        id: String,
        definition: String,
        shared: bool,
        expected: Option<String>,
    },
}

struct Session<'a> {
    gol: &'a GolService,
    tenant: &'a str,
    user: &'a str,
    context: &'a QueryContext,
}

// Keep the tenant table proportional to active requests. No stored principals,
// results, or pending tasks survive cancellation.
fn permit(tenant: &str) -> Result<OwnedSemaphorePermit> {
    static ACTIVE: Mutex<BTreeMap<String, Weak<Semaphore>>> =
        Mutex::new(BTreeMap::new());
    let mut active = ACTIVE
        .lock()
        .map_err(|_| anyhow::anyhow!("Unavailable budget"))?;
    active.retain(|_, limit| limit.strong_count() > 0);
    let limit = active
        .get(tenant)
        .and_then(Weak::upgrade)
        .unwrap_or_else(|| Arc::new(Semaphore::new(4)));
    active.insert(tenant.to_owned(), Arc::downgrade(&limit));
    Ok(limit.try_acquire_owned()?)
}

impl GolService {
    /// Bound both concurrent admission and time spent resolving sources.
    pub(crate) async fn analyze(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        action: Analysis,
    ) -> Result<String> {
        static GLOBAL: Semaphore = Semaphore::const_new(16);
        let _global = GLOBAL.try_acquire()?;
        let _tenant = permit(tenant)?;
        let session = Session {
            gol: self,
            tenant,
            user,
            context,
        };
        let result =
            tokio::time::timeout(Duration::from_secs(30), session.run(action))
                .await??;
        Ok(serde_json::to_string(&result)?)
    }
}

impl Session<'_> {
    async fn authorize(&self, permission: Permission) -> Result<()> {
        self.gol
            .identity
            .verify_user(self.tenant, self.user)
            .await?;
        ensure!(
            self.gol
                .auth
                .is_authorized(
                    self.user,
                    self.tenant,
                    permission,
                    "tenant",
                    self.tenant,
                    Some(self.context)
                )
                .await?,
            "Analytical access denied"
        );
        Ok(())
    }

    async fn run(&self, action: Analysis) -> Result<Value> {
        self.authorize(Permission::View).await?;
        let output = match action {
            Analysis::Snapshot { definition, known } => {
                let plan = Plan::parse(&definition)?;
                self.read(&plan).await?.delta(known.as_deref())?
            },
            Analysis::Scope {
                definition,
                snapshot,
                selection,
            } => {
                let plan = Plan::parse(&definition)?;
                self.read(&plan)
                    .await?
                    .scope(&plan, &snapshot, &selection)?
            },
            Analysis::List { after, limit } => self.list(after, limit).await?,
            Analysis::Get {
                id,
                revision,
                known,
            } => self.get(id, revision, known).await?,
            Analysis::Save {
                id,
                definition,
                shared,
                expected,
            } => self.save(id, &definition, shared, expected).await?,
        };
        self.authorize(Permission::View).await?;
        Ok(output)
    }

    async fn read(&self, plan: &Plan) -> Result<Snapshot> {
        let requests: Vec<_> = plan
            .semantics
            .inputs()
            .map(|(id, input)| (id.to_owned(), input.clone()))
            .collect();
        let admitted = stream::iter(requests)
            .map(|(id, input)| async move {
                let value = self
                    .gol
                    .analytical_rows(
                        (self.tenant, self.user),
                        self.context,
                        &input,
                    )
                    .await?;
                Ok::<_, anyhow::Error>((id, value))
            })
            .buffer_unordered(3)
            .try_collect()
            .await?;
        plan.bind(admitted)
    }

    async fn list(&self, after: Option<String>, limit: u32) -> Result<Value> {
        let page = self
            .gol
            .registry
            .clone()
            .list_analytic_artifacts(ListAnalyticArtifactsRequest {
                tenant_id: self.tenant.to_owned(),
                actor_id: self.user.to_owned(),
                after_id: after,
                limit: limit.clamp(1, 20),
            })
            .await?
            .into_inner();
        let mut items = Vec::new();
        for artifact in page.artifacts {
            let plan =
                Plan::parse(std::str::from_utf8(&artifact.definition_json)?)?;
            // Even the title and ID stay hidden on a failed live admission.
            if self.read(&plan).await.is_ok() {
                items.push(json!({"id":artifact.artifact_id,"revision":artifact.head_revision_id,
                  "title":plan.definition.get("title"),"shared":artifact.shared,"owned":artifact.owner_id==self.user}));
            }
        }
        Ok(json!({"items":items,"after":page.next_after_id}))
    }

    async fn get(
        &self,
        id: String,
        revision: Option<String>,
        known: Option<String>,
    ) -> Result<Value> {
        let artifact = self
            .gol
            .registry
            .clone()
            .get_analytic_artifact(GetAnalyticArtifactRequest {
                tenant_id: self.tenant.to_owned(),
                actor_id: self.user.to_owned(),
                artifact_id: id,
                revision_id: revision,
            })
            .await?
            .into_inner();
        let mut plan =
            Plan::parse(std::str::from_utf8(&artifact.definition_json)?)?;
        let snapshot = self.read(&plan).await?;
        let stale = !snapshot.current;
        if stale {
            // Keep the declarative chart, never disclose stale ordinals.
            plan.definition
                .as_object_mut()
                .context("Missing plan")?
                .remove("state");
        }
        let mut output = self.envelope(&artifact, &plan.definition);
        if stale {
            output
                .as_object_mut()
                .context("Missing dashboard")?
                .insert("stale".into(), Value::Bool(true));
        }
        if let Some(known) = known {
            // Resolve the definition, ordinals and delta against one
            // admission.
            let projection = snapshot.delta(Some(&known))?;
            return Ok(json!({"dashboard":output, "projection":projection}));
        }
        Ok(output)
    }

    async fn save(
        &self,
        id: String,
        raw: &str,
        shared: bool,
        expected: Option<String>,
    ) -> Result<Value> {
        if shared {
            self.authorize(Permission::Share).await?;
        }
        let plan = Plan::parse(raw)?;
        ensure!(self.read(&plan).await?.current, "Stale selections");
        let artifact = self
            .gol
            .registry
            .clone()
            .put_analytic_artifact(PutAnalyticArtifactRequest {
                tenant_id: self.tenant.to_owned(),
                actor_id: self.user.to_owned(),
                artifact_id: id,
                expected_revision_id: expected,
                shared,
                definition_json: serde_json::to_vec(&plan.definition)?,
            })
            .await?
            .into_inner();
        Ok(self.envelope(&artifact, &plan.definition))
    }

    fn envelope(
        &self,
        artifact: &AnalyticArtifact,
        definition: &Value,
    ) -> Value {
        json!({"id":artifact.artifact_id,"revision":artifact.head_revision_id,"previous":artifact.previous_revision_id,
        "shared":artifact.shared,"owned":artifact.owner_id==self.user,"definition":definition})
    }
}
