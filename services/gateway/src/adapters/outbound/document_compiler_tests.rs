//! Exercise the real compiler RPC codec and reusable client connection.
use std::collections::BTreeMap;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use anyhow::{Context, Result};
use futures::stream;
use galadril_document_compiler::domain::{Asset, Scope, Template};
use galadril_document_compiler::proto;
use galadril_document_compiler::proto::document_compiler_server::{
    DocumentCompiler as Rpc, DocumentCompilerServer,
};
use galadril_document_compiler::tools::{TemplateDraft, TemplateOperation};
use serde_json::{Value, json};
use tokio::net::TcpListener;
use tokio::sync::{Notify, oneshot};
use tokio::task::JoinHandle;
use tonic::transport::Server;
use tonic::{Request, Response, Status};

use super::{CompilerClient, catalog_page};
use crate::application::ports::document_compiler::DocumentCompiler;

struct Observed {
    accepted: AtomicUsize,
    requests: AtomicUsize,
    started: Notify,
    dropped: Notify,
}

struct Pending<'a>(&'a Notify);

impl Drop for Pending<'_> {
    fn drop(&mut self) {
        self.0.notify_one();
    }
}

struct Service {
    observed: Arc<Observed>,
    manifest: proto::TemplateArtifact,
    catalog: proto::TemplatePage,
    reference: proto::TemplateRef,
}

impl Service {
    fn check<T>(&self, request: &Request<T>) -> Result<()> {
        self.observed.requests.fetch_add(1, Ordering::Relaxed);
        let token = request
            .metadata()
            .get("authorization")
            .and_then(|value| value.to_str().ok());
        anyhow::ensure!(
            token == Some(format!("Bearer {}", "a".repeat(64)).as_str()),
            "fixture authority denied"
        );
        anyhow::ensure!(
            request.metadata().contains_key("grpc-timeout"),
            "RPC deadline missing"
        );
        Ok(())
    }
}

#[tonic::async_trait]
impl Rpc for Service {
    async fn list_templates(
        &self,
        request: Request<proto::ListTemplatesRequest>,
    ) -> Result<Response<proto::TemplatePage>, Status> {
        self.check(&request)
            .map_err(|error| Status::permission_denied(error.to_string()))?;
        if request.into_inner().after == "slow" {
            let _pending = Pending(&self.observed.dropped);
            self.observed.started.notify_one();
            std::future::pending::<()>().await;
        }
        Ok(Response::new(self.catalog.clone()))
    }

    async fn read_template(
        &self,
        request: Request<proto::TemplateRef>,
    ) -> Result<Response<proto::TemplateArtifact>, Status> {
        self.check(&request)
            .map_err(|error| Status::permission_denied(error.to_string()))?;
        if request.into_inner() != self.reference {
            return Err(Status::permission_denied("fixture reference denied"));
        }
        Ok(Response::new(self.manifest.clone()))
    }

    async fn put_template(
        &self,
        request: Request<proto::TemplateArtifact>,
    ) -> Result<Response<proto::TemplateRef>, Status> {
        self.check(&request)
            .map_err(|error| Status::permission_denied(error.to_string()))?;
        let value: Template =
            serde_json::from_slice(&request.into_inner().manifest_json)
                .map_err(|_| {
                    Status::invalid_argument("fixture invalid template")
                })?;
        if !value.owner.is_empty() || !value.version.is_empty() {
            return Err(Status::invalid_argument(
                "fixture ownership mismatch",
            ));
        }
        Ok(Response::new(self.reference.clone()))
    }

    async fn publish_template(
        &self,
        request: Request<proto::TemplateRef>,
    ) -> Result<Response<proto::Empty>, Status> {
        self.check(&request)
            .map_err(|error| Status::permission_denied(error.to_string()))?;
        if request.into_inner() != self.reference {
            return Err(Status::permission_denied("fixture reference denied"));
        }
        Ok(Response::new(proto::Empty {}))
    }

    async fn delete_template(
        &self,
        request: Request<proto::TemplateRef>,
    ) -> Result<Response<proto::Empty>, Status> {
        self.publish_template(request).await
    }

    async fn submit(
        &self,
        _: Request<proto::CompileRequest>,
    ) -> Result<Response<proto::Job>, Status> {
        Err(Status::unimplemented("fixture only exposes templates"))
    }

    async fn get_job(
        &self,
        _: Request<proto::JobRef>,
    ) -> Result<Response<proto::Job>, Status> {
        Err(Status::unimplemented("fixture only exposes templates"))
    }

