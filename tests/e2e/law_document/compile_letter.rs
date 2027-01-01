//! Exercise the real compiler, queue, supervisor and sandbox on the native
//! executor. Only the two external network ports are local test doubles.
use std::collections::BTreeMap;
use std::io::{self, Write};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

use anyhow::{Context, Result, ensure};
use compiler_process_fixture::supervisor::Supervisor;
use document_compiler::adapters::queue::{Queue, QueueHandle};
use document_compiler::application::{Compiler, now};
use document_compiler::ports::{
    Authorizer, ExecutionScope, ObjectStore, Sandbox,
};
use galadril_document_compiler::delegation::{
    Action, AuthorizationRequest, Grant,
};
use galadril_document_compiler::domain::Rendered;
use galadril_document_compiler::proto::{CompileRequest, TemplateRef};
use galadril_document_compiler::tools::PluginTemplate;
use serde_json::json;
use tokio::sync::Mutex;

const TENANT: &str = "tenant";
const NAME: &str = "ZORA754";
const ADDRESS: &str = "QUAI827";

/// Exercise the actual offline engine in the networkless Firecracker test.
/// The host authorization context must never be serialized into the engine
/// input.
struct OfflineEngine(Supervisor);

#[async_trait::async_trait]
impl Sandbox for OfflineEngine {
    async fn compile(
        &self,
        scope: ExecutionScope<'_>,
        project: Rendered,
    ) -> Result<Vec<u8>> {
        ensure!(scope.grant.tenant == TENANT, "Foreign project");
        let frame = serde_json::to_vec(&project)?;
        drop(project);
        self.0.compile(&frame).await
    }
}

#[derive(Default)]
struct Objects(Mutex<BTreeMap<String, Vec<u8>>>);

#[async_trait::async_trait]
impl ObjectStore for Objects {
    async fn get(&self, key: &str, limit: usize) -> Result<Vec<u8>> {
        self.0
            .lock()
            .await
            .get(key)
            .filter(|data| data.len() <= limit)
            .cloned()
            .context("Object unavailable")
    }

    async fn exists(&self, key: &str) -> Result<bool> {
        Ok(self.0.lock().await.contains_key(key))
    }

    async fn put_new(&self, key: &str, data: Vec<u8>) -> Result<()> {
        if std::path::Path::new(key)
            .extension()
            .and_then(std::ffi::OsStr::to_str) !=
            Some("pdf")
        {
            let text = std::str::from_utf8(&data)?;
            ensure!(
                !text.contains(NAME) && !text.contains(ADDRESS),
                "Premature disclosure"
            );
        }
        let mut objects = self.0.lock().await;
        ensure!(!objects.contains_key(key), "Object already exists");
        objects.insert(key.into(), data);
        Ok(())
    }

    async fn delete(&self, key: &str) -> Result<()> {
        self.0.lock().await.remove(key);
        Ok(())
    }

    async fn list(
        &self,
        prefix: &str,
        after: &str,
    ) -> Result<(Vec<String>, String)> {
        let objects = self.0.lock().await;
        Ok((
            objects
                .keys()
                .filter(|key| key.starts_with(prefix) && key.as_str() > after)
                .cloned()
                .collect(),
            String::new(),
        ))
    }
}

struct Authority {
    number_paragraphs: bool,
    synthetic_case: bool,
    profile: bool,
    pin: TemplateRef,
    bound: AtomicBool,
    revoked: AtomicBool,
}

#[async_trait::async_trait]
impl Authorizer for Authority {
    async fn authorize(
        &self,
        token: &str,
        request: AuthorizationRequest,
    ) -> Result<Grant> {
        ensure!(
            token == "owner" && !self.revoked.load(Ordering::Acquire),
            "No permission"
        );
        if let Some(policy) = &request.template {
            ensure!(
                policy.id == self.pin.template_id &&
                    policy.version == self.pin.version,
                "Wrong revision"
            );
        }
        let mut bindings = BTreeMap::new();
        if request.action == Action::Bind {
            let policy = request.template.context("Missing template")?;
            ensure!(
                policy.plugin.as_deref() == Some("contentieux_administratif") &&
                    !self.bound.swap(true, Ordering::AcqRel),
                "Wrong binding"
            );
            let (signer, address) = if self.synthetic_case {
                (
                    "Les Traverses de Valdorne",
                    "8, passage des Tisserands, Valdorne",
                )
            } else {
                (NAME, ADDRESS)
            };
            if self.profile {
                for (key, value) in [
                    ("profile_first_name", signer),
                    ("profile_last_name", "FICTIF"),
                    ("profile_address", address),
                    ("project_administration_name", "ORGANISME167"),
                    ("project_administration_address", "ADRESSE682"),
                    ("project_administration_representative", "AGENT514"),
                    ("project_court_name", "Tribunal administratif de test"),
                    ("project_court_registry_address", "GREFFE491"),
                    ("project_document_date", "13/12/2026"),
                    ("project_case_number", "2677123"),
                ] {
                    bindings.insert(key.into(), json!(value));
                }
            } else {
                bindings.insert("vault_party_name".into(), json!(signer));
                bindings.insert("vault_party_address".into(), json!(address));
                if self.number_paragraphs {
                    bindings.insert(
                        "vault_number_paragraphs".into(),
                        json!("true"),
                    );
                }
            }
        }
        Ok(Grant {
            tenant: TENANT.into(),
            actor: "owner".into(),
            generation: "letter".into(),
            project: None,
            temporary_session: None,
            bindings,
        })
    }
}

