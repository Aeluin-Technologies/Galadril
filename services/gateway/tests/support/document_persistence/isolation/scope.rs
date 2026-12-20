use super::super::super::*;
use super::scenario::Scenario;

impl Scenario {
    pub(super) async fn check_graph_and_vector_scope(&self) -> Result<()> {
        let Self {
            index,
            file,
            profile,
            alternate,
            ..
        } = self;
        let mut tx = index.database.tenant("tenant_a").await?;
        for statement in [
            "CREATE TABLE eskg_events(tenant_id text,event_id text,event_time timestamptz,properties jsonb)",
            "CREATE TABLE entity_states(tenant_id text,entity_id text,event_id text,event_time timestamptz,state_type text)",
        ] {
            sqlx::query(statement).execute(&mut *tx).await?;
        }
        sqlx::query("INSERT INTO eskg_events VALUES('tenant_a','event',to_timestamp(1),jsonb_build_object('document_evidence',$1::jsonb))").bind(json!([{"source_id":file.id,"checksum":"0".repeat(64)}])).execute(&mut *tx).await?;
        sqlx::query("INSERT INTO entity_states VALUES('tenant_a','entity','event',to_timestamp(1),'legal'),('tenant_b','hidden','event',to_timestamp(1),'legal')").execute(&mut *tx).await?;
        tx.commit().await?;
        let passage_ids = ["b".repeat(64)];
        let links = index.graph_links(self.scope(), &passage_ids).await?;
        assert_eq!(links.len(), 1);
        let stale = IndexScope {
            upload_pin: "different",
            ..self.scope()
        };
        assert!(index.graph_links(stale, &passage_ids).await?.is_empty());
        assert!(
            index
                .candidates(stale, Some(&[1., 0.]), Some(profile))
                .await?
                .hits
                .is_empty()
        );
        assert!(index.candidates(stale, None, None).await?.hits.is_empty());
        assert_eq!(
            links.first().map(|link| link.entity_id.as_str()),
            Some("entity")
        );
        assert_eq!(index.graph_expand(self.scope(), &links).await?.len(), 1);
        for (tenant, owner) in [("tenant_a", "bob"), ("tenant_b", "alice")] {
            let other = IndexScope {
                tenant,
                owner,
                ..self.scope()
            };
            assert!(
                index
                    .candidates(other, Some(&[1., 0.]), Some(profile))
                    .await?
                    .dense
                    .is_empty()
            );
            assert!(
                index
                    .candidates(other, Some(&[-1., 0.]), Some(alternate))
                    .await?
                    .dense
                    .is_empty()
            );
            assert!(index.graph_links(other, &passage_ids).await?.is_empty());
            assert!(index.graph_expand(other, &links).await?.is_empty());
        }

        let unscoped_rows: i64 =
            sqlx::query_scalar("SELECT count(*) FROM retrieval_units")
                .fetch_one(index.database.system())
                .await?;
        assert_eq!(unscoped_rows, 0, "Tenant context leaked through the pool");
        let mut tx = index.database.tenant("tenant_a").await?;
        sqlx::query(
            "UPDATE eskg_events SET properties=jsonb_build_object('document_evidence',$1::jsonb)",
        )
        .bind(json!([{"source_id":file.id,"checksum":"1".repeat(64)}]))
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        assert!(
            index
                .graph_links(self.scope(), &["b".repeat(64)])
                .await?
                .is_empty()
        );
        assert_eq!(
            index
                .candidates(self.scope(), Some(&[1., 0.]), Some(profile))
                .await?
                .hits
                .len(),
            1
        );

        Ok(())
    }

    pub(super) async fn check_tied_candidates(
        &self,
        job: &IndexJob,
    ) -> Result<()> {
        let Self {
            index,
            file,
            profile,
            ..
        } = self;
        let mut tx = index.database.tenant("tenant_a").await?;
        sqlx::query(r#"
        INSERT INTO retrieval_units
            (tenant_id, source_id, source_checksum, revision, id, ordinal, text, location)
        SELECT tenant_id, source_id, source_checksum, revision, lpad(to_hex(n), 64, '0'),
               n, text, location
        FROM retrieval_units CROSS JOIN generate_series(65, 1, -1) n
        WHERE tenant_id = $1 AND source_id = $2 AND revision = $3 AND ordinal = 0
        "#).bind("tenant_a").bind(&file.id).bind(&job.revision).execute(&mut *tx).await?;
        sqlx::query(r#"
        INSERT INTO retrieval_features (tenant_id, unit_id, revision, ordinal, profile_id, embedding,index_execution_id)
        SELECT tenant_id, id, revision, -1, $4, ARRAY[1., 0.]::real[], $5
        FROM retrieval_units
        WHERE tenant_id = $1 AND source_id = $2 AND revision = $3 AND ordinal > 0
        "#).bind("tenant_a").bind(&file.id).bind(&job.revision).bind(profile.space_id()).bind(profile.index().execution_id()).execute(&mut *tx).await?;
        tx.commit().await?;
        let tied = index
            .candidates(self.scope(), Some(&[1., 0.]), Some(profile))
            .await?;
        let expected =
            (1..=64).map(|id| format!("{id:064x}")).collect::<Vec<_>>();
        assert_eq!(tied.lexical, expected);
        assert_eq!(tied.dense, expected);
        for (tenant, owner) in [("tenant_b", "alice"), ("tenant_a", "bob")] {
            let other = IndexScope {
                tenant,
                owner,
                ..self.scope()
            };
            assert!(
                index.candidates(other, None, None).await?.hits.is_empty()
            );
        }

        Ok(())
    }
}
