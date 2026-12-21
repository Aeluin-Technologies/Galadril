//! Exercise the real S3 and SpiceDB clients against controlled local failures.

use std::convert::Infallible;
use std::future::{Ready, ready};
use std::sync::atomic::AtomicI32;
use std::task::Poll;

use axum::http::{Request, Response, StatusCode};
use galadril_ontology::{ModuleVersion, Version};
use tokio::task::JoinSet;
use tokio::time::timeout;
use tonic::Code;
use tonic::body::Body;

use super::*;

#[derive(Clone)]
struct Provisioning(Arc<AtomicI32>);

impl tonic::server::NamedService for Provisioning {
    const NAME: &'static str = "authzed.api.v1.PermissionsService";
}

impl<B> tonic::codegen::Service<Request<B>> for Provisioning {
    type Error = Infallible;
    type Future = Ready<Result<Self::Response, Self::Error>>;
    type Response = Response<Body>;

    fn poll_ready(
        &mut self,
        _: &mut std::task::Context<'_>,
    ) -> Poll<Result<(), Self::Error>> {
        Poll::Ready(Ok(()))
    }

    fn call(&mut self, request: Request<B>) -> Self::Future {
        assert_eq!(
            request.uri().path(),
            "/authzed.api.v1.PermissionsService/WriteRelationships"
        );
        let mut response = Response::new(Body::default());
        let headers = response.headers_mut();
        headers.insert(
            axum::http::header::CONTENT_TYPE,
            tonic::metadata::GRPC_CONTENT_TYPE,
        );
        headers.insert(
            tonic::Status::GRPC_STATUS,
            self.0.load(Ordering::Relaxed).into(),
        );
        ready(Ok(response))
    }
}

async fn authority(
    servers: &mut JoinSet<Result<()>>,
) -> Result<(String, Arc<AtomicI32>)> {
    let code = Arc::new(AtomicI32::new(Code::PermissionDenied as i32));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let incoming = futures::stream::unfold(listener, |listener| async move {
        let connection =
            listener.accept().await.map(|(connection, _)| connection);
        Some((connection, listener))
    });
    let server = tonic::transport::Server::builder()
        .add_service(Provisioning(Arc::clone(&code)))
        .serve_with_incoming(incoming);
    servers.spawn(async move { Ok(server.await?) });
    Ok((endpoint, code))
}

fn config() -> Result<GolAuthorityConfig> {
    Ok(serde_json::from_str(include_str!(
        "../../../../../infrastructure/gol/authorities.json"
    ))?)
}

#[tokio::test]
async fn source_availability_provisioning_preserves_denials() -> Result<()> {
    let mut servers = JoinSet::new();
    let result =
        timeout(Duration::from_secs(15), provisioning(&mut servers)).await;
    servers.shutdown().await;
    result?
}

async fn provisioning(servers: &mut JoinSet<Result<()>>) -> Result<()> {
    let (endpoint, code) = authority(servers).await?;
    let provider = super::super::super::spicedb::SpiceDb::connect(
        &endpoint,
        "fixture",
        &config()?,
    )
    .await?;
    let instance = Instance {
        tenant: TENANT.into(),
        owner: ModuleVersion::new(PACKAGE.parse()?, Version::new(1, 0, 0))
            .reference("Input".parse()?),
        id: source_instance_id(
            &Sha256::digest(SOURCE.as_bytes()),
            "input",
            "kafka",
            "pipeline_dispatch",
        )?,
    };
    let provision =
        || provider.ensure_source_instance(&instance, SOURCE, USER, PACKAGE);
    for duplicate in [Code::AlreadyExists, Code::FailedPrecondition] {
        code.store(duplicate as i32, Ordering::Relaxed);
        provision().await?;
        let writer = Instance {
            id: "instance:writer".into(),
            ..instance.clone()
        };
        let denied = provider
            .reserve_writer(&writer, SOURCE, USER, PACKAGE)
            .await
            .err()
            .context("Adopted existing identity")?;
        assert_eq!(worker_runtime_failure(&denied), RuntimeError::Denied);
    }
    for (status, expected) in [
        (Code::PermissionDenied, RuntimeError::Denied),
        (Code::Unauthenticated, RuntimeError::Denied),
        (Code::InvalidArgument, RuntimeError::Denied),
        (Code::Unavailable, RuntimeError::Unavailable),
        (Code::DeadlineExceeded, RuntimeError::Unavailable),
        (Code::Aborted, RuntimeError::Unavailable),
        (Code::ResourceExhausted, RuntimeError::Unavailable),
        (Code::Cancelled, RuntimeError::Unavailable),
        (Code::Internal, RuntimeError::Unavailable),
    ] {
        code.store(status as i32, Ordering::Relaxed);
        let failure = provision().await.err().context("Unexpected grant")?;
        assert_eq!(worker_runtime_failure(&failure), expected);
    }
    Ok(())
}

