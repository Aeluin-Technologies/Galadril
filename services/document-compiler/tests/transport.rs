//! Real S3, libSQL, and gRPC boundaries; the engine fixture only controls
//! timing.
use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use aws_sdk_s3::config::{Credentials, Region};
use document_compiler::adapters::objects::S3Objects;
use document_compiler::adapters::queue::{Queue, QueueHandle};
use document_compiler::application::{Compiler, now};
use document_compiler::domain::Job;
use document_compiler::grpc::CompilerGrpc;
use document_compiler::ports::{Authorizer, JobQueue, ObjectStore, Sandbox};
use galadril_document_compiler::delegation::{
    Action, AuthorizationRequest, Grant,
};
use galadril_document_compiler::domain::{
    Asset, MAX_PROJECT_BYTES, Rendered, Scope, Template, Variable,
    VariableKind,
};
use galadril_document_compiler::proto::document_compiler_client::DocumentCompilerClient;
use galadril_document_compiler::proto::document_compiler_server::{
    DocumentCompiler as _, DocumentCompilerServer,
};
use galadril_document_compiler::proto::{self};
use testcontainers::core::{IntoContainerPort, WaitFor};
use testcontainers::runners::AsyncRunner;
use testcontainers::{GenericImage, ImageExt};
use tokio::sync::oneshot;
use tokio_stream::wrappers::TcpListenerStream;
use tonic::Request;
use tonic::transport::{Channel, Server};

struct AuthorizationPause {
    entered: oneshot::Sender<()>,
    resume: oneshot::Receiver<()>,
}

struct Authority {
    allowed: AtomicBool,
    pause_next_use: Mutex<Option<AuthorizationPause>>,
}

impl Authority {
    async fn wait_for_scripted_use(&self) -> Result<()> {
        let pause = self
            .pause_next_use
            .lock()
            .map_err(|_| anyhow::anyhow!("Fixture authority lock failed"))?
            .take();
        if let Some(pause) = pause {
            pause.entered.send(()).map_err(|_| {
                anyhow::anyhow!("Authorization fixture stopped")
            })?;
            pause.resume.await?;
        }
        Ok(())
    }
}

#[tonic::async_trait]
impl Authorizer for Authority {
    async fn authorize(
        &self,
        capability: &str,
        request: AuthorizationRequest,
    ) -> Result<Grant> {
        ensure!(self.allowed.load(Ordering::Acquire), "Revoked");
        if request.action == Action::Use {
            self.wait_for_scripted_use().await?;
        }
        let tenant = match capability.chars().next() {
            Some('a') => "tenant_a",
            Some('b') => "tenant_b",
            _ => anyhow::bail!("Denied"),
        };
        Ok(Grant {
            tenant: tenant.into(),
            actor: "alice".into(),
            generation: "generation".into(),
            project: None,
            temporary_session: None,
            bindings: if request.action == Action::Bind {
                let policy =
                    request.template.context("Binding requires a template")?;
                let name = if policy.plugin.as_deref() == Some("prism") {
                    ensure!(
                        policy.version.len() == 64,
                        "Missing compiler revision"
                    );
                    "vault_annotation"
                } else {
                    "profile_name"
                };
                BTreeMap::from([(
                    name.into(),
                    serde_json::json!("SYNTHETIC_APPLICANT"),
                )])
            } else {
                BTreeMap::new()
            },
        })
    }
}
struct EngineFixture {
    authority: Arc<Authority>,
    next_pause: Mutex<Option<EnginePause>>,
}

enum EnginePause {
    AfterRendering(AuthorizationPause),
    WhileRendering {
        authorization: AuthorizationPause,
        dropped: oneshot::Sender<()>,
    },
}

struct DropSignal(Option<oneshot::Sender<()>>);

impl Drop for DropSignal {
    fn drop(&mut self) {
        if let Some(sender) = self.0.take() &&
            sender.send(()).is_err()
        {
            tracing::debug!("Cancellation fixture receiver closed");
        }
    }
}

