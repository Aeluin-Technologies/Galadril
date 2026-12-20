//! Exercises Registry gRPC against real lakeFS and S3 test containers.

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::Duration;

use anyhow::{Context, Result, ensure};
use aws_sdk_s3::Client as S3Client;
use aws_sdk_s3::config::{Credentials, Region};
use galadril_ontology::archive::remote::{
    Generation, RemoteOptions, RemoteStore,
};
use galadril_ontology::authorization::Instance;
use galadril_registry::domain::Registry;
use galadril_registry::gol::{
    GolAuthorityConfig, GolFile, registered_external_types,
};
use galadril_registry::gol_service::{GolPublicationConfig, SaveGolOntology};
use galadril_registry::grpc::{
    RegistryClient, RegistryGrpc, registry_client_with_key,
};
use galadril_registry::proto::registry_server::RegistryServer;
use galadril_registry::proto::{self};
use galadril_registry::storage::{
    LakeFsConfig, LakeFsStore, RevisionStore, S3Config,
};
use reqwest::Client as HttpClient;
use secrecy::SecretString;
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use testcontainers::bollard::errors::Error as DockerError;
use testcontainers::core::error::ClientError;
use testcontainers::core::{IntoContainerPort, WaitFor};
use testcontainers::runners::AsyncRunner;
use testcontainers::{
    ContainerAsync, GenericImage, ImageExt, TestcontainersError,
};
use tokio::sync::{Mutex, Notify};
use tokio_stream::wrappers::TcpListenerStream;
use tonic::transport::Server;

#[path = "../src/metadata.rs"]
mod metadata;

const APPROVAL: &str =
    include_str!("../../../infrastructure/gol/authorities.json");
const SCHEMA: &str = include_str!("../../../schemas/spicedb/schema.zed");
const SPICE_TOKEN: &str = "registry-isolated-publication-test";

#[derive(Clone, Debug, Default)]
struct VersioningChecks(Arc<AtomicUsize>);

impl aws_sdk_s3::config::Intercept for VersioningChecks {
    fn name(&self) -> &'static str {
        "RegistryVersioningChecks"
    }

    fn read_before_transmit(
        &self,
        context: &aws_sdk_s3::config::interceptors::BeforeTransmitInterceptorContextRef<'_>,
        _runtime: &aws_sdk_s3::config::RuntimeComponents,
        _config: &mut aws_sdk_s3::config::ConfigBag,
    ) -> Result<(), aws_sdk_s3::error::BoxError> {
        if context
            .request()
            .uri()
            .split_once('?')
            .is_some_and(|(_, query)| {
                query.split('&').any(|parameter| {
                    parameter.trim_end_matches('=') == "versioning"
                })
            })
        {
            self.0.fetch_add(1, Ordering::Relaxed);
        }
        Ok(())
    }
}

async fn spice_post(base: &str, path: &str, body: Value) -> Result<Value> {
    Ok(HttpClient::builder()
        .no_proxy()
        .timeout(Duration::from_secs(5))
        .build()?
        .post(format!("{base}{path}"))
        .bearer_auth(SPICE_TOKEN)
        .json(&body)
        .send()
        .await?
        .error_for_status()?
        .json()
        .await?)
}

fn relationship(
    kind: &str,
    id: &str,
    relation: &str,
    subject_type: &str,
    subject_id: &str,
) -> Value {
    json!({"resource":{"objectType":kind,"objectId":id},"relation":relation,"subject":{"object":{"objectType":subject_type,"objectId":subject_id}}})
}

async fn check(base: &str, id: &str, permission: &str) -> Result<bool> {
    let answer=spice_post(base,"/v1/permissions/check",json!({"resource":{"objectType":"gol_resource","objectId":id},"permission":permission,"subject":{"object":{"objectType":"user","objectId":"test"}},"consistency":{"fullyConsistent":true}})).await?;
    Ok(answer.get("permissionship").and_then(Value::as_str) ==
        Some("PERMISSIONSHIP_HAS_PERMISSION"))
}

fn source_store(
    lakefs_endpoint: &str,
    s3_endpoint: &str,
) -> Result<LakeFsStore> {
    LakeFsStore::new(
        LakeFsConfig {
            endpoint: lakefs_endpoint.into(),
            access_key: "registry-access".to_owned(),
            secret_key: SecretString::from("registry-secret"),
            repository_prefix: "galadril".to_owned(),
            storage_namespace: "s3://lake/".to_owned(),
            branch: "main".to_owned(),
        },
        S3Config {
            endpoint: s3_endpoint.into(),
            region: "us-east-1".to_owned(),
            access_key: "minioadmin".to_owned(),
            secret_key: SecretString::from("minioadmin"),
        },
    )
}

async fn concurrent_source_replacements_are_isolated(
    lakefs: &str,
    s3: &str,
    revision: &str,
    source: &str,
) -> Result<()> {
    let left_store = source_store(lakefs, s3)?;
    let right_store = source_store(lakefs, s3)?;
    left_store.load("tenant_a", Some(revision)).await?;
    right_store.load("tenant_a", Some(revision)).await?;
    let left = Registry::new(left_store);
    let right = Registry::new(right_store);
    let gate = tokio::sync::Barrier::new(2);
    let left_text =
        format!("{source}\n// writer-left {}\n", "a".repeat(200_000));
    let right_text =
        format!("{source}\n// writer-right {}\n", "b".repeat(200_000));
    let write_left = async {
        gate.wait().await;
        left.save_gol_ontology(SaveGolOntology {
            tenant_id: "tenant_a",
            ontology_id: "people",
            display_name: "Left",
            files: vec![GolFile {
                path: "people.gol".into(),
                text: left_text.clone(),
            }],
            author: "test",
            expected_revision: Some(revision),
            origin: None,
        })
        .await
    };
    let write_right = async {
        gate.wait().await;
        right
            .save_gol_ontology(SaveGolOntology {
                tenant_id: "tenant_a",
                ontology_id: "people",
                display_name: "Right",
                files: vec![GolFile {
                    path: "people.gol".into(),
                    text: right_text.clone(),
                }],
                author: "test",
                expected_revision: Some(revision),
                origin: None,
            })
            .await
    };
    let (left_result, right_result) = tokio::join!(write_left, write_right);
    let mut winner = None;
    for (name, text, result) in [
        ("Left", left_text, left_result),
        ("Right", right_text, right_result),
    ] {
        match result {
            Ok(_) => ensure!(
                winner.replace((name, text)).is_none(),
                "both source replacements committed"
            ),
            Err(error) => ensure!(
                error.to_string().contains("changed"),
                "unexpected losing writer error: {error}"
            ),
        }
    }
    let (name, text) =
        winner.context("neither source replacement committed")?;
    let visible = left.gol_workspace("tenant_a", "people", None).await?;
    ensure!(
        visible.summary.display_name == name &&
            visible.files.first().is_some_and(|file| file.text == text),
        "source bytes and catalog from different writers were mixed"
    );
    Ok(())
}

