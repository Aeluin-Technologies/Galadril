//! Gateway API for Galadril.

#![forbid(
    clippy::cast_possible_wrap,
    clippy::cast_sign_loss,
    clippy::indexing_slicing,
    clippy::string_slice,
    clippy::mem_forget,
    clippy::disallowed_methods,
    clippy::disallowed_types
)]
#![forbid(clippy::missing_safety_doc)]

mod acquisition;
mod adapters;
mod application;
mod authentication;
mod config;
mod domain;

#[cfg(test)]
mod chat_tools_test_fixture;

#[cfg(test)]
mod gol_native_settlement_test_fixture;

#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

use std::env::VarError;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use anyhow::{Context, Result, bail, ensure};
use axum::Router;
use galadril_registry::grpc::RegistryClientConfig;
use galadril_telemetry::{ConfigureTelemetry as _, TelemetryConfig};
use loth::engine::{EngineSettings, LothEngine};
use loth::spicedb::schema::SchemaMode;
use loth::types::{LothConfig, TextSource};
use secrecy::{ExposeSecret, SecretString};
use tokio::net::TcpListener;

use crate::adapters::inbound::graphql::server::{
    GatewayServices, create_router,
};
use crate::adapters::inbound::{lifecycle, pengolo as pengolo_http};
use crate::adapters::outbound::access::SpiceDbAccessStore;
use crate::adapters::outbound::database::audit::PgAuditStore;
use crate::adapters::outbound::database::connection::Database;
use crate::adapters::outbound::database::conversations::PgConversationStore;
use crate::adapters::outbound::database::document_index::PgDocumentIndex;
use crate::adapters::outbound::database::entity_states::PgEntityStateStore;
use crate::adapters::outbound::database::federation::PgFederationStore;
use crate::adapters::outbound::database::iam::PgIamStore;
use crate::adapters::outbound::database::instance_archives::PgArchiveQueue;
use crate::adapters::outbound::database::relations_age::PgAgeRelationsStore;
use crate::adapters::outbound::database::search::PgSearchStore;
use crate::adapters::outbound::database::sso::PgSsoStore;
use crate::adapters::outbound::database::user_directory::PgUserDirectory;
use crate::adapters::outbound::document_compiler::CompilerClient;
use crate::adapters::outbound::polis::PolisBroker;
use crate::adapters::outbound::registry::RegistryStore;
use crate::adapters::outbound::scribe::ScribeAgent;
use crate::adapters::outbound::storage::s3::S3Uploader;
use crate::application::ports::conversation_agent::ConversationAgent;
use crate::application::ports::iam_store::IamStore;
use crate::application::usecases::audit::AuditService;
use crate::application::usecases::authorization::{
    AuthService, Authorization, GaladrilAuthContext,
};
use crate::application::usecases::control_plane::ControlPlaneService;
use crate::application::usecases::conversations::ConversationService;
use crate::application::usecases::documents::DocumentRetrieval;
use crate::application::usecases::explore::ExploreService;
use crate::application::usecases::iam_admin::IamAdminService;
use crate::application::usecases::identity::IdentityService;
use crate::application::usecases::instance_archives::ArchiveWorker;
use crate::application::usecases::pengolo::PengoloService;
use crate::application::usecases::pipelines::PipelineService;
use crate::application::usecases::search::SearchService;
use crate::application::usecases::sso_admin::SsoAdminService;
use crate::application::usecases::uploads::UploadService;
use crate::config::{AppConfig, S3Config};
use crate::domain::chatgpt::CallbackConfig;

// Leave room for three five-second exporter shutdowns within the default
// Kubernetes termination grace period.
const HTTP_DRAIN_TIMEOUT: Duration = Duration::from_secs(10);

#[async_trait::async_trait]
impl crate::application::ports::upload_store::UploadAdmission
    for crate::application::usecases::gol::GolService
{
    fn validate_scenario_replay(&self, control: &str) -> Result<()> {
        crate::application::usecases::gol::validate_scenario_replay(control)
    }

    async fn authorize_dispatch(
        &self,
        session: &crate::domain::upload::Session,
        context: &crate::application::usecases::authorization::QueryContext,
    ) -> Result<bool> {
        crate::application::usecases::gol::GolService::authorize_dispatch(
            self, session, context,
        )
        .await
    }

    /// Keeps the storage coordinator on the same trusted GOL host boundary.
    async fn issue_ingress(
        &self,
        session: &crate::domain::upload::Session,
        context: &crate::application::usecases::authorization::QueryContext,
    ) -> Result<String> {
        crate::application::usecases::gol::GolService::issue_ingress(
            self, session, context,
        )
        .await
    }
}

/// Starts the authenticated, tenant-scoped GraphQL control plane.
#[tokio::main]
async fn main() -> Result<()> {
    // Refuse to load credentials if Linux cannot disable process dumps.
    #[cfg(target_os = "linux")]
    {
        nix::sys::prctl::set_dumpable(false)
            .context("Cannot disable Gateway core dumps")?;
        anyhow::ensure!(
            !nix::sys::prctl::get_dumpable()?,
            "Gateway core dumps remain enabled"
        );
    }
    let telemetry = TelemetryConfig::Binary {
        name: "galadril-gateway",
        version: env!("CARGO_PKG_VERSION"),
    }
    .configure()?;

    let result = async {
        let config = AppConfig::load().context("Failed to load AppConfig")?;
        run(config, |name| std::env::var(name)).await
    }
    .await;
    let shutdown_result = telemetry.shutdown();
    result.and(shutdown_result)
}

