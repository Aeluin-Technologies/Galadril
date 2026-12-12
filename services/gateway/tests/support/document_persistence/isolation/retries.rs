use super::super::super::*;
use super::scenario::Scenario;
use crate::application::ports::pengolo_store::{Collection, PengoloStore};

impl Scenario {
    pub(super) async fn check_lexical_retry_and_auth_failure(
        &self,
    ) -> Result<()> {
        let Self {
            index,
            file,
            units,
            profile,
            ..
        } = self;
        index.enqueue("tenant_a", &file.id).await?;
        let retry = index
            .claim("tenant_a")
            .await?
            .context("Missing retry job")?;
        index.stage("tenant_a", &retry, units, &[], None).await?;
        index
            .publish(
                "tenant_a",
                &retry,
                None,
                &["embeddings_unavailable".into()],
            )
            .await?;
        assert!(
            !index
                .candidates(self.scope(), None, None)
                .await?
                .hits
                .is_empty()
        );
        let mut tx = index.database.tenant("tenant_a").await?;
        sqlx::query("UPDATE retrieval_jobs SET next_attempt=0 WHERE tenant_id=$1 AND source_id=$2")
            .bind("tenant_a")
        .bind(&file.id)
        .execute(&mut *tx)
        .await?;
        tx.commit().await?;
        assert!(
            index
                .candidates(self.scope(), Some(&[1., 0.]), Some(profile))
                .await?
                .dense
                .is_empty()
        );
        let blocked = index
            .claim("tenant_a")
            .await?
            .context("Missing authentication failure fixture")?;
        index
            .publish(
                "tenant_a",
                &blocked,
                None,
                &[
                    "graph_extraction_unavailable".into(),
                    "graph_extraction_unauthorized".into(),
                ],
            )
            .await?;
        let mut tx = index.database.tenant("tenant_a").await?;
        let exhausted: i32 = sqlx::query_scalar(
            "SELECT attempts FROM retrieval_jobs WHERE tenant_id=$1 AND source_id=$2",
        )
        .bind("tenant_a")
        .bind(&file.id)
        .fetch_one(&mut *tx)
        .await?;
        tx.commit().await?;
        assert_eq!(
            exhausted, 8,
            "Invalid credentials require an explicit retry"
        );
        assert!(index.claim("tenant_a").await?.is_none());
        assert!(
            !index
                .candidates(self.scope(), None, None)
                .await?
                .hits
                .is_empty()
        );
        index.enqueue("tenant_a", &file.id).await?;
        assert!(index.claim("tenant_a").await?.is_some());

        Ok(())
    }

    pub(super) async fn reject_replaced_source(
        &self,
        job: &IndexJob,
    ) -> Result<()> {
        let Self {
            index,
            files,
            file,
            profile,
            ..
        } = self;
        let mut changed = files
            .get("tenant_a", Collection::File, &file.id, false)
            .await?
            .context("Missing source")?;
        changed
            .data
            .as_object_mut()
            .context("Invalid fixture")?
            .insert("checksum".into(), json!("replacement"));
        files
            .save(
                "tenant_a",
                Collection::File,
                &changed,
                false,
                Some(changed.revision),
            )
            .await?;
        assert!(
            index
                .candidates(self.scope(), None, None)
                .await?
                .hits
                .is_empty()
        );
        assert!(
            index
                .publish("tenant_a", job, Some(profile.space_id()), &[])
                .await
                .is_err()
        );

        Ok(())
    }
}