// Each test owns its containers. Only the first cold start per image needs
// exclusion, because testcontainers pulls on a Docker create 404.
static RUSTFS_READY: Mutex<bool> = Mutex::const_new(false);
static LAKEFS_READY: Mutex<bool> = Mutex::const_new(false);

async fn start_fixture<T>(
    ready: &Mutex<bool>,
    start: impl AsyncFn() -> Result<T, TestcontainersError>,
) -> Result<T, TestcontainersError> {
    let mut warmed = ready.lock().await;
    if *warmed {
        drop(warmed);
        return start().await;
    }
    let container = match start().await {
        // A truncated pull response precedes container creation. Try once
        // more against the same digest, including a possible local cache hit.
        Err(TestcontainersError::Client(ClientError::PullImage {
            err: DockerError::IOError { err },
            ..
        })) if err.kind() == std::io::ErrorKind::UnexpectedEof ||
            (err.kind() == std::io::ErrorKind::Other &&
                err.to_string() == "bytes remaining on stream") =>
        {
            start().await?
        },
        result => result?,
    };
    *warmed = true;
    Ok(container)
}

#[tokio::test]
async fn cold_images_initialize_once_but_each_fixture_gets_its_own_container()
-> Result<()> {
    let ready = Mutex::new(false);
    let active = AtomicUsize::new(0);
    let run = async || {
        let peers = active.fetch_add(1, Ordering::SeqCst);
        tokio::task::yield_now().await;
        active.fetch_sub(1, Ordering::SeqCst);
        Ok(peers)
    };
    let (a, b) = tokio::try_join!(
        start_fixture(&ready, run),
        start_fixture(&ready, run)
    )?;
    ensure!((a, b) == (0, 0));
    let (a, b) = tokio::try_join!(
        start_fixture(&ready, run),
        start_fixture(&ready, run)
    )?;
    ensure!(a + b == 1);
    Ok(())
}

#[tokio::test]
async fn only_a_truncated_docker_pull_can_restart_fixture_setup() -> Result<()>
{
    let calls = AtomicUsize::new(0);
    let interrupted = || {
        TestcontainersError::Client(ClientError::PullImage {
            descriptor: "image".into(),
            err: DockerError::from(std::io::Error::other(
                "bytes remaining on stream",
            )),
        })
    };
    let cold = Mutex::new(false);
    let id = start_fixture(&cold, async || {
        match calls.fetch_add(1, Ordering::SeqCst) {
            0 => Err(interrupted()),
            n => Ok(n),
        }
    })
    .await?;
    ensure!(id == 1 && *cold.lock().await);

    let failed = Mutex::new(false);
    let failures = AtomicUsize::new(0);
    let result: Result<(), _> = start_fixture(&failed, async || {
        failures.fetch_add(1, Ordering::SeqCst);
        Err(interrupted())
    })
    .await;
    ensure!(result.is_err() && failures.load(Ordering::SeqCst) == 2);
    ensure!(!*failed.lock().await);

    let denied: Result<(), _> = start_fixture(&failed, async || {
        failures.fetch_add(1, Ordering::SeqCst);
        Err(TestcontainersError::Client(ClientError::PullImage {
            descriptor: "image".into(),
            err: DockerError::from(std::io::Error::from(
                std::io::ErrorKind::PermissionDenied,
            )),
        }))
    })
    .await;
    ensure!(denied.is_err() && failures.load(Ordering::SeqCst) == 3);
    let container: Result<(), _> = start_fixture(&failed, async || {
        failures.fetch_add(1, Ordering::SeqCst);
        Err(TestcontainersError::Io(std::io::Error::other(
            "bytes remaining on stream",
        )))
    })
    .await;
    ensure!(container.is_err() && failures.load(Ordering::SeqCst) == 4);
    Ok(())
}

struct RegistryStorage {
    lakefs: String,
    s3: String,
    s3_client: S3Client,
    _lakefs: ContainerAsync<GenericImage>,
    _rustfs: ContainerAsync<GenericImage>,
}

impl RegistryStorage {
    async fn start(scenario: &str) -> Result<Self> {
        let network =
            format!("galadril-registry-{scenario}-{}", std::process::id());
        let rustfs_name =
            format!("galadril-rustfs-{scenario}-{}", std::process::id());
        let rustfs = start_fixture(&RUSTFS_READY, async || GenericImage::new(
            "rustfs/rustfs",
            "1.0.1@sha256:1803faef57627e2d9c2e7d89d655d712ddded5389040054987163043fecb6a3c",
        )
        .with_exposed_port(9000.tcp())
        .with_wait_for(WaitFor::seconds(5))
        .with_network(&network)
        .with_container_name(&rustfs_name)
        .with_cmd([
            "rustfs",
            "/data",
        ])
        .with_env_var("RUSTFS_ACCESS_KEY", "minioadmin")
        .with_env_var("RUSTFS_SECRET_KEY", "minioadmin")
        .with_env_var("RUSTFS_CONSOLE_ENABLE", "false")
        .start()
        .await)
        .await
        .context("RustFS test container failed")?;
        let s3_endpoint = format!(
            "http://127.0.0.1:{}",
            rustfs.get_host_port_ipv4(9000).await?
        );
        let s3_client = S3Client::from_conf(
            aws_sdk_s3::config::Builder::new()
                .behavior_version_latest()
                .endpoint_url(&s3_endpoint)
                .region(Region::new("us-east-1"))
                .credentials_provider(Credentials::new(
                    "minioadmin",
                    "minioadmin",
                    None,
                    None,
                    "testcontainers",
                ))
                .force_path_style(true)
                .build(),
        );
        s3_client.create_bucket().bucket("lake").send().await?;
        let lakefs = start_fixture(&LAKEFS_READY, async || GenericImage::new(
            "treeverse/lakefs",
            "1.88.0@sha256:237a17c6b2d85ba71912aaf82ac61f17dcb4c1884301ff4638bd3d55fa4cb4d0",
        )
            .with_exposed_port(8000.tcp())
            .with_wait_for(WaitFor::seconds(5))
            .with_network(&network)
            .with_env_var("LAKEFS_DATABASE_TYPE", "local")
            .with_env_var("LAKEFS_BLOCKSTORE_TYPE", "s3")
            .with_env_var(
                "LAKEFS_BLOCKSTORE_S3_ENDPOINT",
                format!("http://{rustfs_name}:9000"),
            )
            .with_env_var("LAKEFS_BLOCKSTORE_S3_FORCE_PATH_STYLE", "true")
            .with_env_var("LAKEFS_BLOCKSTORE_S3_REGION", "us-east-1")
            .with_env_var(
                "LAKEFS_BLOCKSTORE_S3_CREDENTIALS_ACCESS_KEY_ID",
                "minioadmin",
            )
            .with_env_var(
                "LAKEFS_BLOCKSTORE_S3_CREDENTIALS_SECRET_ACCESS_KEY",
                "minioadmin",
            )
            .with_env_var(
                "LAKEFS_AUTH_ENCRYPT_SECRET_KEY",
                "development-only-lakefs-encryption-key",
            )
            .with_env_var("LAKEFS_INSTALLATION_USER_NAME", "registry")
            .with_env_var(
                "LAKEFS_INSTALLATION_ACCESS_KEY_ID",
                "registry-access",
            )
            .with_env_var(
                "LAKEFS_INSTALLATION_SECRET_ACCESS_KEY",
                "registry-secret",
            )
            .with_env_var("LAKEFS_STATS_ENABLED", "false")
            .with_env_var("LAKEFS_USAGE_REPORT_ENABLED", "false")
            .start()
            .await)
            .await
            .context("lakeFS test container failed")?;
        let lakefs_endpoint = format!(
            "http://127.0.0.1:{}",
            lakefs.get_host_port_ipv4(8000).await?
        );
        Ok(Self {
            lakefs: lakefs_endpoint,
            s3: s3_endpoint,
            s3_client,
            _lakefs: lakefs,
            _rustfs: rustfs,
        })
    }

