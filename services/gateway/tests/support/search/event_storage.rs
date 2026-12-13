use testcontainers_modules::postgres::Postgres;
use testcontainers_modules::testcontainers::ImageExt as _;
use testcontainers_modules::testcontainers::runners::AsyncRunner;

use super::*;
use crate::domain::evidence::EvidenceFilter;

#[tokio::test]
async fn evidence_filters_use_canonical_events_and_keep_tenants_separate()
-> Result<()> {
    let container=Postgres::default().with_init_sql(b"CREATE ROLE galadril_app LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD 'galadril_app'; GRANT USAGE, CREATE ON SCHEMA public TO galadril_app; CREATE EXTENSION pg_trgm;".to_vec()).with_tag("18.6-alpine").start().await?;
    let database = Database::connect(&format!(
        "postgres://galadril_app:galadril_app@{}:{}/postgres",
        container.get_host().await?,
        container.get_host_port_ipv4(5432).await?
    ))
    .await?;
    let mut tx = database.tenant("tenant_a").await?;
    sqlx::query("CREATE TABLE eskg_events(tenant_id text,event_id text,event_type text,event_time timestamptz,properties jsonb)").execute(&mut *tx).await?;
    for (tenant, event, at) in [
        ("tenant_a", "event-1", 1000_i64),
        ("tenant_a", "event-2", 2000),
        ("tenant_b", "hidden", 1000),
    ] {
        sqlx::query("INSERT INTO eskg_events VALUES($1,$2,'mail',to_timestamp($3::double precision/1000),$4)").bind(tenant).bind(event).bind(at).bind(serde_json::json!({"record_id":"mail-1","source_metadata":{"title":"Examens","originator":"alice@example.org","participants":["Bob@Example.org"],"correlation_id":"thread"},"ontology_id":"legal","document_evidence":[{"source_id":"a".repeat(32),"checksum":"b".repeat(64)}]})).execute(&mut *tx).await?;
    }
    for unit in ["a".repeat(64), "b".repeat(64)] {
        sqlx::query("INSERT INTO pipeline_evidence(tenant_id,source_id,unit_id,event_id,event_time,checksum,text,metadata,facts,profile_id,embedding,pipeline_id,revision_id) VALUES('tenant_a','mail-1',$1,'event-1',to_timestamp(1),$2,'Examens', $3,'[]',$2,ARRAY[0.1::real],'mail',$2)").bind(unit).bind("c".repeat(64)).bind(serde_json::json!({"title":"Examens","originator":"alice@example.org","participants":["Bob@Example.org"],"correlation_id":"thread"})).execute(&mut *tx).await?;
    }
    // A reprocessed passage retains its facts but clears obsolete vectors.
    let updated = sqlx::query(
        "UPDATE pipeline_evidence SET profile_id=NULL, embedding=NULL WHERE tenant_id='tenant_a' AND unit_id=$1",
    )
    .bind("b".repeat(64))
    .execute(&mut *tx)
    .await?;
    anyhow::ensure!(updated.rows_affected() == 1);
    tx.commit().await?;
    let store = PgSearchStore::new(database.clone());

    for (event_type, text) in [
        (Some("mail"), Some("Examens")),
        (Some("mail"), None),
        (None, Some("Examens")),
    ] {
        let first =
            store.search_events("tenant_a", event_type, text, 1).await?;
        let second = store
            .search_events_page("tenant_a", event_type, text, 1, 1)
            .await?;
        assert!(matches!(first.as_slice(), [event]
            if event.event_id == "event-2" && event.event_time_ms == 2000));
        assert!(matches!(second.as_slice(), [event]
            if event.event_id == "event-1" && event.event_time_ms == 1000));
        assert!(
            store
                .search_events_page("tenant_a", event_type, text, 1, 2)
                .await?
                .is_empty()
        );
    }
    assert!(
        store
            .search_events("tenant_a", None, None, 1)
            .await
            .is_err()
    );

    let filter = EvidenceFilter {
        from_ms: 1000,
        until_ms: 2000,
        originator: Some("alice@example.org".into()),
        participant: Some("bob@example.org".into()),
        correlation_id: Some("thread".into()),
        document_id: Some("a".repeat(32)),
        ontology_id: Some("legal".into()),
    };
    let validated = filter.clone().validated()?;
    let page = store
        .evidence_page("tenant_a", &validated, None, 0, 20)
        .await?;
    anyhow::ensure!(
        page.len() == 1 &&
            page.first()
                .is_some_and(|row| row.event_id == "event-1" &&
                    row.event_time_ms == 1000)
    );
    let search = store
        .evidence_page("tenant_a", &validated, Some("Examens"), 0, 20)
        .await?;
    anyhow::ensure!(search.len() == 2);
    let mut other = filter;
    other.originator = Some("other@example.org".into());
    anyhow::ensure!(
        store
            .evidence_page("tenant_a", &other.validated()?, None, 0, 20)
            .await?
            .is_empty()
    );
    anyhow::ensure!(
        store
            .evidence_page("tenant_b", &validated, Some("Examens"), 0, 20)
            .await?
            .is_empty()
    );
    let mut tx = database.tenant("tenant_b").await?;
    let rows = sqlx::query(
        "SELECT unit_id FROM pipeline_evidence WHERE tenant_id='tenant_a'",
    )
    .fetch_all(&mut *tx)
    .await?;
    anyhow::ensure!(rows.is_empty());
    tx.commit().await?;
    Ok(())
}