/// Explicit startup inputs checked before opening any remote connection.
///
/// Keeping the required sections borrowed avoids copying credentials or
/// introducing shared ownership for the process configuration.
struct StartupConfig<'config> {
    database_url: secrecy::zeroize::Zeroizing<String>,
    spicedb_endpoint: &'config str,
    spicedb_token: &'config SecretString,
    registry: &'config RegistryClientConfig,
    registry_mcp_enabled: bool,
    s3: &'config S3Config,
    chatgpt_callback: Option<CallbackConfig>,
    private_auth: Option<PrivateAuthConfig>,
    provisioning_key: Option<SecretString>,
    polis: Option<PolisConfig>,
    public_origin: Option<String>,
    local_provisioning: bool,
}

struct PrivateAuthConfig {
    database_url: secrecy::zeroize::Zeroizing<String>,
    gateway_key: SecretString,
}

struct PolisConfig {
    endpoint: String,
    api_key: SecretString,
    origin: String,
}

impl<'config> StartupConfig<'config> {
    /// Validates required sections and enabled features without starting I/O.
    ///
    /// # Errors
    /// Returns an error when a required section is missing, a callback
    /// address is invalid, or enabled integrations lack required settings.
    fn validate(
        config: &'config AppConfig,
        env: impl Fn(&str) -> std::result::Result<String, VarError>,
    ) -> Result<Self> {
        let database_url = config
            .database_url()
            .context("Failed to build database URL")?;
        let chatgpt_callback = callback_config(config.scribe.enabled, &env)?;

        let spicedb_endpoint =
            config.auth.spicedb_endpoint.as_deref().context(
                "Missing auth.spicedb_endpoint (or SPICEDB_ENDPOINT)",
            )?;
        let spicedb_token = config
            .auth
            .spicedb_token
            .as_ref()
            .context("Missing auth.spicedb_token (or SPICEDB_TOKEN)")?;
        let registry = config
            .registry
            .as_ref()
            .context("registry.endpoint is required")?;

        let polis = optional_sso_key(&env, "SSO_POLIS_API_KEY")?
            .map(|api_key| -> Result<_> {
                let endpoint =
                    env("SSO_POLIS_URL").context("Missing SSO_POLIS_URL")?;
                let origin = env("AUTH_PUBLIC_ORIGIN")
                    .context("Missing AUTH_PUBLIC_ORIGIN")?;
                Ok(PolisConfig {
                    endpoint,
                    api_key,
                    origin,
                })
            })
            .transpose()?;
        let provisioning_key = optional_sso_key(&env, "SSO_PROVISIONING_KEY")?;
        let s3 = config
            .s3
            .as_ref()
            .context("Missing connectors.s3 for uploads")?;

        let private_auth = env("AUTH_DATABASE_URL")
            .ok()
            .map(secrecy::zeroize::Zeroizing::new)
            .map(|database_url| -> Result<_> {
                let gateway_key = secret_env(&env, "AUTH_GATEWAY_KEY")?
                    .context("Missing AUTH_GATEWAY_KEY")?;
                Ok(PrivateAuthConfig {
                    database_url,
                    gateway_key,
                })
            })
            .transpose()?;

        let registry_mcp_enabled = match env("PENGOLO_REGISTRY_MCP_ENABLED")
            .as_deref()
        {
            Ok("true") => true,
            Ok("false") | Err(VarError::NotPresent) => false,
            _ => bail!("PENGOLO_REGISTRY_MCP_ENABLED requires true or false"),
        };

        Ok(Self {
            database_url,
            spicedb_endpoint,
            spicedb_token,
            registry,
            registry_mcp_enabled,
            s3,
            chatgpt_callback,
            private_auth,
            provisioning_key,
            polis,
            public_origin: env("AUTH_PUBLIC_ORIGIN").ok(),
            local_provisioning: env("AUTH_LOCAL_LOGIN_ENABLED")
                .is_ok_and(|value| value == "true"),
        })
    }
}

fn callback_config(
    scribe_enabled: bool,
    env: impl Fn(&str) -> std::result::Result<String, VarError>,
) -> Result<Option<CallbackConfig>> {
    if !env("PENGOLO_CHATGPT_ENABLED").is_ok_and(|value| value == "true") {
        return Ok(None);
    }
    ensure!(scribe_enabled, "ChatGPT plan usage requires Scribe");
    let bind = env("PENGOLO_CHATGPT_CALLBACK_BIND")
        .unwrap_or_else(|_| "127.0.0.1:1455".into());
    Ok(Some(CallbackConfig::parse(&bind)?))
}

fn optional_sso_key(
    env: impl Fn(&str) -> std::result::Result<String, VarError>,
    name: &str,
) -> Result<Option<SecretString>> {
    let key = secret_env(env, name)?;
    ensure!(
        key.as_ref()
            .is_none_or(|value| value.expose_secret().len() >= 32),
        "{name} requires at least 32 random characters"
    );
    Ok(key)
}

