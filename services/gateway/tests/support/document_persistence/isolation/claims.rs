use super::super::super::*;
use super::scenario::Scenario;

impl Scenario {
    pub(super) async fn retry_exhausted_claim_after_expiry(
        &self,
    ) -> Result<()> {
        let Self { index, file, .. } = self;
        let mut exhausted = index.database.tenant("tenant_b").await?;
        sqlx::query("UPDATE retrieval_jobs SET attempts=8,next_attempt=$2,lease='active',lease_expires=$2,progress=jsonb_build_object('stage','embedding','percent',65) WHERE tenant_id=$1")
            .bind("tenant_b").bind(now()+60000).execute(&mut *exhausted).await?;
        exhausted.commit().await?;
        index.enqueue("tenant_b", &file.id).await?;
        assert!(index.claim("tenant_b").await?.is_none());
        let mut exhausted = index.database.tenant("tenant_b").await?;
        sqlx::query("UPDATE retrieval_jobs SET lease=NULL,lease_expires=0 WHERE tenant_id=$1")
            .bind("tenant_b")
        .execute(&mut *exhausted)
        .await?;
        exhausted.commit().await?;
        index.enqueue("tenant_b", &file.id).await?;
        assert!(
            index.claim("tenant_b").await?.is_some(),
            "An explicit retry must restart an exhausted indexing job"
        );

        Ok(())
    }

    pub(super) async fn claim_exclusively(
        &self,
    ) -> Result<(IndexJob, IndexJob)> {
        let Self { index, file, .. } = self;
        let (left, right) = tokio::try_join!(
            index.claim("tenant_a"),
            index.claim("tenant_a"),
        )?;
        let job = match (left, right) {
            (Some(job), None) | (None, Some(job)) => job,
            _ => anyhow::bail!("Expected exactly one lease for the document"),
        };
        index.enqueue("tenant_a", &file.id).await?;
        assert!(index.claim("tenant_a").await?.is_none());
        index.renew("tenant_a", &job).await?;
        let mut stale = job.clone();
        stale.lease = "f".repeat(32);
        assert!(index.renew("tenant_a", &stale).await.is_err());
        let mut final_attempt = index.database.tenant("tenant_a").await?;
        sqlx::query("UPDATE retrieval_jobs SET attempts=8 WHERE tenant_id=$1 AND source_id=$2")
            .bind("tenant_a").bind(&job.source_id).execute(&mut *final_attempt).await?;
        final_attempt.commit().await?;

        index.fail("tenant_a", &stale, "unavailable").await?;
        let mut current_attempt = index.database.tenant("tenant_a").await?;
        let stale_failure_published: bool = sqlx::query_scalar(
            "SELECT COALESCE(data#>>'{retrieval,status}'='failed', false)
         FROM pengolo_records WHERE tenant_id=$1 AND kind='file' AND id=$2",
        )
        .bind("tenant_a")
        .bind(&job.source_id)
        .fetch_one(&mut *current_attempt)
        .await?;
        assert!(!stale_failure_published);
        sqlx::query("UPDATE retrieval_jobs SET attempts=1 WHERE tenant_id=$1 AND source_id=$2")
            .bind("tenant_a").bind(&job.source_id).execute(&mut *current_attempt).await?;
        current_attempt.commit().await?;
        index
            .progress("tenant_a", &job, IndexStage::Parsing, 10)
            .await?;
        assert!(
            index
                .progress("tenant_a", &stale, IndexStage::Parsing, 10)
                .await
                .is_err()
        );

        Ok((job, stale))
    }

    pub(super) async fn check_progress_is_tenant_scoped(&self) -> Result<()> {
        assert_eq!(
            self.indexing_status("tenant_a").await?,
            json!({"stage":"parsing","percent":10})
        );
        assert_eq!(
            self.indexing_status("tenant_b").await?,
            json!({"stage":"queued","percent":0})
        );

        Ok(())
    }