fn document(
    pin: TemplateRef,
    public: Option<&BTreeMap<String, String>>,
    source: Option<&str>,
) -> Result<CompileRequest> {
    Ok(CompileRequest {
        template: Some(pin),
        document_json: match public {
            Some(fields) => serde_json::to_vec(&json!({
                "variables":fields, "source":source
            }))?,
            None => serde_json::to_vec(&json!({"variables":{
                "court":"GREFFE491","registry_address":"Paris","number":"12345",
                "subject":"Notification","body":"REQUETE294","document_date":"2026-12-13"
            }}))?,
        },
        idempotency_key: uuid::Uuid::new_v4().to_string(),
    })
}

#[tokio::main(worker_threads = 2)]
async fn main() -> Result<()> {
    let (package, public, source): (
        PluginTemplate,
        Option<BTreeMap<String, String>>,
        Option<String>,
    ) = serde_json::from_reader(io::stdin().lock())?;
    let profile = package.key == "recoursadmin.json";
    ensure!(profile || source.is_none(), "No source on GOL path");
    let template = package.installed(TENANT)?;
    let authority = Arc::new(Authority {
        number_paragraphs: std::env::var("GALADRIL_FIXTURE_NUMBERING")
            .as_deref() ==
            Ok("1"),
        profile,
        synthetic_case: public.is_some() &&
            std::env::var("GALADRIL_TEST_SIGNER").as_deref() ==
                Ok("valdorne"),
        pin: TemplateRef {
            template_id: template.id.clone(),
            version: template.version.clone(),
        },
        bound: AtomicBool::new(false),
        revoked: AtomicBool::new(false),
    });
    let compiler = Compiler::new(
        Arc::new(QueueHandle::new(Queue::open("queue.db")?)),
        Arc::new(Objects::default()),
        Arc::<Authority>::clone(&authority),
        Arc::new(OfflineEngine(Supervisor::new("runtime", "state").await?)),
    );
    let pin = compiler.put_template("owner", template).await?;
    ensure!(pin == authority.pin, "Published a different package");
    compiler
        .mutate_template("owner", pin.clone(), Action::Publish)
        .await?;
    let mut stale = pin.clone();
    stale.version = "0".repeat(64);
    let request = |pin| document(pin, public.as_ref(), source.as_deref());
    ensure!(
        compiler.submit("owner", request(stale)?).await.is_err(),
        "Stale digest accepted"
    );
    ensure!(
        compiler
            .submit("outsider", request(pin.clone())?)
            .await
            .is_err(),
        "Outsider submitted"
    );
    let ticket = compiler.submit("owner", request(pin)?).await?;
    ensure!(
        !authority.bound.load(Ordering::Acquire),
        "Premature binding"
    );
    let job = compiler
        .queue
        .claim(now())
        .await?
        .context("No queued submission")?;
    ensure!(job.id == ticket.job_id, "Wrong submission");
    compiler.execute(&job).await?;
    ensure!(authority.bound.load(Ordering::Acquire), "No late binding");
    ensure!(compiler.queue.finish(job, true).await?, "Lost lease");
    ensure!(
        compiler.pdf("outsider", &ticket.job_id).await.is_err(),
        "Outsider downloaded"
    );
    let pdf = compiler.pdf("owner", &ticket.job_id).await?;
    authority.revoked.store(true, Ordering::Release);
    ensure!(
        compiler.pdf("owner", &ticket.job_id).await.is_err(),
        "Revoked download"
    );
    io::stdout().lock().write_all(&pdf)?;
    Ok(())
}
