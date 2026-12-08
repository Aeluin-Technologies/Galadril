//! Authenticated transport for Gateway's private GOL worker endpoints.

use std::fs::OpenOptions;
use std::io::Read;
use std::os::unix::fs::OpenOptionsExt as _;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

use opentelemetry::global;
use opentelemetry::propagation::Injector;
use reqwest::header::{CONTENT_TYPE, HeaderMap, HeaderValue};
use reqwest::{Client, StatusCode, Url};
use serde::Serialize;
use serde::de::DeserializeOwned;
use tracing_opentelemetry::OpenTelemetrySpanExt as _;
use uuid::Uuid;

use crate::authorization::*;
use crate::gol::GolError;

const MAX_RESPONSE_BYTES: usize = 2 * 1024 * 1024;
const WORKLOAD_HEADER: &str = "x-galadril-gol-worker-key";
const HANDOFF_HEADER: &str = "x-galadril-gol-handoff-key";
const HANDOFF_ISSUER_PATH: &str = "/run/gol-handoff-secrets/issuer-key";

/// Shares a pooled transport for a single operator-configured Gateway origin.
pub struct GatewayGolClient {
    origin: Url,
    client: Client,
    worker_key_path: Arc<Path>,
    ingress_handoff_issuer: bool,
}

impl GatewayGolClient {
    /// Pins requests to the private Gateway origin and mounted worker key.
    /// A configured path prefix is retained for private proxies.
    ///
    /// # Errors
    ///
    /// Rejects invalid origins and reports HTTP client setup failures.
    pub fn new(
        origin: &str,
        worker_key_path: PathBuf,
    ) -> Result<Self, GolError> {
        if origin.len() > 2048 || origin.chars().any(char::is_control) {
            return Err(GolError::Invalid);
        }
        let origin = Url::parse(origin).map_err(|_| GolError::Invalid)?;
        if !matches!(origin.scheme(), "http" | "https") ||
            origin.host_str().is_none() ||
            !origin.username().is_empty() ||
            origin.password().is_some() ||
            origin.query().is_some() ||
            origin.fragment().is_some() ||
            origin.port() == Some(0) ||
            !worker_key_path.is_absolute() ||
            worker_key_path.as_os_str().len() > 4096
        {
            return Err(GolError::Invalid);
        }

        let client = Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .retry(reqwest::retry::never())
            .connect_timeout(Duration::from_secs(10))
            .timeout(Duration::from_secs(35))
            .build()
            .map_err(|_| GolError::Unavailable)?;

        Ok(Self {
            origin,
            client,
            worker_key_path: Arc::from(worker_key_path),
            ingress_handoff_issuer: false,
        })
    }

    /// Enables exact-input attestations in the ingress-only process.
    /// Provision the dedicated issuer key in ingress and Gateway only. The
    /// ingress process must have no scientific children sharing its mounts.
    /// # Errors
    /// Rejects a missing or invalid dedicated issuer key mount.
    pub fn with_ingress_handoff_issuer(mut self) -> Result<Self, GolError> {
        worker_key(Path::new(HANDOFF_ISSUER_PATH))?;
        self.ingress_handoff_issuer = true;
        Ok(self)
    }
}

/// Private authorization operations the authority must support.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum Rpc {
    /// Opens a scoped execution admission.
    Open,
    /// Resumes command-derived, signed lineage.
    Resume,
    /// Authorizes release while the effect remains in flight.
    Begin,
    /// Authorizes release and binds exact statement evidence.
    BeginAttested,
    /// Completes a held authorization with its observed disposition.
    Finish,
    /// Verifies the scope permitted to read execution state.
    CheckpointLookup,
    /// Seals a completed result for replay.
    CheckpointIssue,
    /// Recovers authorization from a sealed, exact result.
    CheckpointRestore,
    /// Seals a confirmed effect-free native computation.
    CheckpointSealNative,
}