#[tokio::test]
async fn source_availability_head_distinguishes_storage_outages() -> Result<()>
{
    let mut servers = JoinSet::new();
    let result =
        timeout(Duration::from_secs(15), source_head(&mut servers)).await;
    servers.shutdown().await;
    result?
}

async fn source_head(servers: &mut JoinSet<Result<()>>) -> Result<()> {
    use aws_sdk_s3::config::retry::RetryConfig;
    use aws_sdk_s3::config::{Credentials, Region};

    let storage =
        axum::Router::new().fallback(|uri: axum::http::Uri| async move {
            let status = match uri.path().rsplit('/').next() {
                Some("missing") => StatusCode::NOT_FOUND,
                Some("forbidden") => StatusCode::FORBIDDEN,
                Some("outage") => StatusCode::SERVICE_UNAVAILABLE,
                _ => StatusCode::BAD_REQUEST,
            };
            (status, [(axum::http::header::CONNECTION, "close")])
        });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let url = format!("http://{}", listener.local_addr()?);
    servers.spawn(async move { Ok(axum::serve(listener, storage).await?) });
    let client = aws_sdk_s3::Client::from_conf(
        aws_sdk_s3::config::Builder::new()
            .behavior_version_latest()
            .retry_config(RetryConfig::disabled())
            .region(Region::new("us-east-1"))
            .credentials_provider(Credentials::new(
                "test-access",
                "test-secret",
                None,
                None,
                "fixture",
            ))
            .endpoint_url(url)
            .force_path_style(true)
            .build(),
    );
    let (endpoint, _) = authority(servers).await?;
    let service =
        service_with_storage(client, config()?, &endpoint, &endpoint).await?;
    let actor = Actor {
        issuer: "fixture_issuer".into(),
        tenant: TENANT.into(),
        subject_type: "user".into(),
        subject_id: USER.into(),
        cedar: "IAM::User::\"reader\"".parse()?,
        clearance: Clearance::new(Classification::Restricted),
    };
    let state = Arc::new(ExecutionContext::from_inputs(
        &actor.principal(),
        actor.clearance.clone(),
        Flow::new(Classification::Public),
    )?);
    let relationships = service.backend()?.provider.live();
    for (key, expected) in [
        ("missing", RuntimeError::Denied),
        ("forbidden", RuntimeError::Denied),
        ("outage", RuntimeError::Unavailable),
        ("offline", RuntimeError::Unavailable),
    ] {
        if key == "offline" {
            servers.shutdown().await;
        }
        let input = VerifiedInput {
            source_object_id: format!("raw:{TENANT}/{key}").into(),
            revision: "etag".into(),
            flow: Flow::new(Classification::Public),
        };
        let failure = service
            .verify_worker_source(&actor, &input, &[0; 32])
            .await
            .err()
            .context("Unexpected authorization")?;
        assert_eq!(worker_runtime_failure(&failure), expected);
        let dependency = Dependency {
            ontology: String::new(),
            target: String::new(),
            instance_id: input.source_object_id.into_string(),
            revision: input.revision.into_string(),
            operation: Operation::Read,
        };
        let failure = service
            .recheck_dependency(
                &actor,
                &state,
                &QueryContext::default(),
                &dependency,
                &mut BTreeMap::new(),
                &relationships,
            )
            .await
            .err()
            .context("Unexpected dependency authorization")?;
        assert_eq!(worker_runtime_failure(&failure), expected);
    }
    Ok(())
}
