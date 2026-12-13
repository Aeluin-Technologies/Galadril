//! Compose real outbound adapters for ChatTools tests.

use std::sync::Arc;

use anyhow::Result;
use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ContainerAsync;

use crate::adapters::outbound::database::conversations::PgConversationStore;
use crate::application::ports::relations_store::RelationsStore;
use crate::application::test_support::{
    AuthorizationDecision, TestAuditStore, TestAuthorization, audit, identity,
};
use crate::application::usecases::causal::CausalService;
use crate::application::usecases::chat_tools::ChatTools;
use crate::application::usecases::explore::ExploreService;
use crate::application::usecases::search::SearchService;

/// Live PostgreSQL-backed components and their independently controlled
/// authorities.
pub(crate) struct ToolFixture {
    pub(crate) tools: ChatTools,
    pub(crate) authorization: Arc<TestAuthorization>,
    pub(crate) audit: Arc<TestAuditStore>,
    pub(crate) conversations: Arc<PgConversationStore>,
    _database: ContainerAsync<Postgres>,
}

/// Starts the database and composes the services used by ChatTools.
///
/// # Errors
///
/// Returns an error if PostgreSQL or a required application service cannot
/// start.
pub(crate) async fn tool_fixture(
    relations: Option<Arc<dyn RelationsStore>>,
) -> Result<ToolFixture> {
    use galadril_registry::grpc::registry_client;
    use testcontainers_modules::testcontainers::ImageExt as _;
    use testcontainers_modules::testcontainers::runners::AsyncRunner as _;

    use crate::adapters::outbound::database::causal::PgCausalStore;
    use crate::adapters::outbound::database::connection::Database;
    use crate::adapters::outbound::database::entity_states::PgEntityStateStore;
    use crate::adapters::outbound::database::iam::PgIamStore;
    use crate::adapters::outbound::database::relations_age::PgAgeRelationsStore;
    use crate::adapters::outbound::database::search::PgSearchStore;
    use crate::application::usecases::gol::GolService;

    let role = "CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app;";
    let container = Postgres::default()
        .with_init_sql(role.as_bytes().to_vec())
        .with_tag("18.6-alpine")
        .start()
        .await?;
    let database = Database::connect(&format!(
        "postgres://galadril_app:galadril_app@{}:{}/postgres",
        container.get_host().await?,
        container.get_host_port_ipv4(5432).await?,
    ))
    .await?;
    let (audit, recorded) = audit();
    let identity = identity(true);
    let authorization = TestAuthorization::new(AuthorizationDecision::Allow);
    let states = Arc::new(PgEntityStateStore::new(database.clone()));
    let gol = Arc::new(
        GolService::from_environment(
            registry_client("http://127.0.0.1:1")?,
            Arc::clone(&identity),
            Arc::new(PgIamStore::new(database.clone())),
            Arc::clone(&authorization) as _,
            None,
            "http://127.0.0.1:1",
            "unused",
        )
        .await?,
    );
    let relations = relations.unwrap_or_else(|| {
        Arc::new(PgAgeRelationsStore::new(database.clone()))
    });
    let conversations = Arc::new(PgConversationStore::new(database.clone()));
    let tools = ChatTools::new(
        identity,
        Arc::clone(&authorization) as _,
        audit,
        Arc::new(SearchService::new(
            Arc::clone(&states) as _,
            Arc::new(PgSearchStore::new(database.clone())),
            Arc::new(registry_client("http://127.0.0.1:1")?),
            Arc::clone(&authorization) as _,
        )),
        Arc::new(ExploreService::new(
            states,
            relations,
            Arc::clone(&authorization) as _,
            "graph",
        )),
        Arc::new(CausalService::new(
            Arc::new(PgCausalStore::new(database.clone())),
            Arc::clone(&authorization) as _,
            gol,
        )),
        Arc::clone(&conversations) as _,
    );
    Ok(ToolFixture {
        tools,
        authorization,
        audit: recorded,
        conversations,
        _database: container,
    })
}