    fn source_store(&self) -> Result<LakeFsStore> {
        source_store(&self.lakefs, &self.s3)
    }

    async fn assert_artifact(&self, path: &str) -> Result<()> {
        let repository =
            self.source_store()?.repository_for_tenant("tenant_a")?;
        let artifact = HttpClient::builder()
            .no_proxy()
            .timeout(Duration::from_secs(5))
            .build()?
            .get(format!(
                "{}/api/v1/repositories/{repository}/refs/main/objects",
                self.lakefs
            ))
            .query(&[("path", path)])
            .basic_auth("registry-access", Some("registry-secret"))
            .send()
            .await?;
        ensure!(
            artifact.status().is_success(),
            "lakeFS logical artifact is missing: {path}"
        );
        Ok(())
    }
}

async fn run_registry(
    registry: Registry<LakeFsStore>,
    exercise: impl AsyncFnOnce(RegistryClient) -> Result<()>,
) -> Result<()> {
    let service =
        RegistryGrpc::new(Arc::new(registry)).with_gateway_key(&[9u8; 32])?;
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let address = listener.local_addr()?;
    let client =
        registry_client_with_key(&format!("http://{address}"), &[9u8; 32])?;
    let shutdown = Notify::new();
    let server = Server::builder()
        .add_service(RegistryServer::new(service))
        .serve_with_incoming_shutdown(
            TcpListenerStream::new(listener),
            shutdown.notified(),
        );
    let scenario = async {
        let result = exercise(client).await;
        shutdown.notify_one();
        result
    };
    let (server_result, scenario_result) = tokio::join!(server, scenario);
    server_result?;
    scenario_result
}

const PEOPLE_SOURCE: &str = r#"ontology people version "1.0.0" {
        entity Person { field name: String; }
        struct MetadataOnly {}
        access MetadataOnly {
            resource: "gol_resource";
            permission read_access { relation: "read"; cedar: "Gol::Action::\"read\""; }
            permission transfer { relation: "transfer"; cedar: "Gol::Action::\"transfer\""; }
            permission describe { relation: "describe"; cedar: "Gol::Action::\"describe\""; }
        }
        access Person {
            resource: "gol_resource";
            permission read_access { relation: "read"; cedar: "Gol::Action::\"read\""; }
            permission write_access { relation: "write"; cedar: "Gol::Action::\"write\""; }
            permission describe { relation: "describe"; cedar: "Gol::Action::\"describe\""; }
            permission transfer { relation: "transfer"; cedar: "Gol::Action::\"transfer\""; }
        }
}"#;

#[tokio::test]
async fn grpc_gol_publication_retains_authority_and_generation_pins()
-> Result<()> {
    let storage = RegistryStorage::start("gol").await?;
    storage
        .s3_client
        .create_bucket()
        .bucket("ontology-artifacts")
        .send()
        .await?;
    let spice = GenericImage::new("authzed/spicedb", "v1.56.2")
        .with_exposed_port(50051.tcp())
        .with_exposed_port(8443.tcp())
        .with_wait_for(WaitFor::message_on_stderr(
            "http server started serving",
        ))
        .with_cmd([
            "serve-testing",
            "--http-enabled",
            "--http-addr=:8443",
            "--skip-release-check=true",
        ])
        .start()
        .await?;
    let spice_http =
        format!("http://127.0.0.1:{}", spice.get_host_port_ipv4(8443).await?);
    spice_post(&spice_http, "/v1/schema/write", json!({"schema":SCHEMA}))
        .await?;
    let owner =
        relationship("ontology", "tenant_a/people", "owner", "user", "test");
    spice_post(&spice_http,"/v1/relationships/write",json!({"updates":[
        {"operation":"OPERATION_TOUCH","relationship":relationship("tenant","tenant_a","member","user","test")},
        {"operation":"OPERATION_TOUCH","relationship":relationship("ontology","tenant_a/people","parent","tenant","tenant_a")},
        {"operation":"OPERATION_TOUCH","relationship":owner.clone()}
    ]})).await?;
    let metadata = metadata::SpiceDbMetadata::connect(
        &format!(
            "http://127.0.0.1:{}",
            spice.get_host_port_ipv4(50051).await?
        ),
        SPICE_TOKEN,
    )
    .await?;

    let approval: GolAuthorityConfig = serde_json::from_str(APPROVAL)?;
    let versioning = VersioningChecks::default();
    let publication_client = aws_sdk_s3::Client::from_conf(
        storage
            .s3_client
            .config()
            .to_builder()
            .interceptor(versioning.clone())
            .build(),
    );
    let publication = GolPublicationConfig::new(
        publication_client,
        "ontology-artifacts",
        approval,
        registered_external_types()?,
        Arc::new(metadata),
    )?;
    let approvals = json!({"capabilities": [
        {
            "capability_id":"fixture.resource.people", "capability_version":"1.0.0",
            "resource_resolver_binding": {
                "artifact_sha256": "a".repeat(64), "workload_alias":"fixture-resource",
                "transfer_symbol":"people::Person", "projection_version":1
            }
        },
        {
            "capability_id":"fixture.resource.read_only", "capability_version":"1.0.0",
            "resource_resolver_binding": {
                "artifact_sha256": "c".repeat(64), "workload_alias":"fixture-read-only",
                "transfer_symbol":"people::MetadataOnly", "projection_version":1
            }
        }
    ]});
    let registry = Registry::new(storage.source_store()?)
        .with_gol(publication)
        .with_executable_capability_catalog(
            galadril_registry::capabilities::ExecutableCapabilityCatalog::parse(
                &serde_json::to_vec(&approvals)?
            )?
        );

    run_registry(registry, async |mut client| {
        let source_revision =
            save_people(&mut client, PEOPLE_SOURCE.into(), None)
                .await?
                .source_revision;
        verify_pinned_sources(
            &storage,
            &mut client,
            &source_revision,
            &versioning,
        )
        .await?;

        let plan = PublicationPlan::preview(
            &mut client,
            "people",
            source_revision,
            &[],
        )
        .await?;
        let validation = plan.validate(&mut client).await?;
        ensure!(validation.status == "valid", "{:?}", validation.diagnostics);
        let first = plan.publish(&mut client, None).await?;
        assert_resource_resolver_requires_a_compiled_transfer(&mut client)
            .await?;
        let remote = RemoteStore::connect_namespace(
            storage.s3_client.clone(),
            "ontology-artifacts",
            "tenant_a",
            format!("t_{:x}", Sha256::digest(b"tenant_a")).parse()?,
            "people".parse()?,
            RemoteOptions::default(),
        )
        .await?;
        let first_generation = first.generation.parse()?;
        let snapshot = remote.open_generation(first_generation).await?;
        assert_publication_grants(&spice_http, &snapshot, &plan.revision)
            .await?;

        assert_revoked_publication_fails(
            &mut client,
            &spice_http,
            &remote,
            &owner,
            &plan,
            first_generation,
        )
        .await?;
        let second = replace_active_generation(
            &mut client,
            &remote,
            &snapshot,
            &plan,
            first_generation,
        )
        .await?;
        assert_publication_cycle_rejected(
            &mut client,
            &spice_http,
            &remote,
            second,
        )
        .await?;

        assert_pinned_pipeline(&mut client).await?;
        storage.assert_artifact("gol/sources.json").await
    })
    .await
}