/// Reads a key without retaining invalid bytes in the diagnostic chain.
fn secret_env(
    env: impl Fn(&str) -> std::result::Result<String, VarError>,
    name: &str,
) -> Result<Option<SecretString>> {
    match env(name) {
        Ok(value) => Ok(Some(SecretString::from(value))),
        Err(VarError::NotPresent) => Ok(None),
        Err(VarError::NotUnicode(value)) => {
            drop(secrecy::zeroize::Zeroizing::new(value.into_encoded_bytes()));
            bail!("{name} must be valid Unicode")
        },
    }
}

/// Prepares all application resources before binding either HTTP listener.
///
/// Startup errors reach the caller before readiness can be announced.
async fn run(
    config: AppConfig,
    env: impl Fn(&str) -> std::result::Result<String, VarError>,
) -> Result<()> {
    let mut startup = StartupConfig::validate(&config, env)?;
    let database = connect_database(&config, &startup.database_url).await?;
    let private_auth = startup.private_auth.take();
    let callback_config = startup.chatgpt_callback;
    let (services, maintenance) =
        build_services(&config, startup, database).await?;

    let callback = callback_config.map(|config| {
        let router = pengolo_http::chatgpt_callback_router(Arc::clone(
            &services.pengolo,
        ));
        (config, router)
    });
    let authorization = Arc::clone(&services.authorization);
    let mut app = create_router(Arc::new(services), &config.server);
    if let Some(PrivateAuthConfig {
        database_url,
        gateway_key,
    }) = private_auth
    {
        let memberships = Arc::new(
            adapters::outbound::federation_membership::FederationMembershipWriter(
                authorization,
            ),
        );
        let auth_router = authentication::router_with_membership(
            &database_url,
            gateway_key,
            memberships,
        )
        .await?;
        app = app.merge(auth_router);
    }

    let shutdown = lifecycle::termination_signal()?;
    let bind_addr = config.server.bind_addr();
    drop(config);
    let listeners = HttpListeners::bind(bind_addr, callback).await?;
    tracing::info!(
        event.name = "http.server.listening",
        %bind_addr,
        "graphql api listening"
    );

    lifecycle::serve(
        listeners.primary,
        app,
        listeners.callback,
        maintenance.run(),
        shutdown,
        HTTP_DRAIN_TIMEOUT,
    )
    .await
}

/// Opens the application pool and verifies RLS before giving it to services.
async fn connect_database(
    config: &AppConfig,
    database_url: &str,
) -> Result<Database> {
    tracing::info!(
        event.name = "db.connection.starting",
        host = config.database.host,
        port = config.database.port,
        "connecting to database"
    );
    let database = Database::connect(database_url)
        .await
        .context("Failed to initialize database connection pool")?;
    database
        .verify_security()
        .await
        .context("Unsafe application database role or RLS state")?;
    Ok(database)
}

/// Constructs the verified Loth engine and provisions debug fixtures before
/// releasing the authorization service to independently owned consumers.
async fn connect_authorization(
    database: &Database,
    journal: Arc<dyn crate::application::ports::upload_journal::UploadJournal>,
    graph_name: &str,
    iam_store: &Arc<dyn IamStore>,
    endpoint: &str,
    token: &str,
) -> Result<Arc<dyn Authorization>> {
    let schema_path = std::env::var("SPICEDB_SCHEMA_PATH")
        .map(PathBuf::from)
        .unwrap_or_else(|_| {
            let local = PathBuf::from("schemas/spicedb/schema.zed");
            if local.exists() {
                local
            } else {
                PathBuf::from("/schemas/spicedb/schema.zed")
            }
        });
    let cfg = LothConfig::new(endpoint.to_string(), token.to_string())
        .with_zed_schema(TextSource::from_path(schema_path));

    let settings = EngineSettings {
        schema_mode: SchemaMode::VerifyOnly,
        enable_replication_fail_closed: false,
    };

    let (engine, _client) = LothEngine::from_config(cfg, settings)
        .await
        .context("Failed to initialize LothEngine")?;
    let loth = Arc::new(engine);
    let auth_service = AuthService::new(
        loth,
        GaladrilAuthContext,
        Arc::clone(iam_store),
        journal,
    );

    if cfg!(debug_assertions) {
        provision_debug(database, graph_name, &auth_service).await;
    }
    Ok(Arc::new(auth_service))
}

async fn provision_debug(
    database: &Database,
    graph_name: &str,
    auth_service: &AuthService,
) {
    use crate::adapters::outbound::database::bootstrap::{
        provision_debug_admin, provision_debug_fixtures,
    };
    match provision_debug_admin(database).await {
        Ok(Some(p)) => {
            tracing::info!(
                event.name = "debug.admin.provisioned",
                tenant_id = %p.tenant_id,
                user_id = %p.user_id,
                "debug administrator provisioned"
            );

            if let Err(e) = provision_debug_fixtures(
                database,
                auth_service,
                "debug_tenant",
                "admin",
                graph_name,
            )
            .await
            {
                tracing::warn!(
                    event.name = "debug.fixtures.failed",
                    error = %e,
                    "debug fixture provisioning failed"
                );
            }
        },
        Ok(None) => {},
        Err(e) => {
            tracing::warn!(
                event.name = "debug.admin.failed",
                error = %e,
                "debug administrator provisioning failed"
            )
        },
    }
}