    async fn cancel(
        &self,
        _: Request<proto::JobRef>,
    ) -> Result<Response<proto::Job>, Status> {
        Err(Status::unimplemented("fixture only exposes templates"))
    }

    async fn read_pdf(
        &self,
        _: Request<proto::JobRef>,
    ) -> Result<Response<proto::Pdf>, Status> {
        Err(Status::unimplemented("fixture only exposes templates"))
    }
}

struct Harness {
    client: Arc<CompilerClient>,
    template: Template,
    observed: Arc<Observed>,
    shutdown: oneshot::Sender<()>,
    handle: JoinHandle<Result<(), tonic::transport::Error>>,
}

impl Harness {
    async fn start() -> Result<Self> {
        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let endpoint = format!("http://{}", listener.local_addr()?);
        let observed = Arc::new(Observed {
            accepted: AtomicUsize::new(0),
            requests: AtomicUsize::new(0),
            started: Notify::new(),
            dropped: Notify::new(),
        });

        let mut template = Template {
            id: "b".repeat(32),
            version: String::new(),
            name: "Compiler fixture".into(),
            description: "Sealed multi-file template".into(),
            owner: "fixture".into(),
            scope: Scope::Tenant,
            project: None,
            plugin: None,
            entrypoint: "main.tex".into(),
            assets: vec![
                Asset {
                    path: "main.tex".into(),
                    data: format!("{}🧪 tail", "a".repeat(32767)).into_bytes(),
                },
                Asset {
                    path: "image.png".into(),
                    data: vec![0xff],
                },
            ],
            variables: BTreeMap::new(),
        };
        template.seal()?;
        let manifest = proto::TemplateArtifact {
            manifest_json: serde_json::to_vec(&template)?,
        };
        let mut summary = template.clone();
        summary.assets.clear();
        let catalog = proto::TemplatePage {
            templates: vec![proto::TemplateArtifact {
                manifest_json: serde_json::to_vec(&summary)?,
            }],
            after: format!("{}{}", template.id, template.version),
        };
        let reference = proto::TemplateRef {
            template_id: template.id.clone(),
            version: template.version.clone(),
        };
        let listener_state = (listener, Arc::clone(&observed));
        let incoming =
            stream::unfold(listener_state, |(listener, seen)| async move {
                let accepted =
                    listener.accept().await.map(|(connection, _)| {
                        seen.accepted.fetch_add(1, Ordering::Relaxed);
                        connection
                    });
                Some((accepted, (listener, seen)))
            });
        let (shutdown, stopped) = oneshot::channel();
        let service = Service {
            observed: Arc::clone(&observed),
            manifest,
            catalog,
            reference,
        };
        let handle = tokio::spawn(
            Server::builder()
                .add_service(DocumentCompilerServer::new(service))
                .serve_with_incoming_shutdown(incoming, async {
                    drop(stopped.await);
                }),
        );
        let client = Arc::new(CompilerClient::new(&endpoint)?);
        Ok(Self {
            client,
            template,
            observed,
            shutdown,
            handle,
        })
    }

    async fn stop(self) -> Result<()> {
        drop(self.client);
        self.shutdown
            .send(())
            .map_err(|_| anyhow::anyhow!("Fixture server exited early"))?;
        tokio::time::timeout(Duration::from_secs(5), self.handle).await???;
        Ok(())
    }

    fn read(&self, path: Option<&str>, offset: usize) -> TemplateOperation {
        TemplateOperation::Read {
            template_id: self.template.id.clone(),
            version: self.template.version.clone(),
            path: path.map(str::to_owned),
            offset,
        }
    }
}

#[test]
fn marks_delegation_sensitive_and_sets_deadline() -> Result<()> {
    let request = CompilerClient::request(&"a".repeat(64), ())?;
    let token = request
        .metadata()
        .get("authorization")
        .context("Missing delegation")?;
    assert!(token.is_sensitive());
    assert_eq!(
        request
            .metadata()
            .get("grpc-timeout")
            .and_then(|value| value.to_str().ok()),
        Some("30000000u")
    );
    assert!(CompilerClient::request("malformed", ()).is_err());
    Ok(())
}