async fn assert_resource_resolver_requires_a_compiled_transfer(
    client: &mut RegistryClient,
) -> Result<()> {
    let release = "fixture.resource.read_only";
    client
        .set_executable_capability_activation(
            proto::SetExecutableCapabilityActivationRequest {
                tenant_id: "tenant_a".into(),
                capability_id: release.into(),
                capability_version: "1.0.0".into(),
                desired_state: proto::ExecutableCapabilityState::Active.into(),
                expected_activation_revision: None,
                actor_id: "test".into(),
                ..Default::default()
            },
        )
        .await?;
    let revision = bind_resource_fixture(
        client,
        "read-only",
        Some(release),
        "people::MetadataOnly",
    )
    .await?;
    ensure!(
        client
            .publish_pipeline(proto::PublishPipelineRequest {
                tenant_id: "tenant_a".into(),
                pipeline_id: "read-only".into(),
                revision_id: revision,
            })
            .await
            .is_err(),
        "A selected symbol with metadata routes but no compiled value Transfer cannot authorize a resource resolver"
    );
    assert_protected_resource_role(client).await
}

async fn assert_protected_resource_role(
    client: &mut RegistryClient,
) -> Result<()> {
    const CAPABILITY: &str = "fixture.resource.people";
    let transition = |to: proto::ExecutableCapabilityState, expected| {
        proto::SetExecutableCapabilityActivationRequest {
            tenant_id: "tenant_a".into(),
            capability_id: CAPABILITY.into(),
            capability_version: "1.0.0".into(),
            desired_state: to.into(),
            expected_activation_revision: expected,
            actor_id: "test".into(),
            ..Default::default()
        }
    };
    let active = client
        .set_executable_capability_activation(transition(
            proto::ExecutableCapabilityState::Active,
            None,
        ))
        .await?
        .into_inner();
    let revision = bind_resource_fixture(
        client,
        "resource",
        Some(CAPABILITY),
        "people::Person",
    )
    .await?;
    client
        .publish_pipeline(proto::PublishPipelineRequest {
            tenant_id: "tenant_a".into(),
            pipeline_id: "resource".into(),
            revision_id: revision.clone(),
        })
        .await?;
    let request = proto::GetGolBindingRequest {
        tenant_id: "tenant_a".into(),
        pipeline_id: "resource".into(),
        pipeline_revision_id: revision.clone(),
        block_id: "terminal".into(),
    };
    let gol = client.get_gol_binding(request.clone()).await?.into_inner();
    let authored_approval = client
        .put_binding(proto::PutBindingRequest {
            tenant_id: "tenant_a".into(),
            binding: Some(gol.clone()),
            expected_revision_id: revision.clone(),
        })
        .await
        .err()
        .context("Runtime projection accepted in a binding write")?;
    assert_eq!(authored_approval.code(), tonic::Code::InvalidArgument);
    let selected = gol
        .resource_resolver
        .context("Published resolver role unavailable")?;
    let approved = selected.release.context("Resolver release unavailable")?;
    let runtime = client
        .get_runtime_pipeline(proto::GetRuntimePipelineRequest {
            tenant_id: "tenant_a".into(),
            pipeline_id: "resource".into(),
            revision_id: revision.clone(),
        })
        .await?
        .into_inner();
    assert_eq!(selected.tenant_id, "tenant_a");
    assert_eq!(selected.pipeline_id, "resource");
    assert_eq!(selected.pipeline_revision_id, revision);
    assert_eq!(selected.block_id, "terminal");
    assert_eq!(selected.capability_id, CAPABILITY);
    assert_eq!(selected.capability_version, "1.0.0");
    assert_eq!(
        Some(selected.activation_revision),
        active.activation_revision
    );
    assert_eq!(
        selected.publication_sha256,
        format!("{:x}", Sha256::digest(runtime.definition_json))
    );
    assert_eq!(gol.symbols, ["people::Person"]);
    assert_eq!(approved.artifact_sha256, "a".repeat(64));
    assert_eq!(approved.workload_alias, "fixture-resource");
    assert_eq!(approved.transfer_symbol, "people::Person");
    assert_eq!(approved.projection_version, 1);

    let plain =
        bind_resource_fixture(client, "plain", None, "people::Person").await?;
    client
        .publish_pipeline(proto::PublishPipelineRequest {
            tenant_id: "tenant_a".into(),
            pipeline_id: "plain".into(),
            revision_id: plain.clone(),
        })
        .await?;
    assert!(
        client
            .get_gol_binding(proto::GetGolBindingRequest {
                pipeline_id: "plain".into(),
                pipeline_revision_id: plain,
                ..request.clone()
            })
            .await?
            .into_inner()
            .resource_resolver
            .is_none()
    );
    client
        .put_tenant(proto::PutTenantRequest {
            tenant_id: "tenant_b".into(),
        })
        .await?;
    assert!(
        client
            .get_gol_binding(proto::GetGolBindingRequest {
                tenant_id: "tenant_b".into(),
                ..request.clone()
            })
            .await
            .is_err()
    );
    client
        .set_executable_capability_activation(transition(
            proto::ExecutableCapabilityState::Revoked,
            active.activation_revision.clone(),
        ))
        .await?;
    let denied = client
        .get_gol_binding(request)
        .await
        .err()
        .context("Revoked role returned")?;
    assert_eq!(denied.code(), tonic::Code::FailedPrecondition);
    let history = client
        .get_pipeline(proto::GetPipelineRequest {
            tenant_id: "tenant_a".into(),
            pipeline_id: "resource".into(),
            revision_id: Some(revision),
        })
        .await?
        .into_inner();
    let history: Value = serde_json::from_slice(&history.definition_json)?;
    assert_eq!(
        history.pointer("/pipeline/0/resource_resolver"),
        Some(
            &json!({"capability_id":CAPABILITY,"capability_version":"1.0.0"})
        )
    );
    Ok(())
}