/// Shares one checked database and Registry transport across the services
/// that need them while leaving background work owned by the listener host.
async fn build_services(
    config: &AppConfig,
    startup: StartupConfig<'_>,
    database: Database,
) -> Result<(GatewayServices, Maintenance)> {
    let spicedb_endpoint = startup.spicedb_endpoint;
    let spicedb_token = startup.spicedb_token.expose_secret();
    let iam_store: Arc<dyn IamStore> =
        Arc::new(PgIamStore::new(database.clone()));
    let upload_journal: Arc<
        dyn crate::application::ports::upload_journal::UploadJournal,
    > = Arc::new(
        crate::adapters::outbound::database::upload_journal::PgUploads(
            database.clone(),
        ),
    );
    let guarded =
        Arc::new(crate::application::usecases::uploads::GuardedJournal::new(
            Arc::clone(&upload_journal),
        ));
    let authorization = connect_authorization(
        &database,
        Arc::clone(&guarded) as _,
        &config.database.graph_name,
        &iam_store,
        spicedb_endpoint,
        spicedb_token,
    )
    .await?;

    let user_directory = Arc::new(PgUserDirectory::new(database.clone()));
    let identity = Arc::new(IdentityService::new(user_directory));

    let audit_store = Arc::new(PgAuditStore::new(database.clone()));
    let audit = Arc::new(AuditService::new(audit_store));

    let state_store = Arc::new(PgEntityStateStore::new(database.clone()));
    let relations_store = Arc::new(PgAgeRelationsStore::new(database.clone()));

    let explore = Arc::new(ExploreService::new(
        Arc::clone(&state_store) as _,
        relations_store,
        Arc::clone(&authorization),
        config.database.graph_name.clone(),
    ));

    let access_store = Arc::new(
        SpiceDbAccessStore::connect(spicedb_endpoint, spicedb_token).await?,
    );
    let registry_client = startup.registry.connect_lazy()?;
    let iam_admin = Arc::new(
        IamAdminService::new(
            Arc::clone(&iam_store),
            Arc::clone(&identity),
            Arc::clone(&authorization),
            Arc::clone(&audit),
        )
        .with_access_store(Arc::clone(&access_store) as _)
        .with_capability_activation(Arc::new(registry_client.clone()))
        .with_plugin_archive(Arc::new(registry_client.clone())),
    );

    let sso_admin = if let Some(PolisConfig {
        endpoint,
        api_key,
        origin,
    }) = startup.polis
    {
        let broker = PolisBroker::new(
            &endpoint,
            api_key,
            &origin,
            registry_client.clone(),
        )?;
        Some(Arc::new(
            SsoAdminService::new(
                Arc::new(PgSsoStore::new(database.clone())),
                Arc::new(broker),
                Arc::clone(&iam_admin),
                Arc::clone(&authorization),
                Arc::clone(&audit),
            )
            .with_federation_store(Arc::new(
                PgFederationStore::new(database.clone()),
            )),
        ))
    } else {
        None
    };
    let gol = Arc::new(
        crate::application::usecases::gol::GolService::from_environment(
            registry_client.clone(),
            Arc::clone(&identity),
            Arc::clone(&iam_store),
            Arc::clone(&authorization),
            Some(startup.s3),
            spicedb_endpoint,
            spicedb_token,
        )
        .await?
        .with_ingress_journal(Arc::clone(&guarded) as _)
        .with_evidence_pages(crate::adapters::outbound::evidence::configured()?)?
        .with_native_settlements(Arc::new(
            crate::adapters::outbound::database::gol_native_settlements::PgNativeSettlements::new(database.clone()),
        )),
    );
    let executable_catalog = Arc::new(registry_client.clone());
    let profiles: Arc<
        dyn crate::application::ports::embedding_profiles::EmbeddingProfiles,
    > = Arc::new(registry_client.clone());
    let mcp_authority = startup.registry_mcp_enabled.then(|| {
        Arc::new(
            crate::adapters::outbound::registry_mcp::RegistryMcpAuthority::new(
                registry_client.clone(),
            ),
        )
            as Arc<dyn crate::application::usecases::pengolo::McpAuthority>
    });
    let registry_store = Arc::new(
        RegistryStore::new(registry_client, database.clone())
            .with_model_writer(startup.registry.model_writer()?),
    );
    let control_plane_store = Arc::clone(&registry_store);
    let control_plane = ControlPlaneService::new(
        control_plane_store,
        Arc::clone(&identity),
        Arc::clone(&authorization),
        Arc::clone(&audit),
        Arc::clone(&gol) as Arc<dyn crate::application::ports::control_plane_store::GolDisclosure>,
    );

    let search_store = Arc::new(PgSearchStore::new(database.clone()));
    let search = Arc::new(SearchService::new(
        state_store,
        search_store,
        Arc::clone(&profiles),
        Arc::clone(&authorization),
    ));

    let storage = startup.s3;
    let s3 = Arc::new(
        S3Uploader::new(
            &storage.endpoint,
            storage
                .public_endpoint
                .as_deref()
                .or(startup.public_origin.as_deref()),
            &storage.staging_bucket,
            &storage.bucket,
            &storage.region,
            secrecy::ExposeSecret::expose_secret(&storage.access_key),
            secrecy::ExposeSecret::expose_secret(&storage.secret_key),
        )
        .await?,
    );
    let (source_policy, keys) = acquisition::load()?;
    let status = Arc::new(
        crate::adapters::outbound::database::source_status::PgSourceStatus(
            database.clone(),
        ),
    );
    let sources =
        Arc::new(crate::application::usecases::sources::SourceService::new(
            Arc::clone(&registry_store) as _,
            Arc::clone(&gol),
            Arc::clone(&authorization),
            Arc::clone(&identity),
            Arc::new(source_policy),
            Arc::clone(&status) as _,
            Arc::clone(&audit),
        ));
    let guard = Arc::new(crate::application::usecases::source_worker::Guard(
        Arc::downgrade(&sources),
    ));
    guarded.bind(Arc::clone(&guard) as _)?;
    let uploads = Arc::new(UploadService::new(
        Arc::clone(&s3) as _,
        Arc::clone(&identity),
        Arc::clone(&authorization),
        Arc::clone(&audit),
        Arc::clone(&gol)
            as Arc<
                dyn crate::application::ports::upload_store::UploadAdmission,
            >,
        Arc::clone(&upload_journal),
        Arc::clone(&gol) as _,
    ).with_source_guard(guard));
    let acquisition = Arc::new(
        crate::application::usecases::source_worker::Acquisition::new(
            Arc::clone(&sources),
            status,
            Arc::clone(&uploads) as _,
            keys,
        )?,
    );

    let pipeline_store = Arc::clone(&registry_store);
    let causal = Arc::new(crate::application::usecases::causal::CausalService::new(
        Arc::new(crate::adapters::outbound::database::causal::PgCausalStore::new(database.clone())),
        Arc::clone(&authorization),
        Arc::clone(&gol),
    ));
    gol.bind_analytics_causal(&causal)?;
    let pengolo_store = Arc::new(
        crate::adapters::outbound::database::pengolo::PgPengoloStore::new(
            database.clone(),
        ),
    );
    let vault = Arc::new(crate::application::usecases::vault::Vault::new(
        Box::new(crate::adapters::outbound::database::plugin_vault::PgVault(
            database.clone(),
        )),
        match std::env::var("GALADRIL_VAULT_KEYS") {
            Ok(value) if value.is_empty() => None,
            Ok(value) => Some(secrecy::zeroize::Zeroizing::new(value)),
            Err(VarError::NotPresent) => None,
            Err(VarError::NotUnicode(value)) => {
                drop(secrecy::zeroize::Zeroizing::new(
                    value.into_encoded_bytes(),
                ));
                bail!("Invalid vault key configuration")
            },
        },
    )?);
    let models = crate::adapters::outbound::models::compose(
        registry_store,
        Arc::clone(&vault),
        Box::new(crate::adapters::outbound::database::model_executions::PgModelExecutions(database.clone())),
    )?;
    let control_plane = control_plane.with_models(models);
    let archives = gol.artifact_bucket().map(|bucket| {
        ArchiveWorker::new(
            Box::new(PgArchiveQueue(database.clone())),
            s3.instance_archives(bucket.to_owned()),
        )
    });
    let document_index = Box::new(PgDocumentIndex::new(database.clone()));
    let instance_store = Arc::new(
        crate::adapters::outbound::database::gol_instances::PgInstanceStore::new(database.clone()),
    );
    let conversation_store = Arc::new(PgConversationStore::new(database));
    let chat_tools =
        Arc::new(crate::application::usecases::chat_tools::ChatTools::new(
            Arc::clone(&identity),
            Arc::clone(&authorization),
            Arc::clone(&audit),
            Arc::clone(&search),
            Arc::clone(&explore),
            Arc::clone(&causal),
            Arc::clone(&conversation_store) as _,
        ));
    let extension = Arc::new(
        crate::adapters::outbound::extension::ExtensionClient::from_environment()?,
    );
    let scribe_runtime =
        ScribeAgent::new(&config.scribe, Arc::clone(&chat_tools.capabilities))
            .context("Failed to initialize pipeline capability runtime")?;
    let control_plane = Arc::new(
        control_plane.with_plugin_catalog(Arc::clone(&scribe_runtime) as _),
    );
    let pipeline_runtime: Arc<dyn ConversationAgent> = scribe_runtime;
    let scribe = crate::adapters::outbound::scribe::chat_agent(
        config.scribe.enabled,
        Arc::clone(&pipeline_runtime),
    );
    search.set_evidence_runtime(Arc::downgrade(&scribe))?;
    let pipelines = Arc::new(
        PipelineService::new(
            pipeline_store,
            Arc::clone(&identity),
            Arc::clone(&authorization),
            Arc::clone(&audit),
        )
        .with_runtime_catalog(pipeline_runtime)
        .with_executable_catalog(executable_catalog),
    );
    let documents = Arc::new(
        crate::application::usecases::documents::DocumentRetrieval::new(
            document_index,
            Arc::clone(&scribe),
            Arc::clone(&s3) as _,
            Arc::clone(&authorization),
            Arc::clone(&profiles),
            Arc::clone(&gol) as _,
        )
        .with_projects(Arc::clone(&pengolo_store) as _, Arc::clone(&iam_store))
        .with_lexical_only(config.scribe.lexical_only),
    );
    let indexing = config.scribe.enabled.then(|| Arc::clone(&documents));
    let pengolo = crate::application::usecases::pengolo::PengoloService::new(
        pengolo_store,
        Arc::clone(&scribe),
        Arc::clone(&s3) as _,
        Arc::clone(&identity),
        Arc::clone(&authorization),
        Arc::clone(&iam_store),
        access_store,
    )
    .with_uploads(Arc::clone(&gol) as _, Arc::clone(&audit))
    .with_documents(documents)
    .with_chatgpt(
        startup
            .chatgpt_callback
            .as_ref()
            .map(|callback| callback.redirect_url()),
    )
    .with_causal_evidence(Arc::clone(&causal));
    let pengolo = Arc::new(match mcp_authority {
        Some(authority) => pengolo.with_mcp_authority(authority),
        None => pengolo,
    });
    let instances = Arc::new(
        crate::application::usecases::instances::InstanceService::new(
            instance_store,
            Arc::clone(&gol),
            Arc::clone(&pipelines),
            Arc::clone(&pengolo),
        )
        .with_embeddings(profiles, Arc::downgrade(&scribe)),
    );
    gol.install_partition_readers(&search, &instances)?;
    pengolo.set_plugin_context(Arc::downgrade(&instances))?;
    chat_tools.set_pengolo(Arc::downgrade(&pengolo))?;
    if let Some(compiler) = CompilerClient::from_environment()? {
        chat_tools.set_document_compiler(Arc::new(compiler))?;
    }
    let maintenance = Maintenance {
        uploads: Arc::clone(&uploads),
        quarantine: Arc::clone(&s3),
        archives,
        vault: Arc::clone(&vault),
        indexing,
        pengolo: Arc::clone(&pengolo),
    };
    let conversations = Arc::new(
        ConversationService::new(
            conversation_store,
            scribe,
            Arc::new(s3.admitted_attachments(guarded)),
            Arc::clone(&identity),
            Arc::clone(&authorization),
            Arc::clone(&audit),
        )
        .with_causal_evidence(causal),
    );

    let services = GatewayServices {
        acquisition,
        sources,
        ingestion_key: crate::adapters::inbound::graphql::permit::key()?,
        vault,
        gol: Arc::clone(&gol),
        authorization,
        extension,
        local_provisioning: startup.local_provisioning,
        sso_admin,
        provisioning_key: startup.provisioning_key,
        chat_tools,
        identity,
        iam_admin,
        explore,
        search,
        control_plane,
        conversations,
        pengolo,
        instances,
        pipelines,
        uploads,
    };
    Ok((services, maintenance))
}