#[tonic::async_trait]
impl Sandbox for EngineFixture {
    async fn compile(
        &self,
        _scope: document_compiler::ports::ExecutionScope<'_>,
        project: Rendered,
    ) -> Result<Vec<u8>> {
        ensure!(
            project
                .assets
                .iter()
                .any(|asset| asset.path == "letter.cls"),
            "Missing class"
        );
        if let Some(asset) = project
            .assets
            .iter()
            .find(|asset| asset.path == "information.tex")
        {
            ensure!(
                asset.data == b"SYNTHETIC\\_APPLICANT",
                "Applicant details were not rendered"
            );
        }
        let pause = self
            .next_pause
            .lock()
            .map_err(|_| anyhow::anyhow!("Fixture engine lock failed"))?
            .take();
        if let Some(pause) = pause {
            let (authorization, dropped) = match pause {
                EnginePause::AfterRendering(authorization) => {
                    (authorization, None)
                },
                EnginePause::WhileRendering {
                    authorization,
                    dropped,
                } => (authorization, Some(dropped)),
            };
            *self.authority.pause_next_use.lock().map_err(|_| {
                anyhow::anyhow!("Fixture authority lock failed")
            })? = Some(authorization);
            if let Some(dropped) = dropped {
                let _signal = DropSignal(Some(dropped));
                return std::future::pending().await;
            }
        }
        Ok(b"%PDF-1.7\ntransport fixture\n%%EOF".to_vec())
    }
}
fn authorized<T>(body: T, actor: char) -> Result<Request<T>> {
    let mut request = Request::new(body);
    request.metadata_mut().insert(
        "authorization",
        format!("Bearer {}", actor.to_string().repeat(64)).parse()?,
    );
    Ok(request)
}
fn draft() -> Template {
    Template { id: String::new(), version: String::new(), name: "Letter".into(), description: String::new(), scope: Scope::Personal, owner: "alice".into(), project: None, plugin: None, entrypoint: "main.tex".into(), assets: vec![Asset { path: "main.tex".into(), data: br"\documentclass{letter}\begin{document}Hello\end{document}".to_vec() }, Asset { path: "letter.cls".into(), data: br"\LoadClass{article}".to_vec() }], variables: BTreeMap::new() }
}

struct UnusedSandbox;

#[tonic::async_trait]
impl Sandbox for UnusedSandbox {
    async fn compile(
        &self,
        _scope: document_compiler::ports::ExecutionScope<'_>,
        _project: Rendered,
    ) -> Result<Vec<u8>> {
        anyhow::bail!("Rejected submissions must never start a compilation")
    }
}

#[derive(Default)]
struct DeniedAuthority(AtomicUsize);