#[tokio::test]
async fn template_operations_preserve_bounds_and_reuse_one_connection()
-> Result<()> {
    let harness = Harness::start().await?;
    let capability = "a".repeat(64);
    let list = || TemplateOperation::List {
        after: String::new(),
    };

    for cursor in ["a".repeat(257), "é".repeat(129)] {
        let invalid = TemplateOperation::List { after: cursor };
        assert!(
            harness
                .client
                .templates(&capability, invalid)
                .await
                .is_err()
        );
    }
    assert!(
        harness
            .client
            .templates(&capability, TemplateOperation::PluginCatalog)
            .await
            .is_err()
    );
    assert_eq!(harness.observed.accepted.load(Ordering::Relaxed), 0);

    let page = harness.client.templates(&capability, list()).await?;
    let items = page
        .get("items")
        .and_then(Value::as_array)
        .context("Missing catalog items")?;
    let [item] = items.as_slice() else {
        anyhow::bail!("Expected one fixture template");
    };
    assert_eq!(item.get("id"), Some(&json!(harness.template.id)));
    assert_eq!(item.get("assets"), Some(&json!([])));
    assert_eq!(
        page.get("after"),
        Some(&json!(format!(
            "{}{}",
            harness.template.id, harness.template.version
        ))),
    );

    let first = harness
        .client
        .templates(&capability, harness.read(None, 0))
        .await?;
    assert_eq!(
        first.get("source").and_then(Value::as_str).map(str::len),
        Some(32767)
    );
    assert_eq!(first.get("next_offset"), Some(&json!(32767)));
    assert_eq!(
        first.get("files").and_then(Value::as_array).map(Vec::len),
        Some(2)
    );
    let last = harness
        .client
        .templates(&capability, harness.read(Some("main.tex"), 32767))
        .await?;
    assert_eq!(last.get("source"), Some(&json!("🧪 tail")));
    assert_eq!(last.get("next_offset"), Some(&Value::Null));

    for invalid in [
        harness.read(None, 32768),
        harness.read(None, usize::MAX),
        harness.read(Some("image.png"), 0),
        harness.read(Some("missing.tex"), 0),
    ] {
        assert!(
            harness
                .client
                .templates(&capability, invalid)
                .await
                .is_err()
        );
    }
    let authority = harness.client.templates(&"c".repeat(64), list()).await;
    assert_eq!(
        authority.err().context("Expected refusal")?.to_string(),
        "Compilation operation denied or unavailable"
    );

    let original = &harness.template;
    let draft = TemplateDraft {
        id: Some(original.id.clone()),
        name: original.name.clone(),
        description: original.description.clone(),
        scope: original.scope,
        project: None,
        plugin: None,
        entrypoint: original.entrypoint.clone(),
        assets: original.assets.clone(),
        variables: BTreeMap::new(),
    };
    let created = harness
        .client
        .templates(&capability, TemplateOperation::Put { template: draft })
        .await?;
    assert_eq!(created.get("version"), Some(&json!(original.version)));
    let published = harness
        .client
        .templates(
            &capability,
            TemplateOperation::Publish {
                template_id: original.id.clone(),
                version: original.version.clone(),
            },
        )
        .await?;
    assert_eq!(published, json!({"published": true}));
    let deleted = harness
        .client
        .templates(
            &capability,
            TemplateOperation::Delete {
                template_id: original.id.clone(),
                version: original.version.clone(),
            },
        )
        .await?;
    assert_eq!(deleted, json!({"deleted": true}));
    assert_eq!(harness.observed.accepted.load(Ordering::Relaxed), 1);
    assert_eq!(harness.observed.requests.load(Ordering::Relaxed), 11);
    harness.stop().await
}

#[tokio::test]
async fn cancelled_catalog_call_releases_its_rpc_without_resetting_connection()
-> Result<()> {
    let harness = Harness::start().await?;
    let client = Arc::clone(&harness.client);
    let pending = tokio::spawn(async move {
        client
            .templates(
                &"a".repeat(64),
                TemplateOperation::List {
                    after: "slow".into(),
                },
            )
            .await
    });
    let bound = Duration::from_secs(5);
    tokio::time::timeout(bound, harness.observed.started.notified()).await?;
    pending.abort();
    assert!(pending.await.is_err_and(|error| error.is_cancelled()));
    tokio::time::timeout(bound, harness.observed.dropped.notified()).await?;

    let page = harness
        .client
        .templates(
            &"a".repeat(64),
            TemplateOperation::List {
                after: String::new(),
            },
        )
        .await?;
    assert!(page.get("items").is_some());
    assert_eq!(harness.observed.accepted.load(Ordering::Relaxed), 1);
    harness.stop().await
}

#[test]
fn malformed_catalog_never_returns_a_partial_page() {
    let artifacts = [b"{\"id\":\"valid\"}".as_slice(), b"{".as_slice()];
    let response = proto::TemplatePage {
        templates: artifacts
            .into_iter()
            .map(|bytes| proto::TemplateArtifact {
                manifest_json: bytes.to_vec(),
            })
            .collect(),
        after: "not yet published".into(),
    };
    assert!(catalog_page(response).is_err());
}