struct HttpListeners {
    primary: TcpListener,
    callback: Option<(TcpListener, Router)>,
}

impl HttpListeners {
    /// Binds every configured HTTP listener before the host announces
    /// readiness.
    ///
    /// # Errors
    /// If either bind fails, returns the bind error and releases any socket
    /// acquired by this attempt.
    async fn bind(
        primary_addr: SocketAddr,
        callback: Option<(CallbackConfig, Router)>,
    ) -> Result<Self> {
        let primary = TcpListener::bind(primary_addr)
            .await
            .context("Failed to bind TCP listener")?;
        let callback = if let Some((config, router)) = callback {
            let listener = TcpListener::bind(config.bind_address())
                .await
                .context("Failed to bind the personal ChatGPT callback")?;
            Some((listener, router))
        } else {
            None
        };
        Ok(Self { primary, callback })
    }
}

struct Maintenance {
    uploads: Arc<UploadService>,
    quarantine: Arc<S3Uploader>,
    archives: Option<ArchiveWorker>,
    vault: Arc<crate::application::usecases::vault::Vault>,
    indexing: Option<Arc<DocumentRetrieval>>,
    pengolo: Arc<PengoloService>,
}

impl Maintenance {
    /// Runs the schedulers in the host task so shutdown drops all
    /// futures before draining active HTTP requests.
    async fn run(self) {
        let Self {
            uploads,
            quarantine,
            archives,
            indexing,
            pengolo,
            vault,
        } = self;
        let archives = async {
            if let Some(worker) = archives {
                worker.run().await;
            }
        };
        let indexing = async {
            if let Some(indexing) = indexing {
                loop {
                    match indexing.tick().await {
                        Ok(true) => {
                            tokio::task::yield_now().await;
                            continue;
                        },
                        Ok(false) => {},
                        Err(_) => tracing::warn!(
                            event.name = "document.index.worker_deferred"
                        ),
                    }
                    tokio::time::sleep(Duration::from_secs(5)).await;
                }
            }
        };
        let cleanup = async {
            let mut interval = tokio::time::interval(Duration::from_secs(60));
            loop {
                interval.tick().await;
                if vault.cleanup().await.is_err() {
                    tracing::warn!(
                        event.name = "plugin_vault.cleanup.deferred"
                    );
                }
                if pengolo.cleanup().await.is_err() {
                    tracing::warn!(event.name = "pengolo.cleanup.deferred");
                }
            }
        };

        let staging = async {
            let mut cursor = Default::default();
            loop {
                let sweep = quarantine.sweep_staging(
                    &mut cursor,
                    chrono::Utc::now().timestamp(),
                );
                if !matches!(
                    tokio::time::timeout(Duration::from_secs(30), sweep).await,
                    Ok(Ok(()))
                ) {
                    tracing::warn!(
                        event.name = "upload.staging.cleanup_deferred"
                    );
                }
                tokio::time::sleep(Duration::from_secs(15)).await;
            }
        };
        let reconcile = async {
            loop {
                for _ in 0..16 {
                    match tokio::time::timeout(
                        Duration::from_secs(30),
                        uploads.reconcile_one(),
                    )
                    .await
                    {
                        Ok(Ok(false)) => break,
                        Ok(Ok(true)) => tracing::info!(
                            event.name = "upload.promotion.reclaimed"
                        ),
                        _ => tracing::warn!(
                            event.name = "upload.promotion.cleanup_deferred"
                        ),
                    }
                }
                tokio::time::sleep(Duration::from_secs(15)).await;
            }
        };
        tokio::join!(indexing, cleanup, archives, staging, reconcile);
    }
}