#[tonic::async_trait]
impl Authorizer for DeniedAuthority {
    async fn authorize(
        &self,
        _capability: &str,
        _request: AuthorizationRequest,
    ) -> Result<Grant> {
        self.0.fetch_add(1, Ordering::Relaxed);
        anyhow::bail!("Synthetic authority detail")
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn grpc_checks_identity_syntax_and_submission_size_before_authority()
-> Result<()> {
    let authority = Arc::new(DeniedAuthority::default());
    let directory = tempfile::tempdir()?;
    let queue = Arc::new(QueueHandle::new(Queue::open(
        directory.path().join("queue.db"),
    )?));
    let objects = Arc::new(S3Objects::new(
        aws_sdk_s3::Client::from_conf(
            aws_sdk_s3::config::Builder::new()
                .behavior_version_latest()
                .endpoint_url("http://127.0.0.1:1")
                .region(Region::new("us-east-1"))
                .credentials_provider(Credentials::new(
                    "fixture", "fixture", None, None, "unused",
                ))
                .build(),
        ),
        "unused".into(),
    )?);
    let port = CompilerGrpc(Arc::new(Compiler::new(
        queue,
        objects,
        Arc::<DeniedAuthority>::clone(&authority),
        Arc::new(UnusedSandbox),
    )));
    let submission = |length| proto::CompileRequest {
        document_json: vec![b' '; length],
        ..proto::CompileRequest::default()
    };

    let mut ambiguous =
        authorized(submission(MAX_PROJECT_BYTES * 2 + 1), 'a')?;
    ambiguous.metadata_mut().append(
        "authorization",
        format!("Bearer {}", "b".repeat(64)).parse()?,
    );
    let invalid = port
        .submit(ambiguous)
        .await
        .err()
        .context("Accepted duplicate delegation metadata")?;
    assert_eq!(invalid.code(), tonic::Code::Unauthenticated);
    assert_eq!(authority.0.load(Ordering::Relaxed), 0);

    let too_large = port
        .submit(authorized(submission(MAX_PROJECT_BYTES * 2 + 1), 'a')?)
        .await
        .err()
        .context("Accepted an oversized document")?;
    assert_eq!(too_large.code(), tonic::Code::ResourceExhausted);
    assert_eq!(authority.0.load(Ordering::Relaxed), 0);

    let denied = port
        .submit(authorized(submission(MAX_PROJECT_BYTES * 2), 'a')?)
        .await
        .err()
        .context("Accepted a denied delegation")?;
    assert_eq!(denied.code(), tonic::Code::PermissionDenied);
    assert_eq!(denied.message(), "Operation denied or unavailable");
    assert_eq!(authority.0.load(Ordering::Relaxed), 1);
    Ok(())
}

async fn claim_compilation_fixture(
    compiler: &Compiler,
    template: proto::TemplateRef,
) -> Result<Job> {
    compiler
        .submit(
            &"a".repeat(64),
            proto::CompileRequest {
                template: Some(template),
                document_json: br#"{"variables":{},"source":null}"#.to_vec(),
                idempotency_key: uuid::Uuid::new_v4().to_string(),
            },
        )
        .await?;
    compiler
        .queue
        .claim(now())
        .await?
        .context("Missing cancellation fixture")
}

async fn assert_cancellation_during_final_authorization(
    compiler: &Compiler,
    engine: &EngineFixture,
    objects: &dyn ObjectStore,
    template: proto::TemplateRef,
) -> Result<()> {
    let job = claim_compilation_fixture(compiler, template).await?;
    let (entered, waiting) = oneshot::channel();
    let (release, resume) = oneshot::channel();
    *engine
        .next_pause
        .lock()
        .map_err(|_| anyhow::anyhow!("Fixture engine lock failed"))? =
        Some(EnginePause::AfterRendering(AuthorizationPause {
            entered,
            resume,
        }));

    let cancel = async {
        waiting.await?;
        compiler.queue.cancel(&job.tenant, &job.id).await?;
        release
            .send(())
            .map_err(|_| anyhow::anyhow!("Publication check stopped"))
    };
    let (execution, cancellation) =
        tokio::time::timeout(Duration::from_secs(20), async {
            tokio::join!(compiler.execute(&job), cancel)
        })
        .await?;
    cancellation?;

    let error = execution.err().context("Cancelled job published output")?;
    assert_eq!(error.to_string(), "Compilation cancelled");
    let output = format!("tenant_a/document-compiler/jobs/{}.pdf", job.id);
    assert!(!objects.exists(&output).await?);
    Ok(())
}

async fn assert_lease_check_while_authority_waits(
    compiler: &Compiler,
    engine: &EngineFixture,
    template: proto::TemplateRef,
) -> Result<()> {
    let job = claim_compilation_fixture(compiler, template).await?;
    let (entered, waiting) = oneshot::channel();
    let (release, resume) = oneshot::channel();
    let (dropped, mut observed_drop) = oneshot::channel();
    *engine
        .next_pause
        .lock()
        .map_err(|_| anyhow::anyhow!("Fixture engine lock failed"))? =
        Some(EnginePause::WhileRendering {
            authorization: AuthorizationPause { entered, resume },
            dropped,
        });

    let cancel = async {
        waiting.await?;
        compiler.queue.cancel(&job.tenant, &job.id).await?;
        Ok::<_, anyhow::Error>(())
    };
    let (execution, cancellation) =
        tokio::time::timeout(Duration::from_secs(10), async {
            tokio::join!(compiler.execute(&job), cancel)
        })
        .await?;
    cancellation?;
    let error = execution.err().context("Cancelled job completed")?;
    assert_eq!(error.to_string(), "Compilation cancelled");
    observed_drop
        .try_recv()
        .context("The cancelled compilation was retained")?;
    assert!(
        release.is_closed(),
        "The pending authority request was retained"
    );
    Ok(())
}

async fn assert_binding_confidentiality(
    client: &mut DocumentCompilerClient<Channel>,
    compiler: &Compiler,
    objects: &dyn ObjectStore,
    plugin: &str,
    name: &str,
) -> Result<()> {
    let mut private_template = draft();
    private_template.scope = Scope::Plugin;
    private_template.plugin = Some(plugin.into());
    private_template.assets.push(Asset {
        path: "draft.tex".into(),
        data: b"Default".to_vec(),
    });
    private_template.assets.push(Asset {
        path: "information.tex".into(),
        data: format!("<<galadril:{name}>>").into_bytes(),
    });
    private_template.variables.insert(
        name.into(),
        Variable {
            kind: VariableKind::Text,
            required: true,
            choices: Vec::new(),
        },
    );
    let private_ref = client
        .put_template(authorized(
            proto::TemplateArtifact {
                manifest_json: serde_json::to_vec(&private_template)?,
            },
            'a',
        )?)
        .await?
        .into_inner();
    client
        .publish_template(authorized(private_ref.clone(), 'a')?)
        .await?;
    let manifest = client
        .read_template(authorized(private_ref.clone(), 'a')?)
        .await?
        .into_inner()
        .manifest_json;
    assert!(!String::from_utf8(manifest)?.contains("SYNTHETIC_APPLICANT"));
    client
        .submit(authorized(
            proto::CompileRequest {
                template: Some(private_ref),
                document_json: br#"{"variables":{},"source":null}"#.to_vec(),
                idempotency_key: uuid::Uuid::new_v4().to_string(),
            },
            'a',
        )?)
        .await?;
    let private_job = compiler
        .queue
        .claim(now())
        .await?
        .context("Missing private job")?;
    let queued = objects
        .get(
            &format!(
                "tenant_a/document-compiler/jobs/{}.json",
                private_job.id
            ),
            16384,
        )
        .await?;
    assert!(!String::from_utf8(queued)?.contains("SYNTHETIC_APPLICANT"));
    compiler.execute(&private_job).await?;
    assert!(compiler.queue.finish(private_job, true).await?);
    Ok(())
}

async fn assert_catalog_revisions_and_tenant_isolation(
    client: &mut DocumentCompilerClient<Channel>,
) -> Result<proto::TemplateRef> {
    assert_eq!(
        client
            .list_templates(authorized(
                proto::ListTemplatesRequest::default(),
                'a'
            )?)
            .await?
            .into_inner()
            .templates
            .len(),
        0
    );
    assert_eq!(
        client
            .list_templates(proto::ListTemplatesRequest::default())
            .await
            .err()
            .context("Missing denial")?
            .code(),
        tonic::Code::Unauthenticated
    );
    let reference = client
        .put_template(authorized(
            proto::TemplateArtifact {
                manifest_json: serde_json::to_vec(&draft())?,
            },
            'a',
        )?)
        .await?
        .into_inner();
    let original = client
        .read_template(authorized(reference.clone(), 'a')?)
        .await?
        .into_inner()
        .manifest_json;
    assert!(
        client
            .read_template(authorized(reference.clone(), 'b')?)
            .await
            .is_err()
    );
    assert!(
        client
            .list_templates(authorized(
                proto::ListTemplatesRequest::default(),
                'b'
            )?)
            .await?
            .into_inner()
            .templates
            .is_empty()
    );
    let mut revised: Template = serde_json::from_slice(&original)?;
    revised.description = "Revised metadata".into();
    let revision = client
        .put_template(authorized(
            proto::TemplateArtifact {
                manifest_json: serde_json::to_vec(&revised)?,
            },
            'a',
        )?)
        .await?
        .into_inner();
    assert_ne!(revision.version, reference.version);
    assert_eq!(
        client
            .read_template(authorized(reference.clone(), 'a')?)
            .await?
            .into_inner()
            .manifest_json,
        original
    );
    Ok(reference)
}

async fn assert_idempotent_submission_and_durable_pdf(
    client: &mut DocumentCompilerClient<Channel>,
    compiler: &Compiler,
    objects: &dyn ObjectStore,
    reference: &proto::TemplateRef,
) -> Result<Job> {
    client
        .publish_template(authorized(reference.clone(), 'a')?)
        .await?;
    let submission = proto::CompileRequest {
        template: Some(reference.clone()),
        document_json: br#"{"variables":{},"source":null}"#.to_vec(),
        idempotency_key: uuid::Uuid::new_v4().to_string(),
    };
    let mut jobs = tokio::task::JoinSet::new();
    for _ in 0..8 {
        let mut client = client.clone();
        let submission = submission.clone();
        jobs.spawn(async move {
            client
                .submit(authorized(submission, 'a')?)
                .await
                .map(|response| response.into_inner())
                .map_err(anyhow::Error::from)
        });
    }
    let mut identifiers = std::collections::BTreeSet::new();
    while let Some(result) = jobs.join_next().await {
        identifiers.insert(result??.job_id);
    }
    assert_eq!(identifiers.len(), 1);
    let job = compiler
        .queue
        .claim(now())
        .await?
        .context("Missing queued work")?;
    assert!(compiler.queue.claim(now()).await?.is_none());
    compiler.execute(&job).await?;
    assert!(compiler.queue.finish(job.clone(), true).await?);
    // Removing the source verifies that the PDF uses the durable job identity.
    objects
        .delete(&format!("tenant_a/document-compiler/jobs/{}.json", job.id))
        .await?;
    assert!(
        client
            .read_pdf(authorized(
                proto::JobRef {
                    job_id: job.id.clone()
                },
                'a'
            )?)
            .await?
            .into_inner()
            .content
            .starts_with(b"%PDF-")
    );
    assert!(
        client
            .read_pdf(authorized(
                proto::JobRef {
                    job_id: job.id.clone()
                },
                'b'
            )?)
            .await
            .is_err()
    );
    Ok(job)
}

async fn assert_revocation_and_retire_artifacts(
    client: &mut DocumentCompilerClient<Channel>,
    compiler: &Compiler,
    objects: &dyn ObjectStore,
    authority: &Authority,
    reference: proto::TemplateRef,
    job: &Job,
) -> Result<()> {
    authority.allowed.store(false, Ordering::Release);
    assert!(
        client
            .read_template(authorized(reference.clone(), 'a')?)
            .await
            .is_err()
    );
    assert!(
        client
            .read_pdf(authorized(
                proto::JobRef {
                    job_id: job.id.clone()
                },
                'a'
            )?)
            .await
            .is_err()
    );
    assert!(compiler.execute(job).await.is_err());
    authority.allowed.store(true, Ordering::Release);
    client
        .delete_template(authorized(reference.clone(), 'a')?)
        .await?;
    assert!(
        client
            .read_template(authorized(reference, 'a')?)
            .await
            .is_err()
    );
    let key = format!("tenant_a/document-compiler/jobs/{}.pdf", job.id);
    objects.delete(&key).await?;
    assert!(!objects.exists(&key).await?);
    Ok(())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn grpc_s3_libsql_preserve_revisions_tenants_idempotence_and_live_revocation()
-> Result<()> {
    let minio = GenericImage::new(
        "bitnamilegacy/minio@sha256",
        "6dabb4a2088c9a79908de3bc05f4586c23ad2182c8908e7e3acbf61c1467fb20",
    )
    .with_exposed_port(9000.tcp())
    .with_wait_for(WaitFor::message_on_stderr("API:"))
    .with_cmd([
        "server",
        "/bitnami/minio/data",
        "--console-address",
        ":9001",
    ])
    .with_env_var("MINIO_ROOT_USER", "minioadmin")
    .with_env_var("MINIO_ROOT_PASSWORD", "minioadmin")
    .start()
    .await?;
    let s3 = aws_sdk_s3::Client::from_conf(
        aws_sdk_s3::config::Builder::new()
            .behavior_version_latest()
            .endpoint_url(format!(
                "http://127.0.0.1:{}",
                minio.get_host_port_ipv4(9000).await?
            ))
            .region(Region::new("us-east-1"))
            .credentials_provider(Credentials::new(
                "minioadmin",
                "minioadmin",
                None,
                None,
                "test",
            ))
            .force_path_style(true)
            .build(),
    );
    s3.create_bucket().bucket("documents").send().await?;
    let objects = Arc::new(S3Objects::new(s3, "documents".into())?);
    let directory = tempfile::tempdir()?;
    let queue: Arc<dyn JobQueue> = Arc::new(QueueHandle::new(Queue::open(
        directory.path().join("queue.db"),
    )?));
    let authority = Arc::new(Authority {
        allowed: AtomicBool::new(true),
        pause_next_use: Mutex::new(None),
    });
    let engine = Arc::new(EngineFixture {
        authority: Arc::clone(&authority),
        next_pause: Mutex::new(None),
    });
    let compiler = Arc::new(Compiler::new(
        queue,
        Arc::<S3Objects>::clone(&objects),
        Arc::<Authority>::clone(&authority),
        Arc::<EngineFixture>::clone(&engine),
    ));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let address = listener.local_addr()?;
    let (shutdown, stopped) = tokio::sync::oneshot::channel();
    let server_compiler = Arc::clone(&compiler);
    let server = tokio::spawn(async move {
        Server::builder()
            .add_service(DocumentCompilerServer::new(CompilerGrpc(
                server_compiler,
            )))
            .serve_with_incoming_shutdown(
                TcpListenerStream::new(listener),
                async {
                    if stopped.await.is_err() {
                        tracing::debug!("Test shutdown sender dropped");
                    }
                },
            )
            .await
    });
    let mut client =
        DocumentCompilerClient::connect(format!("http://{address}")).await?;
    let reference =
        assert_catalog_revisions_and_tenant_isolation(&mut client).await?;
    let job = assert_idempotent_submission_and_durable_pdf(
        &mut client,
        &compiler,
        objects.as_ref(),
        &reference,
    )
    .await?;
    for (plugin, name) in
        [("fixture", "profile_name"), ("prism", "vault_annotation")]
    {
        assert_binding_confidentiality(
            &mut client,
            &compiler,
            objects.as_ref(),
            plugin,
            name,
        )
        .await?;
    }
    assert_cancellation_during_final_authorization(
        &compiler,
        &engine,
        objects.as_ref(),
        reference.clone(),
    )
    .await?;
    assert_lease_check_while_authority_waits(
        &compiler,
        &engine,
        reference.clone(),
    )
    .await?;
    assert_revocation_and_retire_artifacts(
        &mut client,
        &compiler,
        objects.as_ref(),
        &authority,
        reference,
        &job,
    )
    .await?;
    shutdown
        .send(())
        .map_err(|_| anyhow::anyhow!("Server stopped early"))?;
    server.await??;
    Ok(())
}
