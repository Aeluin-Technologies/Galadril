use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt;
use testcontainers_modules::testcontainers::runners::AsyncRunner;

use super::super::super::*;
use crate::adapters::outbound::database::pengolo::PgPengoloStore;
use crate::application::ports::pengolo_store::{
    Collection, PengoloStore, RecordQuery,
};
use crate::application::usecases::embedding::tests::fixture_profile;
use crate::domain::document_retrieval::SearchInput;
use crate::domain::pengolo::Record;

/// The container stays alive in the test while each phase shares its live
/// records.
pub(super) struct Scenario {
    pub(super) index: PgDocumentIndex,
    pub(super) files: PgPengoloStore,
    pub(super) file: Record,
    pub(super) profile: EmbeddingProfile,
    pub(super) alternate: EmbeddingProfile,
    pub(super) units: Vec<Unit>,
    pub(super) features: Vec<Feature>,
    input: SearchInput,
}

impl Scenario {
    pub(super) fn scope(&self) -> IndexScope<'_> {
        IndexScope {
            upload_pin: "contract",
            tenant: "tenant_a",
            owner: "alice",
            input: &self.input,
        }
    }

    pub(super) async fn indexing_status(&self, tenant: &str) -> Result<Value> {
        let page = self
            .files
            .list_scoped(RecordQuery {
                tenant,
                collection: Collection::File,
                upload_pin: Some("contract"),
                project: None,
                owner: "alice",
                search: "",
                after: None,
                limit: 50,
            })
            .await?;
        page.first()
            .context("Missing library file")?
            .data
            .get("indexing")
            .cloned()
            .context("Missing indexing progress")
    }
}

#[tokio::test]
async fn document_index_is_tenant_scoped_published_and_bound_to_live_source_content()
-> Result<()> {
    let container = Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec()).with_tag("18.6-alpine").start().await?;
    let database = Database::connect(&format!(
        "postgres://galadril_app:galadril_app@{}:{}/postgres",
        container.get_host().await?,
        container.get_host_port_ipv4(5432).await?
    ))
    .await?;
    let files = PgPengoloStore::new(database.clone());
    let index = PgDocumentIndex::new(database);
    let file = Record {
        id: "a".repeat(32),
        owner_id: "alice".into(),
        project_id: None,
        expires_at: Some(now() + 60000),
        revision: 1,
        updated_at: 0,
        data: json!({"uploadPolicy":"contract","uploadContext":"private-context","name":"unknown.txt","mime":"text/plain","checksum":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=","status":"ready"}),
    };
    for tenant in ["tenant_a", "tenant_b"] {
        files
            .save(tenant, Collection::File, &file, false, None)
            .await?;
        index.enqueue(tenant, &file.id).await?;
    }
    let text = "La charte prévoit une procédure en cas d’irrégularité";
    let profile = fixture_profile(2, "r1")?;
    let units = vec![Unit {
        id: "b".repeat(64),
        ordinal: 0,
        text: text.into(),
        start: 0,
        end: i64::try_from(text.chars().count())?,
        page: Some(1),
        facts: Vec::new(),
    }];
    let features = vec![Feature {
        unit_id: "b".repeat(64),
        ordinal: -1,
        embedding: vec![1., 0.],
    }];
    let input = SearchInput::parse(json!({"query":"charte"}))?;
    let alternate = fixture_profile(2, "r2")?;

    let scenario = Scenario {
        index,
        files,
        file,
        profile,
        alternate,
        units,
        features,
        input,
    };
    scenario.retry_exhausted_claim_after_expiry().await?;
    let (job, stale) = scenario.claim_exclusively().await?;
    scenario.check_progress_is_tenant_scoped().await?;
    scenario.check_lexical_checkpoint(&job, &stale).await?;
    let resumed = scenario.recover_valid_checkpoint(&job).await?;

    scenario.invalidate_replaced_facts(&resumed).await?;
    scenario
        .exclude_unverified_history_until_reindex(&resumed)
        .await?;
    scenario.check_independent_spaces(&resumed).await?;
    scenario.publish_completed_revision(&resumed).await?;

    scenario.check_graph_and_vector_scope().await?;
    scenario.check_tied_candidates(&resumed).await?;
    scenario.check_lexical_retry_and_auth_failure().await?;
    scenario.reject_replaced_source(&resumed).await
}