async fn bind_resource_fixture(
    client: &mut RegistryClient,
    pipeline: &str,
    capability: Option<&str>,
    symbol: &str,
) -> Result<String> {
    let mut step =
        json!({"step":"terminal","type":"sink","input_from":["source"]});
    if let Some(capability) = capability {
        step.as_object_mut().context("missing fixture step")?.insert(
            "resource_resolver".to_owned(),
            json!({"capability_id":capability,"capability_version":"1.0.0"}),
        );
    }
    let definition = json!({"name":pipeline, "sources":[{"id":"source"}], "pipeline":[step]});
    let draft = client
        .put_pipeline(proto::PutPipelineRequest {
            tenant_id: "tenant_a".into(),
            pipeline_id: pipeline.into(),
            name: pipeline.into(),
            owner_id: "test".into(),
            author_id: "test".into(),
            message: "Create resource publication".into(),
            definition_json: serde_json::to_vec(&definition)?,
            expected_revision_id: None,
            create_only: true,
            authoring_command_json: None,
        })
        .await?
        .into_inner();
    let binding = client
        .put_binding(proto::PutBindingRequest {
            tenant_id: "tenant_a".into(),
            expected_revision_id: draft.head_revision_id,
            binding: Some(proto::GolBinding {
                pipeline_id: pipeline.into(),
                block_id: "terminal".into(),
                ontology_id: "people".into(),
                symbols: vec![symbol.into()],
                ..proto::GolBinding::default()
            }),
        })
        .await?
        .into_inner();
    Ok(binding.head_revision_id)
}

async fn save_people(
    client: &mut RegistryClient,
    text: String,
    expected_revision: Option<String>,
) -> Result<proto::GolSummary> {
    client
        .save_gol_ontology(proto::SaveGolOntologyRequest {
            tenant_id: "tenant_a".into(),
            ontology_id: "people".into(),
            display_name: "People".into(),
            files: vec![proto::GolFile {
                path: "people.gol".into(),
                text,
            }],
            author: "test".into(),
            expected_revision,
            origin: None,
        })
        .await?
        .into_inner()
        .summary
        .context("missing People source summary")
}

async fn verify_pinned_sources(
    storage: &RegistryStorage,
    client: &mut RegistryClient,
    revision: &str,
    versioning: &VersioningChecks,
) -> Result<()> {
    let metadata = storage
        .source_store()?
        .load("tenant_a", Some(revision))
        .await?;
    let record = metadata
        .state
        .ontologies
        .get("people")
        .context("source metadata")?;
    assert!(
        record.files.is_empty(),
        "catalog reads eagerly opened source files"
    );
    assert_eq!(
        record.source_digest.len(),
        64,
        "source digest must pin immutable content"
    );
    concurrent_source_replacements_are_isolated(
        &storage.lakefs,
        &storage.s3,
        revision,
        PEOPLE_SOURCE,
    )
    .await?;

    let request = proto::GetGolWorkspaceRequest {
        tenant_id: "tenant_a".into(),
        ontology_id: "people".into(),
        source_revision: Some(revision.into()),
    };
    let checks_before = versioning.0.load(Ordering::Relaxed);
    let mut reads = tokio::task::JoinSet::new();
    let start = Arc::new(tokio::sync::Barrier::new(8));
    for _ in 0..8 {
        let mut reader = client.clone();
        let request = request.clone();
        let start = Arc::clone(&start);
        reads.spawn(async move {
            start.wait().await;
            reader.get_gol_workspace(request).await
        });
    }
    while let Some(read) = reads.join_next().await {
        assert_eq!(read??.into_inner().files.len(), 1, "missing source file");
    }
    let read = client.get_gol_workspace(request).await?.into_inner();
    assert_eq!(
        versioning.0.load(Ordering::Relaxed) - checks_before,
        1,
        "cold burst and warm read must share the same archive connection"
    );
    let file = read.files.first().context("missing pinned source")?;
    assert_eq!(file.path, "people.gol");
    assert_eq!(file.text, PEOPLE_SOURCE);
    Ok(())
}

struct PublicationPlan {
    ontology: &'static str,
    revision: String,
    pin: String,
    owners: Vec<String>,
}

impl PublicationPlan {
    async fn preview(
        client: &mut RegistryClient,
        ontology: &'static str,
        revision: String,
        owners: &[&str],
    ) -> Result<Self> {
        let owners = owners
            .iter()
            .map(|owner| (*owner).to_owned())
            .collect::<Vec<_>>();
        let preview = client
            .preview_gol_dependencies(proto::PreviewGolDependenciesRequest {
                tenant_id: "tenant_a".into(),
                ontology_id: ontology.into(),
                source_revision: revision.clone(),
                approved_owners: owners.clone(),
            })
            .await?
            .into_inner();
        let pin = preview
            .plan_pin
            .context("missing complete dependency plan")?;
        Ok(Self {
            ontology,
            revision,
            pin,
            owners,
        })
    }

    async fn validate(
        &self,
        client: &mut RegistryClient,
    ) -> Result<proto::GolValidation> {
        Ok(client
            .validate_gol_ontology(proto::ValidateGolOntologyRequest {
                tenant_id: "tenant_a".into(),
                ontology_id: self.ontology.into(),
                source_revision: self.revision.clone(),
                plan_pin: self.pin.clone(),
                approved_owners: self.owners.clone(),
            })
            .await?
            .into_inner())
    }