#[cfg(test)]
mod startup_tests {
    use super::*;
    use crate::config::{
        AuthConfig, DatabaseConfig, ScribeRuntimeConfig, ServerConfig,
    };

    fn test_config() -> AppConfig {
        AppConfig {
            registry: None,
            server: ServerConfig {
                host: std::net::Ipv4Addr::LOCALHOST.into(),
                port: 0,
                max_body_bytes: 4096,
                max_graphql_depth: 8,
            },
            database: DatabaseConfig {
                host: "localhost".into(),
                port: 5432,
                name: "test".into(),
                username: "test".into(),
                password: None,
                url: Some("postgres://[".into()),
                graph_name: "test".into(),
            },
            auth: AuthConfig {
                spicedb_endpoint: None,
                spicedb_token: None,
                cedar_policy_dsl: String::new(),
            },
            s3: None,
            scribe: ScribeRuntimeConfig {
                lexical_only: false,
                enabled: false,
                endpoint: String::new(),
            },
        }
    }

    #[tokio::test]
    async fn rejects_missing_spicedb_before_opening_postgres() -> Result<()> {
        let error = run(test_config(), |_| Err(VarError::NotPresent))
            .await
            .err()
            .context("expected startup to fail")?;
        assert_eq!(
            error.to_string(),
            "Missing auth.spicedb_endpoint (or SPICEDB_ENDPOINT)"
        );
        Ok(())
    }