    pub(super) async fn check_lexical_checkpoint(
        &self,
        job: &IndexJob,
        stale: &IndexJob,
    ) -> Result<()> {
        let Self {
            index,
            units,
            features,
            profile,
            ..
        } = self;
        index
            .stage("tenant_a", job, units, features, Some(profile))
            .await?;
        assert!(
            index
                .candidates(self.scope(), None, None)
                .await?
                .hits
                .is_empty()
        );
        index
            .checkpoint("tenant_a", job, &["enrichment_pending".into()])
            .await?;
        let candidates = index.candidates(self.scope(), None, None).await?;
        let [hit] = candidates.hits.as_slice() else {
            anyhow::bail!("Expected one published hit");
        };
        for field in ["key", "stagingKey", "uploadPolicy", "uploadContext"] {
            assert!(hit.file.data.get(field).is_none());
        }
        assert!(index.checkpoint("tenant_a", stale, &[]).await.is_err());
        index
            .complete("tenant_a", job, units, std::slice::from_ref(profile))
            .await?;
        index
            .progress("tenant_a", job, IndexStage::Embedding, 65)
            .await?;
        index.fail("tenant_a", job, "unavailable").await?;

        Ok(())
    }

    pub(super) async fn recover_valid_checkpoint(
        &self,
        job: &IndexJob,
    ) -> Result<IndexJob> {
        let Self {
            index,
            units,
            profile,
            ..
        } = self;
        let mut retry_tx = index.database.tenant("tenant_a").await?;
        sqlx::query(
            "UPDATE retrieval_jobs SET next_attempt=0 WHERE tenant_id=$1",
        )
        .bind("tenant_a")
        .execute(&mut *retry_tx)
        .await?;
        sqlx::query("UPDATE retrieval_units SET location=jsonb_set(location,'{start}',to_jsonb('invalid'::text)) WHERE tenant_id=$1 AND source_id=$2 AND revision=$3")
            .bind("tenant_a").bind(&job.source_id).bind(&job.revision).execute(&mut *retry_tx).await?;
        retry_tx.commit().await?;
        assert!(index.claim("tenant_a").await.is_err());
        let mut restore = index.database.tenant("tenant_a").await?;
        let remains_unclaimed: bool = sqlx::query_scalar(
            "SELECT lease IS NULL FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2",
        )
        .bind("tenant_a").bind(&job.source_id).fetch_one(&mut *restore).await?;
        assert!(
            remains_unclaimed,
            "Malformed checkpoint must roll back its claim"
        );
        sqlx::query("UPDATE retrieval_units SET location=jsonb_set(location,'{start}',to_jsonb(0::bigint)) WHERE tenant_id=$1 AND source_id=$2 AND revision=$3")
            .bind("tenant_a").bind(&job.source_id).bind(&job.revision).execute(&mut *restore).await?;
        restore.commit().await?;
        let resumed = index
            .claim("tenant_a")
            .await?
            .context("Missing resumed job")?;
        assert_ne!(resumed.lease, job.lease);
        assert_eq!(resumed.revision, job.revision);
        assert_eq!(
            resumed
                .units
                .as_ref()
                .context("Missing parsed checkpoint")?
                .len(),
            1
        );
        assert!(
            resumed
                .completed
                .contains(&units.first().context("Missing unit")?.id)
        );
        assert_eq!(resumed.profiles, [profile.space_id()]);
        assert!(
            index
                .stage("tenant_a", job, units, &[], None)
                .await
                .is_err()
        );
        index
            .progress("tenant_a", &resumed, IndexStage::Parsing, 10)
            .await?;
        let mut progress_tx = index.database.tenant("tenant_a").await?;
        let progress: Value = sqlx::query_scalar(
            "SELECT progress FROM retrieval_jobs WHERE tenant_id=$1",
        )
        .bind("tenant_a")
        .fetch_one(&mut *progress_tx)
        .await?;
        assert_eq!(progress, json!({"stage":"parsing","percent":65}));
        progress_tx.commit().await?;

        Ok(resumed)
    }
}