impl Rpc {
    fn path(self) -> &'static str {
        match self {
            Self::Open |
            Self::Resume |
            Self::CheckpointLookup |
            Self::CheckpointIssue |
            Self::CheckpointRestore |
            Self::CheckpointSealNative => "/internal/gol/runtime",
            Self::Begin | Self::BeginAttested | Self::Finish => {
                "/internal/gol/effect"
            },
        }
    }

    fn request_limit(self) -> usize {
        match self {
            Self::Open |
            Self::Resume |
            Self::CheckpointLookup |
            Self::CheckpointIssue |
            Self::CheckpointRestore |
            Self::CheckpointSealNative => 72 * 1024,
            Self::Begin | Self::BeginAttested | Self::Finish => 160 * 1024,
        }
    }
}

impl AuthorizationPort for GatewayGolClient {
    fn has_handoff_issuer(&self) -> bool {
        self.ingress_handoff_issuer
    }

    async fn open_admission(
        &self,
        evidence: &OpenBody<'_>,
    ) -> Result<Lease, GolError> {
        self.request(Rpc::Open, evidence).await
    }

    async fn resume_lineage(
        &self,
        evidence: &ResumeBody<'_>,
    ) -> Result<ResumedAdmission, GolError> {
        self.request(Rpc::Resume, evidence).await
    }

    async fn begin_transfer(
        &self,
        evidence: &Begin<'_>,
    ) -> Result<PermitResponse, GolError> {
        self.request(Rpc::Begin, evidence).await
    }

    async fn begin_attested_transfer(
        &self,
        evidence: &Begin<'_>,
    ) -> Result<PermitResponse, GolError> {
        self.request(Rpc::BeginAttested, evidence).await
    }

    async fn finish_transfer(
        &self,
        evidence: &Finish<'_>,
    ) -> Result<Completed, GolError> {
        self.request(Rpc::Finish, evidence).await
    }

    async fn authorize_lookup(
        &self,
        evidence: &LookupBody<'_>,
    ) -> Result<LookupResponse, GolError> {
        self.request(Rpc::CheckpointLookup, evidence).await
    }

    async fn issue_checkpoint(
        &self,
        evidence: &IssueBody<'_>,
    ) -> Result<IssueResponse, GolError> {
        self.request(Rpc::CheckpointIssue, evidence).await
    }

    async fn restore_checkpoint(
        &self,
        evidence: &RestoreBody<'_>,
    ) -> Result<ResumedAdmission, GolError> {
        self.request(Rpc::CheckpointRestore, evidence).await
    }

    async fn seal_native_recovery(
        &self,
        evidence: &NativeSealBody<'_>,
    ) -> Result<IssueResponse, GolError> {
        self.request(Rpc::CheckpointSealNative, evidence).await
    }
}