    #[tokio::test]
    async fn reports_database_error_after_validating_configuration()
    -> Result<()> {
        let error = run(ready_config(), |_| Err(VarError::NotPresent))
            .await
            .err()
            .context("expected startup to fail")?;
        assert_eq!(
            error.to_string(),
            "Failed to initialize database connection pool"
        );
        assert!(
            error
                .chain()
                .any(|cause| cause.to_string() ==
                    "Failed to parse database URL")
        );
        Ok(())
    }

    fn ready_config() -> AppConfig {
        let mut config = test_config();
        config.auth.spicedb_endpoint = Some("http://127.0.0.1:50051".into());
        config.auth.spicedb_token = Some(SecretString::from("spicedb-test"));
        config.registry = Some(RegistryClientConfig {
            endpoint: "http://127.0.0.1:50052".into(),
            gateway_key_file: None,
        });
        config.s3 = Some(S3Config {
            endpoint: "http://127.0.0.1:9000".into(),
            public_endpoint: None,
            region: "test".into(),
            bucket: "uploads".into(),
            bucket_notifications: "notifications".into(),
            staging_bucket: "staging".into(),
            access_key: "test".into(),
            secret_key: "test".into(),
        });
        config
    }

    fn assert_validation_error(
        config: &AppConfig,
        settings: &[(&str, &str)],
        expected: &str,
    ) -> Result<()> {
        let error = StartupConfig::validate(config, |name| {
            settings
                .iter()
                .find(|(key, _)| *key == name)
                .map(|(_, value)| (*value).to_owned())
                .ok_or(VarError::NotPresent)
        })
        .err()
        .context("expected configuration to fail")?;
        assert_eq!(error.to_string(), expected);
        Ok(())
    }

    #[test]
    fn rejects_incomplete_enabled_integrations() -> Result<()> {
        let config = ready_config();
        assert_validation_error(
            &config,
            &[("PENGOLO_CHATGPT_ENABLED", "true")],
            "ChatGPT plan usage requires Scribe",
        )?;
        assert_validation_error(
            &config,
            &[("SSO_POLIS_API_KEY", "short")],
            "SSO_POLIS_API_KEY requires at least 32 random characters",
        )?;
        assert_validation_error(
            &config,
            &[("SSO_POLIS_API_KEY", "v".repeat(32).as_str())],
            "Missing SSO_POLIS_URL",
        )?;
        assert_validation_error(
            &config,
            &[("SSO_PROVISIONING_KEY", "short")],
            "SSO_PROVISIONING_KEY requires at least 32 random characters",
        )?;
        assert_validation_error(
            &config,
            &[("AUTH_DATABASE_URL", "postgres://localhost/gateway")],
            "Missing AUTH_GATEWAY_KEY",
        )?;

        let mut config = config;
        let token = config.auth.spicedb_token.take();
        assert_validation_error(
            &config,
            &[],
            "Missing auth.spicedb_token (or SPICEDB_TOKEN)",
        )?;
        config.auth.spicedb_token = token;
        let registry = config.registry.take();
        assert_validation_error(
            &config,
            &[],
            "registry.endpoint is required",
        )?;
        config.registry = registry;
        config.s3 = None;
        assert_validation_error(
            &config,
            &[],
            "Missing connectors.s3 for uploads",
        )
    }