    async fn publish(
        &self,
        client: &mut RegistryClient,
        expected_generation: Option<Generation>,
    ) -> Result<proto::GolPublication, tonic::Status> {
        Ok(client
            .publish_gol_ontology(proto::PublishGolOntologyRequest {
                tenant_id: "tenant_a".into(),
                ontology_id: self.ontology.into(),
                source_revision: self.revision.clone(),
                expected_generation: expected_generation
                    .map(|generation| generation.to_string()),
                author_id: "test".into(),
                plan_pin: self.pin.clone(),
                approved_owners: self.owners.clone(),
            })
            .await?
            .into_inner())
    }
}

async fn assert_publication_grants(
    spice: &str,
    snapshot: &galadril_ontology::archive::remote::RemoteArchive,
    revision: &str,
) -> Result<()> {
    let provenance = snapshot
        .provenance()
        .context("missing active source provenance")?;
    assert_eq!(provenance.source_revision.as_ref(), revision);
    let symbol = provenance
        .candidates
        .iter()
        .find(|symbol| symbol.key().name().as_str() == "Person")
        .context("missing Person symbol")?;
    let schema = Instance {
        tenant: "tenant_a".into(),
        owner: symbol.clone(),
        id: "__schema".into(),
    }
    .object_id()
    .context("schema identity")?;
    assert!(check(spice, &schema, "describe").await?);
    assert!(
        !check(spice, &schema, "mailbox_owner").await?,
        "publishing must not grant mailbox ownership"
    );
    let data = Instance {
        tenant: "tenant_a".into(),
        owner: symbol.clone(),
        id: "real-data".into(),
    }
    .object_id()
    .context("data identity")?;
    assert!(
        !check(spice, &data, "read").await?,
        "publishing must not grant data access"
    );
    Ok(())
}

async fn assert_revoked_publication_fails(
    client: &mut RegistryClient,
    spice: &str,
    remote: &RemoteStore,
    owner: &Value,
    plan: &PublicationPlan,
    active: Generation,
) -> Result<()> {
    spice_post(spice, "/v1/relationships/write", json!({"updates":[{"operation":"OPERATION_DELETE","relationship":owner}]})).await?;
    let rejected = plan
        .publish(client, Some(active))
        .await
        .err()
        .context("revoked publisher activated a generation")?;
    assert!(
        rejected
            .message()
            .contains("publisher permission is absent"),
        "unexpected publication refusal: {rejected}"
    );
    assert_eq!(
        remote.active().await?,
        Some(active),
        "failed provisioning changed the active manifest"
    );
    spice_post(spice, "/v1/relationships/write", json!({"updates":[{"operation":"OPERATION_TOUCH","relationship":owner}]})).await?;
    Ok(())
}

async fn replace_active_generation(
    client: &mut RegistryClient,
    remote: &RemoteStore,
    snapshot: &galadril_ontology::archive::remote::RemoteArchive,
    plan: &PublicationPlan,
    first: Generation,
) -> Result<Generation> {
    let head = client
        .get_gol_workspace(proto::GetGolWorkspaceRequest {
            tenant_id: "tenant_a".into(),
            ontology_id: "people".into(),
            source_revision: None,
        })
        .await?
        .into_inner()
        .summary
        .context("missing current workspace")?;
    let draft = save_people(
        client,
        format!("{PEOPLE_SOURCE}\n"),
        Some(head.source_revision),
    )
    .await?;
    assert_eq!(draft.active_generation, Some(first.to_string()));
    assert_eq!(
        draft.active_source_revision.as_deref(),
        Some(plan.revision.as_str())
    );
    assert_ne!(
        draft.source_revision, plan.revision,
        "saving a draft lost the publication baseline"
    );

    let second = plan
        .publish(client, Some(first))
        .await?
        .generation
        .parse()?;
    assert_ne!(second, first);
    assert_eq!(
        snapshot.generation(),
        first,
        "existing generation lease changed during activation"
    );
    let provenance = snapshot
        .provenance()
        .context("existing generation lease lost its source provenance")?;
    assert_eq!(provenance.source_revision.as_ref(), plan.revision);
    assert!(
        remote.open_generation(first).await.is_err(),
        "retired generation was reopened"
    );
    Ok(second)
}

async fn assert_publication_cycle_rejected(
    client: &mut RegistryClient,
    spice: &str,
    remote: &RemoteStore,
    active: Generation,
) -> Result<()> {
    spice_post(spice, "/v1/relationships/write", json!({"updates":[
        {"operation":"OPERATION_TOUCH","relationship":relationship("ontology","tenant_a/workspace=2Econsumer","parent","tenant","tenant_a")},
        {"operation":"OPERATION_TOUCH","relationship":relationship("ontology","tenant_a/workspace=2Econsumer","owner","user","test")}
    ]})).await?;
    let consumer = client.save_gol_ontology(proto::SaveGolOntologyRequest {
        tenant_id: "tenant_a".into(),
        ontology_id: "workspace.consumer".into(),
        display_name: "Consumer".into(),
        files: vec![proto::GolFile {
            path: "consumer.gol".into(),
            text: "ontology workspace.consumer version \"1.0.0\" { import people version \"1.0.0\"; }".into(),
        }],
        author: "test".into(),
        expected_revision: None,
        origin: None,
    }).await?.into_inner().summary.context("consumer summary")?;
    let plan = PublicationPlan::preview(
        client,
        "workspace.consumer",
        consumer.source_revision.clone(),
        &["people"],
    )
    .await?;
    plan.publish(client, None).await?;

    let cyclic_source = PEOPLE_SOURCE.replacen("ontology people version \"1.0.0\" {", "ontology people version \"1.0.0\" { import workspace.consumer version \"1.0.0\";", 1);
    let cyclic =
        save_people(client, cyclic_source, Some(consumer.source_revision))
            .await?;
    let plan = PublicationPlan::preview(
        client,
        "people",
        cyclic.source_revision,
        &["workspace.consumer"],
    )
    .await?;
    let validation = plan.validate(client).await?;
    assert_eq!(
        validation.status, "valid",
        "a publication cycle is not a GOL type error: {:?}",
        validation.diagnostics
    );
    let rejected = plan
        .publish(client, Some(active))
        .await
        .err()
        .context("a dependency reintroduced an older root generation")?;
    assert!(rejected.message().starts_with("gol::publication_cycle"));
    assert_eq!(
        remote.active().await?,
        Some(active),
        "publication cycle changed active generation"
    );
    Ok(())
}

