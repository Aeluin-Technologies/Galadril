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
    sqlx::query(
        "UPDATE pipeline_evidence SET metadata=metadata || $1 WHERE tenant_id='tenant_a'",
    )
    .bind(serde_json::json!({
        "gol_receipt": "custodyneedle",
        "gol_value": {"value":"custodyneedle"},
        "gol_instance_id": "private",
        "gol_provenance": {"symbol_key":"private"},
        "unknown": "custodyneedle",
        "filename": "x".repeat(1025),
        "name": {"internal":"custodyneedle"}
    }))
    .execute(&mut *tx)
    .await?;
    sqlx::query("UPDATE eskg_events SET properties=jsonb_set(properties,'{source_metadata,gol_value}',to_jsonb('custodyneedle'::text)) WHERE event_id='event-2'").execute(&mut *tx).await?;
    // Both events are readable. Only the older one contains a public match.
    sqlx::query(
        "UPDATE eskg_events SET properties=properties || $1
         WHERE tenant_id='tenant_a' AND event_id='event-2'",
    )
    .bind(serde_json::json!({
        "gol_receipt": "z9qr",
        "gol_state_receipt": "z9qr",
        "gol_instance_id": "z9qr",
        "gol_state_id": "z9qr",
        "gol_value": {"value": "z9qr"},
        "gol_state_value": {"value": "z9qr"}
    }))
    .execute(&mut *tx)
    .await?;
    sqlx::query(
        "UPDATE eskg_events SET properties=properties || $1
         WHERE tenant_id='tenant_a' AND event_id='event-1'",
    )
    .bind(serde_json::json!({"description": "z9qr"}))
    .execute(&mut *tx)
    .await?;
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

    for kind in [None, Some("mail")] {
        anyhow::ensure!(
            store
                .search_events("tenant_a", kind, Some("custodyneedle"), 1)
                .await?
                .is_empty(),
            "Private source metadata influenced event membership"
        );
        let hits = store
            .search_events("tenant_a", kind, Some("z9qr"), 1)
            .await?;
        assert!(
            matches!(hits.as_slice(), [event] if event.event_id == "event-1")
        );
        let tail = store
            .search_events_page("tenant_a", kind, Some("z9qr"), 1, 1)
            .await?;
        anyhow::ensure!(
            tail.is_empty(),
            "Private evidence changed pagination"
        );
    }

    for (event_type, text) in [
        (Some("mail"), Some("Examens")),
        (Some("mail"), None),
        (None, Some("Examens")),
    ] {
        let first =
            store.search_events("tenant_a", event_type, text, 1).await?;
        let public = first.first().context("missing public title")?;
        assert_eq!(
            public.properties.get("source_metadata"),
            Some(&serde_json::json!({
                "title": "Examens", "originator": "alice@example.org",
                "participants": ["Bob@Example.org"], "correlation_id": "thread"
            }))
        );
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
    let mut unrelated = database.tenant("tenant_a").await?;
    sqlx::query(
        "INSERT INTO eskg_events
         SELECT tenant_id,'unrelated',event_type,event_time,
                jsonb_set(properties,'{document_evidence}','false'::jsonb)
         FROM eskg_events WHERE tenant_id='tenant_a' AND event_id='event-1'",
    )
    .execute(&mut *unrelated)
    .await?;
    unrelated.commit().await?;
    let validated = filter.clone().validated()?;
    let page = store
        .evidence_page("tenant_a", &validated, None, None, 20)
        .await?;
    anyhow::ensure!(
        page.len() == 1 &&
            page.first()
                .is_some_and(|row| row.event_id == "event-1" &&
                    row.event_time_ms == 1000)
    );
    let search = store
        .evidence_page("tenant_a", &validated, Some("Examens"), None, 20)
        .await?;
    anyhow::ensure!(search.len() == 2);
    let start = crate::domain::evidence::EvidencePosition::try_from(
        search.first().context("missing evidence unit")?,
    )?;
    let tail = store
        .evidence_page(
            "tenant_a",
            &validated,
            Some("Examens"),
            Some(&start),
            20,
        )
        .await?;
    anyhow::ensure!(
        tail.len() == 1 &&
            tail.first().map(|row| &row.unit_id) ==
                search.last().map(|row| &row.unit_id)
    );
    let hidden = store
        .evidence_page("tenant_a", &validated, Some("custodyneedle"), None, 20)
        .await?;
    anyhow::ensure!(
        hidden.is_empty(),
        "Private custody metadata influenced matching"
    );
    let descriptor = store
        .evidence_page("tenant_a", &validated, Some("alice"), None, 20)
        .await?;
    anyhow::ensure!(descriptor.len() == 2);
    let mut next = filter.clone();
    next.from_ms = 2000;
    next.until_ms = 3000;
    let fallback = store
        .evidence_page("tenant_a", &next.validated()?, None, None, 20)
        .await?;
    anyhow::ensure!(matches!(fallback.as_slice(), [event]
        if event.title == "Examens" && event.metadata.get("gol_value").is_none()));
    for row in page.iter().chain(&search) {
        assert_eq!(
            row.metadata,
            serde_json::json!({
                "title": "Examens",
                "originator": "alice@example.org",
                "participants": ["Bob@Example.org"],
                "correlation_id": "thread",
                "filename": "x".repeat(1025),
            })
        );
    }
    check_partition_observations(&database, &store).await?;
    // The same event ID can occur twice inside one millisecond. Unit IDs
    // from different sources can also coincide at the original time.
    let mut tx = database.tenant("tenant_a").await?;
    sqlx::query("INSERT INTO eskg_events SELECT tenant_id,event_id,event_type,event_time+interval '1 microsecond',properties FROM eskg_events WHERE tenant_id='tenant_a' AND event_id='event-1'")
        .execute(&mut *tx).await?;
    sqlx::query("INSERT INTO pipeline_evidence(tenant_id,source_id,unit_id,event_id,event_time,checksum,text,metadata,facts,profile_id,embedding,pipeline_id,revision_id)
        SELECT tenant_id,'mail-2',unit_id,event_id,event_time,checksum,text,metadata,facts,profile_id,embedding,pipeline_id,revision_id
        FROM pipeline_evidence WHERE tenant_id='tenant_a' AND source_id='mail-1' AND unit_id=$1")
        .bind("b".repeat(64)).execute(&mut *tx).await?;
    tx.commit().await?;
    let resumed = store
        .evidence_page(
            "tenant_a",
            &validated,
            Some("Examens"),
            Some(&start),
            20,
        )
        .await?;
    assert!(
        matches!(resumed.as_slice(), [left,right] if left.source_id=="mail-1" && right.source_id=="mail-2" && left.unit_id==right.unit_id)
    );
    let rest = store
        .evidence_page("tenant_a", &validated, None, Some(&start), 20)
        .await?;
    assert!(
        matches!(rest.as_slice(), [last] if last.event_time_us==1_000_001 && last.unit_id=="event-1")
    );
    let mut rewrite = database.tenant("tenant_a").await?;
    let changed = sqlx::query(
        "UPDATE pipeline_evidence SET text='revised Examens'
         WHERE tenant_id='tenant_a' AND event_id=$1 AND unit_id=$2 AND source_id=$3"
    )
    .bind(&start.event)
    .bind(&start.unit)
    .bind(&start.source)
    .execute(&mut *rewrite)
    .await?;
    anyhow::ensure!(changed.rows_affected() == 1);
    rewrite.commit().await?;
    let progress = crate::domain::evidence::EvidencePosition::scan_past(
        search.first().context("missing private scan key")?,
    );
    anyhow::ensure!(serde_json::to_vec(&progress).is_err());
    let remaining = store
        .evidence_page(
            "tenant_a",
            &validated,
            Some("Examens"),
            Some(&progress),
            20,
        )
        .await?;
    anyhow::ensure!(
        matches!(remaining.as_slice(), [left,right] if left.source_id=="mail-1" && right.source_id=="mail-2"),
        "Rewriting a discarded row influenced the private scan"
    );
    anyhow::ensure!(
        store
            .evidence_page(
                "tenant_a",
                &validated,
                Some("Examens"),
                Some(&start),
                20
            )
            .await
            .is_err(),
        "Continuation crossed a rewritten evidence anchor"
    );
    let mut other = filter;
    other.originator = Some("other@example.org".into());
    anyhow::ensure!(
        store
            .evidence_page("tenant_a", &other.validated()?, None, None, 20)
            .await?
            .is_empty()
    );
    anyhow::ensure!(
        store
            .evidence_page("tenant_b", &validated, Some("Examens"), None, 20)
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

async fn check_partition_observations(
    database: &Database,
    store: &PgSearchStore,
) -> Result<()> {
    let events = store
        .observations(
            "tenant_a",
            ObservationKind::Events,
            &["event-2".into(), "hidden".into(), "event-1".into()],
            1000,
            2000,
        )
        .await?;
    assert!(matches!(events.as_slice(), [event]
        if event.event == "event-1" && event.entity.is_none() &&
           event.time_us == 1_000_000 &&
           event.properties.get("source_metadata").is_none()));

    let mut tx = database.tenant("tenant_a").await?;
    sqlx::query(
        "CREATE TABLE entity_states(
            tenant_id text, entity_id text, event_id text, state_type text,
            event_time timestamptz, state_value jsonb)",
    )
    .execute(&mut *tx)
    .await?;
    sqlx::query(
        "INSERT INTO entity_states
         SELECT tenant, 'shared', 'event-' || n, 'signal',
                to_timestamp(1) + n * interval '1 millisecond',
                jsonb_build_object('private', 'omit', 'gol_state_value', jsonb_build_object('x',n))
         FROM (VALUES ('tenant_a'), ('tenant_b')) AS owners(tenant),
              generate_series(0, 80) AS series(n)",
    )
    .execute(&mut *tx)
    .await?;
    tx.commit().await?;
    let states = store
        .observations(
            "tenant_a",
            ObservationKind::History,
            &["shared".into()],
            1001,
            2000,
        )
        .await?;
    // The extra row signals overflow to the application, which rejects the
    // scope.
    assert_eq!(states.len(), 65);
    for (index, row) in states.iter().enumerate() {
        assert_eq!(row.time_us, 1_001_000 + i64::try_from(index)? * 1000);
        assert_eq!(row.entity.as_deref(), Some("shared"));
        assert_eq!(row.state_type.as_deref(), Some("signal"));
        assert_eq!(
            row.properties.pointer("/gol_state_value/x"),
            Some(&serde_json::json!(index + 1))
        );
        assert!(row.properties.get("private").is_none());
    }
    Ok(())
}