    #[cfg(unix)]
    #[test]
    fn invalid_key_encoding_reports_only_the_setting_name() -> Result<()> {
        use std::ffi::OsString;
        use std::os::unix::ffi::OsStringExt as _;

        let config = ready_config();
        for key in [
            "SSO_POLIS_API_KEY",
            "SSO_PROVISIONING_KEY",
            "AUTH_GATEWAY_KEY",
        ] {
            let error = StartupConfig::validate(&config, |name| match name {
                name if name == key => {
                    Err(VarError::NotUnicode(OsString::from_vec(vec![
                        b'f', b'i', b'x', 0xff,
                    ])))
                },
                "AUTH_DATABASE_URL" if key == "AUTH_GATEWAY_KEY" => {
                    Ok("postgres://localhost/gateway".into())
                },
                _ => Err(VarError::NotPresent),
            })
            .err()
            .context("expected configuration to reject a non-Unicode key")?;
            assert_eq!(
                format!("{error:#}"),
                format!("{key} must be valid Unicode")
            );
        }
        Ok(())
    }

    #[test]
    fn optional_integrations_stay_disabled_when_unconfigured() -> Result<()> {
        let config = ready_config();
        let startup =
            StartupConfig::validate(&config, |_| Err(VarError::NotPresent))?;
        assert!(startup.chatgpt_callback.is_none());
        assert!(startup.polis.is_none());
        assert!(startup.provisioning_key.is_none());
        assert!(startup.private_auth.is_none());
        assert!(!startup.local_provisioning);
        Ok(())
    }

    #[test]
    fn enabled_integrations_keep_the_configured_inputs() -> Result<()> {
        let config = ready_config();
        let startup = StartupConfig::validate(&config, |name| match name {
            "SSO_POLIS_API_KEY" | "SSO_PROVISIONING_KEY" => Ok("v".repeat(32)),
            "SSO_POLIS_URL" => Ok("https://polis.invalid".into()),
            "AUTH_PUBLIC_ORIGIN" => Ok("https://gateway.invalid".into()),
            "AUTH_DATABASE_URL" => Ok("postgres://localhost/gateway".into()),
            "AUTH_GATEWAY_KEY" => Ok("gateway-test".into()),
            "AUTH_LOCAL_LOGIN_ENABLED" => Ok("true".into()),
            _ => Err(VarError::NotPresent),
        })?;
        let polis = startup.polis.context("Polis was not configured")?;
        assert_eq!(polis.endpoint, "https://polis.invalid");
        assert_eq!(polis.origin, "https://gateway.invalid");
        assert!(startup.provisioning_key.is_some());
        assert_eq!(
            startup.public_origin.as_deref(),
            Some("https://gateway.invalid")
        );
        let private_auth = startup
            .private_auth
            .context("private auth was not configured")?;
        assert!(
            private_auth.database_url.as_str() ==
                "postgres://localhost/gateway"
        );
        assert!(startup.local_provisioning);
        Ok(())
    }

    #[test]
    fn enabled_callback_defaults_to_loopback() -> Result<()> {
        let mut config = ready_config();
        config.scribe.enabled = true;
        let startup = StartupConfig::validate(&config, |name| match name {
            "PENGOLO_CHATGPT_ENABLED" => Ok("true".into()),
            _ => Err(VarError::NotPresent),
        })?;
        let callback = startup
            .chatgpt_callback
            .context("callback was not configured")?;
        assert_eq!(callback.bind_address(), "127.0.0.1:1455".parse()?);
        Ok(())
    }

    #[tokio::test]
    async fn binds_primary_without_optional_callback() -> Result<()> {
        let listeners =
            HttpListeners::bind("127.0.0.1:0".parse()?, None).await?;
        let primary_addr = listeners.primary.local_addr()?;
        assert_ne!(primary_addr.port(), 0);
        assert!(listeners.callback.is_none());

        let error = HttpListeners::bind(primary_addr, None)
            .await
            .err()
            .context("expected duplicate primary bind to fail")?;
        assert_eq!(error.to_string(), "Failed to bind TCP listener");
        Ok(())
    }

    #[tokio::test]
    async fn returns_error_when_callback_cannot_be_bound() -> Result<()> {
        let occupied = TcpListener::bind("127.0.0.1:0").await?;
        let config =
            CallbackConfig::parse(&occupied.local_addr()?.to_string())?;
        let error = HttpListeners::bind(
            "127.0.0.1:0".parse()?,
            Some((config, Router::new())),
        )
        .await
        .err()
        .context("expected callback bind to fail")?;
        assert_eq!(
            error.to_string(),
            "Failed to bind the personal ChatGPT callback"
        );
        Ok(())
    }
}