#[tokio::test]
async fn grpc_executable_activation_and_revocation_survive_a_registry_restart()
-> Result<()> {
    use galadril_registry::capabilities::ExecutableCapabilityCatalog;
    use proto::ExecutableCapabilityState as State;

    const ID: &str = "fixture.algorithm.classify";
    const VERSION: &str = "1.0.0";
    let store = RegistryStorage::start("executable-activation").await?;
    let catalogue = serde_json::to_vec(&json!({"capabilities": [{
        "capability_id": ID,
        "capability_version": VERSION,
        "capability_binding": {
            "artifact_sha256": "c".repeat(64), "projection_version": 1,
            "input_path": "data.label", "output_key": "classification"
        }
    }]}))?;
    let registry = || -> Result<_> {
        Ok(Registry::new(store.source_store()?)
            .with_executable_capability_catalog(
                ExecutableCapabilityCatalog::parse(&catalogue)?,
            ))
    };
    let selection = || proto::ResolveExecutableCapabilityRequest {
        tenant_id: "tenant_a".into(),
        capability_id: ID.into(),
        capability_version: Some(VERSION.into()),
    };
    let transition = |to: State, expected_activation_revision| {
        proto::SetExecutableCapabilityActivationRequest {
            tenant_id: "tenant_a".into(),
            capability_id: ID.into(),
            capability_version: VERSION.into(),
            desired_state: to.into(),
            expected_activation_revision,
            actor_id: "authorized-test-principal".into(),
            ..Default::default()
        }
    };

    run_registry(registry()?, async |mut client| {
        client
            .put_tenant(proto::PutTenantRequest {
                tenant_id: "tenant_a".into(),
            })
            .await?;
        let active = client
            .set_executable_capability_activation(transition(
                State::Active,
                None,
            ))
            .await?
            .into_inner();
        assert_eq!(active.state, State::Active as i32);
        assert!(active.activation_revision.is_some());
        Ok(())
    })
    .await?;

    run_registry(registry()?, async |mut client| {
        let active = client
            .resolve_executable_capability(selection())
            .await?
            .into_inner();
        assert_eq!(active.state, State::Active as i32);
        assert!(active.release.is_some());
        let revoked = client
            .set_executable_capability_activation(transition(
                State::Revoked,
                active.activation_revision.clone(),
            ))
            .await?
            .into_inner();
        assert_eq!(revoked.state, State::Revoked as i32);
        assert_ne!(revoked.activation_revision, active.activation_revision);
        Ok(())
    })
    .await?;

    run_registry(registry()?, async |mut client| {
        let revoked = client
            .resolve_executable_capability(selection())
            .await?
            .into_inner();
        assert_eq!(revoked.state, State::Revoked as i32);
        assert!(revoked.release.is_none());
        assert!(revoked.activation_revision.is_some());
        Ok(())
    })
    .await?;
    store.assert_artifact("pipeline/state.json").await
}

#[tokio::test]
async fn grpc_pipeline_workflow_and_tenant_catalog_persist_in_lakefs()
-> Result<()> {
    let storage = RegistryStorage::start("workflow").await?;
    let registry = Registry::new(storage.source_store()?);
    run_registry(registry, async |mut client| {
        assert_pinned_pipeline(&mut client).await?;
        assert_tenant_catalog(&storage, &mut client).await?;
        assert_managed_release(&mut client).await?;
        storage.assert_artifact("pipeline/state.json").await
    })
    .await
}

async fn assert_pinned_pipeline(client: &mut RegistryClient) -> Result<()> {
    let definition_json = serde_json::json!({
        "name": "daily",
        "sources": [{"id": "source"}],
        "pipeline": [{
            "step": "sink",
            "type": "sink",
            "input_from": ["source"],
            "params": {}
        }]
    })
    .to_string()
    .into_bytes();
    let pipeline = client
        .put_pipeline(proto::PutPipelineRequest {
            authoring_command_json: None,
            tenant_id: "tenant_a".to_owned(),
            pipeline_id: "daily".to_owned(),
            name: "Daily".to_owned(),
            owner_id: "owner".to_owned(),
            definition_json: definition_json.clone(),
            author_id: "test".to_owned(),
            message: "create pipeline".to_owned(),
            expected_revision_id: None,
            create_only: true,
        })
        .await?
        .into_inner();
    let read = client
        .get_pipeline(proto::GetPipelineRequest {
            tenant_id: "tenant_a".to_owned(),
            pipeline_id: "daily".to_owned(),
            revision_id: Some(pipeline.head_revision_id),
        })
        .await?
        .into_inner();
    assert_eq!(read.definition_json, definition_json);

    Ok(())
}

async fn assert_tenant_catalog(
    storage: &RegistryStorage,
    client: &mut RegistryClient,
) -> Result<()> {
    assert_eq!(client.discover_tenants().await?, ["tenant_a"]);
    client
        .put_tenant(proto::PutTenantRequest {
            tenant_id: "tenant_b".to_owned(),
        })
        .await?;
    assert_eq!(client.discover_tenants().await?, ["tenant_a", "tenant_b"]);
    let mismatched_confirmation = client
        .delete_tenant(proto::DeleteTenantRequest {
            tenant_id: "tenant_b".into(),
            confirmation_tenant_id: "tenant_a".into(),
        })
        .await
        .err()
        .context("mismatched confirmation deleted the tenant")?;
    assert_eq!(mismatched_confirmation.code(), tonic::Code::InvalidArgument);
    assert_eq!(client.discover_tenants().await?, ["tenant_a", "tenant_b"]);

    client
        .delete_tenant(proto::DeleteTenantRequest {
            tenant_id: "tenant_b".to_owned(),
            confirmation_tenant_id: "tenant_b".to_owned(),
        })
        .await?;
    assert_eq!(client.discover_tenants().await?, ["tenant_a"]);

    let validation = client
        .validate_tenants(proto::ValidateTenantsRequest {
            tenant_ids: vec!["tenant_a".to_owned()],
        })
        .await?
        .into_inner();
    assert_eq!(validation.tenants.len(), 1);
    assert_eq!(
        validation
            .tenants
            .first()
            .context("missing tenant validation")?
            .tenant_id,
        "tenant_a"
    );
    let listed = storage
        .s3_client
        .list_objects_v2()
        .bucket("lake")
        .prefix("tenant_a/_registry/tenant.json")
        .send()
        .await?;
    assert_eq!(listed.contents().len(), 1);
    let repository =
        storage.source_store()?.repository_for_tenant("tenant_a")?;
    let branch = HttpClient::builder()
        .no_proxy()
        .build()?
        .get(format!(
            "{}/api/v1/repositories/{repository}/branches/main",
            storage.lakefs
        ))
        .basic_auth("registry-access", Some("registry-secret"))
        .timeout(Duration::from_secs(5))
        .send()
        .await?;
    ensure!(
        branch.status().is_success(),
        "lakeFS branch was not created"
    );
    Ok(())
}