impl GatewayGolClient {
    #[tracing::instrument(name = "vision.gol.rpc", skip_all, fields(phase = ?rpc))]
    async fn request<P: Serialize + Sync, R: DeserializeOwned>(
        &self,
        rpc: Rpc,
        payload: &P,
    ) -> Result<R, GolError> {
        let payload =
            serde_json::to_vec(payload).map_err(|_| GolError::Invalid)?;
        if payload.len() > rpc.request_limit() {
            return Err(GolError::Invalid);
        }
        let attested = rpc == Rpc::BeginAttested;
        if attested && !self.ingress_handoff_issuer {
            return Err(GolError::Denied);
        }
        let worker_key_path = Arc::clone(&self.worker_key_path);
        let (mut credential, issuer) =
            tokio::task::spawn_blocking(move || {
                let credential = worker_key(&worker_key_path)?;
                let issuer = attested
                    .then(|| worker_key(Path::new(HANDOFF_ISSUER_PATH)))
                    .transpose()?;
                Ok::<_, GolError>((credential, issuer))
            })
            .await
            .map_err(|_| GolError::Unavailable)??;
        credential.set_sensitive(true);

        let mut endpoint = self.origin.clone();
        let path =
            format!("{}{}", endpoint.path().trim_end_matches('/'), rpc.path());
        endpoint.set_path(&path);

        let mut headers = HeaderMap::new();
        headers.insert(
            CONTENT_TYPE,
            HeaderValue::from_static("application/json"),
        );
        headers.insert(WORKLOAD_HEADER, credential);
        if let Some(mut issuer) = issuer {
            issuer.set_sensitive(true);
            headers.insert(HANDOFF_HEADER, issuer);
        }
        let context = tracing::Span::current().context();
        global::get_text_map_propagator(|propagator| {
            propagator
                .inject_context(&context, &mut TraceHeaders(&mut headers));
        });
        let mut response = self
            .client
            .post(endpoint)
            .headers(headers)
            .body(payload)
            .send()
            .await
            .map_err(|_| {
                tracing::warn!(
                    event.name = "pipeline.gol.rpc.failed",
                    reason = "transport"
                );
                GolError::Unavailable
            })?;
        if response.status() != StatusCode::OK {
            record_rejection(response.status(), response.headers());
            return Err(classify(response.status()));
        }

        let mut body = Vec::new();
        while let Some(chunk) =
            response.chunk().await.map_err(|_| GolError::Unavailable)?
        {
            if chunk.len() > MAX_RESPONSE_BYTES - body.len() {
                return Err(GolError::Unavailable);
            }
            body.extend_from_slice(&chunk);
        }

        serde_json::from_slice(&body).map_err(|_| GolError::Unavailable)
    }
}

struct TraceHeaders<'a>(&'a mut HeaderMap);

impl Injector for TraceHeaders<'_> {
    fn set(&mut self, key: &str, value: String) {
        let eligible = match key {
            "traceparent" => Some("traceparent"),
            "tracestate" => Some("tracestate"),
            _ => None,
        };
        if let Some(key) = eligible &&
            let Ok(value) = HeaderValue::from_str(&value)
        {
            self.0.insert(key, value);
        }
    }
}

fn record_rejection(status: StatusCode, headers: &HeaderMap) {
    if let Some((code, occurrence)) = diagnostic(headers) {
        tracing::warn!(
            event.name = "pipeline.gol.rpc.failed",
            status = status.as_u16(),
            error.code = code,
            error.occurrence_id = %occurrence,
        );
    } else {
        tracing::warn!(
            event.name = "pipeline.gol.rpc.failed",
            status = status.as_u16()
        );
    }
}

fn diagnostic(headers: &HeaderMap) -> Option<(&str, Uuid)> {
    let code = headers.get("x-galadril-error-code")?.to_str().ok()?;
    let occurrence = headers
        .get("x-galadril-error-occurrence-id")?
        .to_str()
        .ok()?;
    if code.len() > 64 ||
        !code.as_bytes().first().is_some_and(u8::is_ascii_lowercase) ||
        !code.bytes().all(|byte| {
            byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'_'
        }) ||
        occurrence.len() != 36
    {
        return None;
    }

    Some((code, Uuid::parse_str(occurrence).ok()?))
}

fn classify(status: StatusCode) -> GolError {
    if status.is_server_error() || status == StatusCode::TOO_MANY_REQUESTS {
        GolError::Unavailable
    } else {
        GolError::Denied
    }
}

fn worker_key(path: &Path) -> Result<HeaderValue, GolError> {
    let mut file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NONBLOCK)
        .open(path)
        .map_err(|_| GolError::Denied)?;
    let metadata = file.metadata().map_err(|_| GolError::Denied)?;
    if !metadata.is_file() || metadata.len() != 32 {
        return Err(GolError::Denied);
    }

    let mut key = [0; 32];
    file.read_exact(&mut key).map_err(|_| GolError::Denied)?;
    let mut overflow = [0];
    if file.read(&mut overflow).map_err(|_| GolError::Denied)? != 0 {
        return Err(GolError::Denied);
    }

    let mut encoded = [0; 64];
    hex::encode_to_slice(key, &mut encoded).map_err(|_| GolError::Denied)?;
    HeaderValue::from_bytes(&encoded).map_err(|_| GolError::Denied)
}
