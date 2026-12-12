use super::super::super::*;
use super::scenario::Scenario;

impl Scenario {
    pub(super) async fn invalidate_replaced_facts(
        &self,
        job: &IndexJob,
    ) -> Result<()> {
        let Self {
            index,
            units,
            features,
            profile,
            ..
        } = self;
        let mut enriched_units = units.clone();
        enriched_units
            .first_mut()
            .context("Missing enrichment fixture")?
            .facts
            .push(crate::domain::document_retrieval::Fact {
                subject: "charte".into(),
                predicate: "prévoit".into(),
                object: "procédure".into(),
            });
        let mut old_features = features.clone();
        old_features.push(Feature {
            unit_id: "b".repeat(64),
            ordinal: 0,
            embedding: vec![0., 1.],
        });
        index
            .stage(
                "tenant_a",
                job,
                &enriched_units,
                &old_features,
                Some(profile),
            )
            .await?;
        index.stage("tenant_a", job, units, &[], None).await?;
        let mut reset_tx = index.database.tenant("tenant_a").await?;
        let orphan_count: i64 = sqlx::query_scalar("SELECT count(*) FROM retrieval_features WHERE tenant_id=$1 AND revision=$2 AND ordinal>=0")
        .bind("tenant_a").bind(&job.revision).fetch_one(&mut *reset_tx).await?;
        assert_eq!(
            orphan_count, 0,
            "Replaced facts cannot retain unrelated vectors"
        );
        let enriched: bool = sqlx::query_scalar(
            "SELECT enriched FROM retrieval_units WHERE tenant_id=$1 AND revision=$2 LIMIT 1",
        )
        .bind("tenant_a")
        .bind(&job.revision)
        .fetch_one(&mut *reset_tx)
        .await?;
        assert!(!enriched, "Restaging must invalidate completion");
        reset_tx.commit().await?;

        Ok(())
    }

    pub(super) async fn exclude_unverified_history_until_reindex(
        &self,
        job: &IndexJob,
    ) -> Result<()> {
        let Self {
            index,
            units,
            features,
            profile,
            ..
        } = self;
        // A matching space label on a historical row proves no execution.
        let mut tx = index.database.tenant("tenant_a").await?;
        sqlx::query("UPDATE retrieval_features SET index_execution_id=NULL WHERE tenant_id=$1 AND revision=$2 AND profile_id=$3").bind("tenant_a").bind(&job.revision).bind(profile.space_id()).execute(&mut *tx).await?;
        tx.commit().await?;
        let historical = index
            .candidates(self.scope(), Some(&[1., 0.]), Some(profile))
            .await?;
        assert!(historical.dense.is_empty());
        assert_eq!(historical.lexical.len(), 1);
        assert!(
            index
                .complete(
                    "tenant_a",
                    job,
                    units,
                    std::slice::from_ref(profile)
                )
                .await
                .is_err()
        );
        index
            .stage("tenant_a", job, units, features, Some(profile))
            .await?;

        Ok(())
    }

    pub(super) async fn check_independent_spaces(
        &self,
        job: &IndexJob,
    ) -> Result<()> {
        let Self {
            index,
            units,
            profile,
            alternate,
            ..
        } = self;
        let opposing = [Feature {
            unit_id: "b".repeat(64),
            ordinal: -1,
            embedding: vec![-1., 0.],
        }];
        index
            .stage("tenant_a", job, units, &opposing, Some(alternate))
            .await?;
        index
            .complete(
                "tenant_a",
                job,
                units,
                &[profile.clone(), alternate.clone()],
            )
            .await?;
        assert!(
            index
                .candidates(self.scope(), Some(&[1., 0.]), Some(alternate))
                .await?
                .dense
                .is_empty()
        );
        assert_eq!(
            index
                .candidates(self.scope(), Some(&[-1., 0.]), Some(alternate))
                .await?
                .dense
                .len(),
            1
        );
        assert_eq!(
            index
                .candidates(self.scope(), Some(&[1., 0.]), Some(profile))
                .await?
                .dense
                .len(),
            1
        );
        assert!(
            index
                .candidates(self.scope(), Some(&[1., 0.]), None)
                .await
                .is_err()
        );

        Ok(())
    }

    pub(super) async fn publish_completed_revision(
        &self,
        job: &IndexJob,
    ) -> Result<()> {
        let Self { index, profile, .. } = self;
        index.renew("tenant_a", job).await?;
        index
            .publish("tenant_a", job, Some(profile.space_id()), &[])
            .await?;
        assert!(self.indexing_status("tenant_a").await?.is_null());

        Ok(())
    }
}