async fn assert_managed_release(client: &mut RegistryClient) -> Result<()> {
    let mut managed = client.put_pipeline(proto::PutPipelineRequest {
        tenant_id: "tenant_a".to_owned(), pipeline_id: "managed".to_owned(), name: "Managed".to_owned(), owner_id: "owner".to_owned(),
        definition_json: serde_json::to_vec(&serde_json::json!({"name":"Managed","sources":[],"pipeline":[]}))?,
        author_id: "owner".to_owned(), message: "Incomplete draft".to_owned(), expected_revision_id: None, create_only: true,
        authoring_command_json: Some(serde_json::to_vec(&galadril_registry::authoring::AuthoringCommand::SaveDraft { branch: "main".to_owned() })?),
    }).await?.into_inner();
    ensure!(managed.published_revision_id.is_none());
    let saved = client
        .get_pipeline(proto::GetPipelineRequest {
            tenant_id: "tenant_a".to_owned(),
            pipeline_id: "managed".to_owned(),
            revision_id: Some(managed.head_revision_id.clone()),
        })
        .await?
        .into_inner();
    ensure!(saved.definition_json == managed.definition_json);
    let definition = serde_json::json!({"name":"Managed","sources":[{"id":"mail","topic":"raw","match_pattern":".*","schema_path":"email.avsc"}],"pipeline":[{"step":"sink","type":"sink","input_from":["mail"]}],"editor":{"positions":{"mail":{"x":12,"y":48}}}});
    let commands = [
        galadril_registry::authoring::AuthoringCommand::SaveDraft {
            branch: "main".to_owned(),
        },
        galadril_registry::authoring::AuthoringCommand::CreateBranch {
            branch: "review".to_owned(),
            from_branch: "main".to_owned(),
        },
        galadril_registry::authoring::AuthoringCommand::ProposeMerge {
            source_branch: "review".to_owned(),
        },
        galadril_registry::authoring::AuthoringCommand::Merge {
            proposal_id: "review".to_owned(),
            resolutions: Default::default(),
        },
        galadril_registry::authoring::AuthoringCommand::Approve,
        galadril_registry::authoring::AuthoringCommand::Publish,
        galadril_registry::authoring::AuthoringCommand::Deploy,
    ];
    for command in commands {
        let deploying = matches!(
            command,
            galadril_registry::authoring::AuthoringCommand::Deploy
        );
        managed = client
            .put_pipeline(proto::PutPipelineRequest {
                tenant_id: "tenant_a".to_owned(),
                pipeline_id: "managed".to_owned(),
                name: "Managed".to_owned(),
                owner_id: "owner".to_owned(),
                definition_json: serde_json::to_vec(&definition)?,
                author_id: "owner".to_owned(),
                message: "Reviewed workspace transition".to_owned(),
                expected_revision_id: Some(managed.head_revision_id),
                create_only: false,
                authoring_command_json: Some(serde_json::to_vec(&command)?),
            })
            .await?
            .into_inner();
        ensure!(deploying == managed.published_revision_id.is_some());
    }
    let state: galadril_registry::authoring::AuthoringState =
        serde_json::from_slice(&managed.authoring_json)?;
    ensure!(
        state.branches.contains_key("review") && state.proposals.is_empty()
    );
    let immutable = client
        .get_runtime_pipeline(proto::GetRuntimePipelineRequest {
            tenant_id: "tenant_a".to_owned(),
            pipeline_id: "managed".to_owned(),
            revision_id: managed
                .published_revision_id
                .context("deployment missing")?,
        })
        .await?
        .into_inner();
    let restored: serde_json::Value =
        serde_json::from_slice(&immutable.definition_json)?;
    ensure!(
        restored.pointer("/editor/positions/mail/x") ==
            Some(&serde_json::json!(12))
    );

    Ok(())
}

#[tokio::test]
async fn model_bindings_and_platform_inheritance_survive_restart() -> Result<()>
{
    use galadril_registry::domain::models::{Capability, Origin};

    let storage = RegistryStorage::start("model-profiles").await?;
    let profile = |model: &str| {
        serde_json::to_vec(&json!({
            "version":1,"definitions":[{
                "id":"rank","model":model,"capabilities":["reranking"],"modalities":["text"],
                "input_schema":"pairs.v1","output_schema":"scores.v1","max_batch":8,"context":1024,
                "streaming":false,"partition":"none","composition":"single"
            }],
            "connections":[{"id":"private","provider":"example","protocol":"rerank","endpoint":"https://model.example.org/v1","auth":"bearer","credential":"0e27ab8e-fbf4-4a04-bbf8-0a44169df509"}],
            "deployments":[{"id":"deployed","definition":"rank","revision":"v1","available":true,
                "target":{"kind":"remote","connection":"private"}}],
            "bindings":[{"capability":"reranking","deployment":"deployed"}]
        }))
    };
    let mut revision = String::new();
    run_registry(
        Registry::new(storage.source_store()?),
        async |mut client| {
            let response = client
                .put_model_profile(proto::PutModelProfileRequest {
                    tenant_id: String::new(),
                    platform: true,
                    author: "owner".into(),
                    expected_revision: None,
                    profile_json: profile("shared")?,
                })
                .await?
                .into_inner();
            revision = response.revision;
            for tenant in ["a", "b"] {
                let tenant_head = client
                    .put_tenant(proto::PutTenantRequest {
                        tenant_id: tenant.into(),
                    })
                    .await?
                    .into_inner();
                if tenant == "b" {
                    client
                        .put_model_profile(proto::PutModelProfileRequest {
                            tenant_id: tenant.into(),
                            platform: false,
                            author: "tenant-admin".into(),
                            expected_revision: Some(
                                tenant_head.head_revision_id,
                            ),
                            profile_json: profile("custom")?,
                        })
                        .await?;
                }
            }
            Ok(())
        },
    )
    .await?;
    run_registry(
        Registry::new(storage.source_store()?),
        async |mut client| {
            assert_eq!(client.discover_tenants().await?, ["a", "b"]);
            let primary = client
                .model_plan("a", Capability::Reranking, "search")
                .await?;
            assert_eq!(primary.execution.origin, Origin::Platform);
            assert_eq!(primary.execution.profile_revision, revision);
            assert_eq!(primary.execution.model, "shared");
            let custom = client
                .model_plan("b", Capability::Reranking, "search")
                .await?;
            assert_eq!(custom.execution.origin, Origin::TenantDefault);
            assert_eq!(custom.execution.model, "custom");
            assert!(
                client
                    .model_plan("b", Capability::Generation, "search")
                    .await
                    .is_err()
            );
            Ok(())
        },
    )
    .await
}
