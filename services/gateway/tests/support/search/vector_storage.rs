use sqlx::Encode;
use testcontainers_modules::testcontainers::core::{
    IntoContainerPort, WaitFor,
};
use testcontainers_modules::testcontainers::runners::AsyncRunner;
use testcontainers_modules::testcontainers::{GenericImage, ImageExt as _};

use super::*;

#[tokio::test]
async fn nearest_embeddings_are_tenant_scoped_and_reject_invalid_ids()
-> Result<()> {
    let container = GenericImage::new(
        "ghcr.io/aeluin-technologies/galadril-database",
        "latest",
    )
    .with_exposed_port(5432.tcp())
    .with_wait_for(WaitFor::message_on_stderr(
        "database system is ready to accept connections",
    ))
    .with_wait_for(WaitFor::message_on_stderr(
        "database system is ready to accept connections",
    ))
    .with_cmd([
        "postgres",
        "-c",
        "listen_addresses=*",
        "-c",
        "shared_preload_libraries=timescaledb,age,pg_cron,pg_stat_statements,pg_wait_sampling,pg_textsearch",
    ])
    .with_env_var("POSTGRES_PASSWORD", "postgres")
    .start()
    .await?;
    let database = Database::connect(&format!(
        "postgres://galadril_app:galadril_app@{}:{}/postgres",
        container.get_host().await?,
        container.get_host_port_ipv4(5432).await?,
    ))
    .await?;

    let mut transaction = database.tenant("tenant_a").await?;
    sqlx::raw_sql(r#"
        CREATE TABLE entity_embeddings (
            tenant_id text NOT NULL, id text NOT NULL, entity_id text NOT NULL,
            modality text NOT NULL, created_at timestamptz NOT NULL,
            metadata jsonb NOT NULL, embedding vector(1024) NOT NULL,
            embedding_profile text DEFAULT repeat('a',64),
            PRIMARY KEY (tenant_id, id, created_at)
        );
        INSERT INTO entity_embeddings VALUES
            ('tenant_a','1','older','text',to_timestamp(1),'{}',array_fill(0.03125::real, ARRAY[1024])::vector,DEFAULT),
            ('tenant_a','1','near','text',to_timestamp(2),'{}',array_fill(0.03125::real, ARRAY[1024])::vector,DEFAULT),
            ('tenant_a','2','far','image',to_timestamp(2),'{}',array_fill(-0.03125::real, ARRAY[1024])::vector,DEFAULT),
            ('tenant_b','0','hidden','text',to_timestamp(1),'{}',array_fill(0.03125::real, ARRAY[1024])::vector,DEFAULT),
            ('tenant_a','0','incompatible','text',to_timestamp(3),'{}',array_fill(0.03125::real, ARRAY[1024])::vector,repeat('b',64)),
            ('tenant_a','0','unknown','text',to_timestamp(4),jsonb_build_object('profile_id',repeat('a',64)),array_fill(0.03125::real, ARRAY[1024])::vector,NULL);
        ALTER TABLE entity_embeddings ENABLE ROW LEVEL SECURITY;
        ALTER TABLE entity_embeddings FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON entity_embeddings
            USING (tenant_id = current_setting('app.tenant_id', true));
    "#).execute(&mut *transaction).await?;
    let profile = crate::domain::profiled_embedding::fixture()?;
    sqlx::query(
        "UPDATE entity_embeddings SET metadata=jsonb_build_object(
            'event_id','origin','gol_receipt','fixture',
            'gol_value', $1::jsonb || jsonb_build_object(
                'tenant_id',tenant_id,'modality',modality,
                'entity_id',entity_id,'event_id','origin')),
            embedding_profile=CASE WHEN embedding_profile=repeat('a',64) THEN $2 ELSE embedding_profile END")
        .bind(index_identity(&profile)).bind(profile.space_id()).execute(&mut *transaction).await?;
    sqlx::query("INSERT INTO entity_embeddings VALUES ('tenant_a','0','forged','text',to_timestamp(5),'{}',array_fill(0.03125::real, ARRAY[1024])::vector,$1)").bind(profile.space_id()).execute(&mut *transaction).await?;
    sqlx::query("INSERT INTO entity_embeddings SELECT tenant_id,'9','no_receipt',modality,created_at,metadata - 'gol_receipt',embedding,embedding_profile FROM entity_embeddings WHERE entity_id='near'")
        .execute(&mut *transaction).await?;
    sqlx::query("INSERT INTO entity_embeddings SELECT tenant_id,'8','unsupported','audio',created_at,metadata,embedding,embedding_profile FROM entity_embeddings WHERE entity_id='near'")
        .execute(&mut *transaction).await?;
    transaction.commit().await?;

    let store = PgSearchStore::new(database.clone());
    assert!(
        store
            .has_embeddings("tenant_a", Some("text"), &profile)
            .await?
    );
    assert!(
        !store
            .has_embeddings("tenant_b", Some("image"), &profile)
            .await?
    );
    let embedding = ProfiledEmbedding::new(profile, vec![0.03125; 1024])?;
    let same_dimension = store
        .search_embeddings_top_k("tenant_a", None, &embedding, 10)
        .await?;
    assert_eq!(same_dimension.len(), 3);
    assert!(same_dimension.iter().all(|row| matches!(
        row.entity_id.as_str(),
        "near" | "older" | "far"
    )));
    let first = store
        .search_embeddings_top_k("tenant_a", None, &embedding, 1)
        .await?;
    assert!(
        matches!(first.as_slice(), [row] if row.id.as_deref() == Some("1") && row.entity_id == "near" && row.score.abs() < f32::EPSILON)
    );
    let second = store
        .search_embeddings_page("tenant_a", None, &embedding, 1, 1)
        .await?;
    assert!(matches!(second.as_slice(), [row] if row.entity_id == "older"));
    let text_first = store
        .search_embeddings_top_k("tenant_a", Some("text"), &embedding, 1)
        .await?;
    let text_next = store
        .search_embeddings_page("tenant_a", Some("text"), &embedding, 1, 1)
        .await?;
    assert!(matches!(text_first.as_slice(), [row] if row.entity_id == "near"));
    assert!(matches!(text_next.as_slice(), [row] if row.entity_id == "older"));

    let images = store
        .search_embeddings_top_k("tenant_a", Some("image"), &embedding, 10)
        .await?;
    assert!(matches!(images.as_slice(), [row] if row.entity_id == "far"));

    let mut transaction = database.tenant("tenant_a").await?;
    sqlx::raw_sql(
        r#"
        INSERT INTO entity_embeddings
        SELECT 'tenant_a', (i + 10)::text, 'fixture', 'text', to_timestamp(i),
               '{}', array_fill((i % 128 + 1)::real, ARRAY[1024])::vector
        FROM generate_series(1, 1024) i;
        CREATE INDEX fixture_profiles ON entity_embeddings
            (tenant_id, embedding_profile, modality)
            WHERE embedding_profile IS NOT NULL;
        ANALYZE entity_embeddings;
    "#,
    )
    .execute(&mut *transaction)
    .await?;
    let explain =
        format!("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {EMBEDDING_PAGE}");
    for modality in [None, Some("text")] {
        for cosine in [true, false] {
            let plan = sqlx::query_scalar::<_, Value>(sqlx::AssertSqlSafe(
                explain.clone(),
            ))
            .bind(embedding.as_slice())
            .bind("tenant_a")
            .bind(modality)
            .bind(embedding.profile())
            .bind(index_identity(embedding.contract()))
            .bind(embedding.contract().index().modalities())
            .bind(cosine)
            .bind(10_i64)
            .bind(0_i64)
            .fetch_one(&mut *transaction)
            .await?;
            let expected = if modality.is_some() { 2.0 } else { 3.0 };
            assert_eq!(
                plan.pointer("/0/Plan/Actual Rows").and_then(Value::as_f64),
                Some(expected)
            );
        }
    }

    sqlx::query("ALTER TABLE entity_embeddings ALTER COLUMN id TYPE integer USING id::integer")
        .execute(&mut *transaction)
        .await?;
    transaction.commit().await?;
    assert!(
        store
            .search_embeddings_top_k("tenant_a", None, &embedding, 1)
            .await
            .is_err()
    );
    Ok(())
}

#[test]
fn embedding_search_binds_a_borrowed_real_array()
-> Result<(), sqlx::error::BoxDynError> {
    let embedding = [0.25_f32; 1024];

    let mut borrowed = sqlx::postgres::PgArgumentBuffer::default();
    let mut owned = sqlx::postgres::PgArgumentBuffer::default();
    assert!(matches!(
        <&[f32] as Encode<sqlx::Postgres>>::encode_by_ref(
            &embedding.as_slice(),
            &mut borrowed,
        )?,
        sqlx::encode::IsNull::No
    ));
    assert!(matches!(
        <Vec<f32> as Encode<sqlx::Postgres>>::encode_by_ref(
            &embedding.to_vec(),
            &mut owned,
        )?,
        sqlx::encode::IsNull::No
    ));

    assert_eq!(borrowed.as_slice(), owned.as_slice());
    Ok(())
}
