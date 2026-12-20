use testcontainers_modules::testcontainers::ImageExt;
use testcontainers_modules::testcontainers::runners::AsyncRunner;

use super::super::*;
use crate::domain::document_retrieval::SearchInput;

#[tokio::test]
async fn document_candidate_plans_compare_indexed_tie_breakers() -> Result<()>
{
    use testcontainers_modules::testcontainers::GenericImage;
    use testcontainers_modules::testcontainers::core::{
        IntoContainerPort, WaitFor,
    };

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
    .with_env_var("POSTGRES_PASSWORD", "postgres")
    .start()
    .await?;
    let database = Database::connect(&format!(
        "postgres://galadril_app:galadril_app@{}:{}/postgres",
        container.get_host().await?,
        container.get_host_port_ipv4(5432).await?,
    ))
    .await?;
    let mut tx = database.tenant("tenant_a").await?;
    let extensions: i64 = sqlx::query_scalar(
        "SELECT count(*) FROM pg_extension WHERE extname IN ('pg_textsearch', 'vectorscale')",
    )
    .fetch_one(&mut *tx)
    .await?;
    assert_eq!(
        extensions, 2,
        "Both extension-backed paths must be exercised"
    );

    sqlx::raw_sql(r#"
        INSERT INTO pengolo_records
            (tenant_id, kind, id, owner_id, expires_at, revision, updated_at, data)
        VALUES ('tenant_a', 'file', repeat('a',32), 'alice', 9223372036854775807,
                1, 0, jsonb_build_object('status','ready','checksum','fixture','uploadPolicy','contract',
                    'retrieval',jsonb_build_object('revision',repeat('b',32))));
        INSERT INTO retrieval_units
            (tenant_id, source_id, source_checksum, revision, id, ordinal, text, location, facts)
        SELECT 'tenant_a', repeat('a',32), 'fixture', repeat('b',32),
               lpad(to_hex(i),64,'0'), i,
               CASE WHEN i % 4 = 0 THEN 'charte de procédure' ELSE 'contrat' END,
               '{}', '[{"subject":"charte","predicate":"décrit","object":"procédure"},{"subject":"contrat","predicate":"fixe","object":"conditions"}]'::jsonb
        FROM generate_series(1,1024) i;
        INSERT INTO retrieval_features
            (tenant_id, unit_id, revision, ordinal, profile_id, index_execution_id, embedding)
        SELECT 'tenant_a', lpad(to_hex(i),64,'0'), repeat('b',32), ordinal, repeat('c',64),repeat('d',64),
               ARRAY[(i % 16 + 1)::real] || array_fill(1::real,ARRAY[1023])
        FROM generate_series(1,1024) i
        CROSS JOIN generate_series(-1,1) ordinal;
        ANALYZE pengolo_records;
        ANALYZE retrieval_units;
        ANALYZE retrieval_features;
    "#)
    .execute(&mut *tx)
    .await?;

    let input = SearchInput::parse(json!({"query":"charte"}))?;
    let scope = || IndexScope {
        upload_pin: "contract",
        tenant: "tenant_a",
        owner: "alice",
        input: &input,
    };
    let score = "u.text <@> to_bm25query($9,'retrieval_units_bm25')";
    let distance = "f.ann_1024 <=> ($12::real[]::vector(1024))";
    let vector_scope = SCOPE.replacen(
        "FROM retrieval_units u",
        "FROM retrieval_units u JOIN retrieval_features f ON f.tenant_id=u.tenant_id AND f.unit_id=u.id AND f.revision=u.revision",
        1,
    );
    let profile = "c".repeat(64);
    let embedding = [1_f32; 1024];

    for (order, tie_breaker) in
        [("previous", ""), ("total", ", u.id, u.revision")]
    {
        let lexical = format!(
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
             SELECT jsonb_build_object({HIT},'similarity',NULL,'rankScore',({score}))
             {SCOPE} ORDER BY ({score}) ASC{tie_breaker} LIMIT 64"
        );
        let plan = scoped(&lexical, scope()).fetch_one(&mut *tx).await?;
        eprintln!("document bm25 {order} order: {plan}");

        let semantic = format!(
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
             SELECT jsonb_build_object({HIT},'similarity',1-({distance}),'rankScore',0.)
             {vector_scope} AND f.profile_id=$11 AND f.index_execution_id=$13 AND f.dimensions=cardinality($12::real[])
             AND f.dimensions=1024 AND f.ordinal=-1
             ORDER BY ({distance}) ASC{tie_breaker} LIMIT 64"
        );
        let plan = scoped(&semantic, scope())
            .bind(&profile)
            .bind(embedding.as_slice())
            .bind("d".repeat(64))
            .fetch_one(&mut *tx)
            .await?;
        eprintln!("document pgvector {order} order: {plan}");

        let fact_tie_breaker = if tie_breaker.is_empty() {
            ""
        } else {
            ", f.ordinal"
        };
        let facts = format!(
            "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)
             SELECT jsonb_build_object('passage_id',u.id,'ordinal',f.ordinal,
                 'fact',u.facts->f.ordinal,'similarity',1-({distance}))
             {vector_scope} AND f.profile_id=$11 AND f.index_execution_id=$13 AND f.dimensions=cardinality($12::real[])
             AND f.dimensions=1024 AND f.ordinal>=0
             ORDER BY ({distance}) ASC{tie_breaker}{fact_tie_breaker} LIMIT 64"
        );
        let plan = scoped(&facts, scope())
            .bind(&profile)
            .bind(embedding.as_slice())
            .bind("d".repeat(64))
            .fetch_one(&mut *tx)
            .await?;
        eprintln!("document pgvector-facts {order} order: {plan}");
    }
    tx.rollback().await?;
    Ok(())
}
