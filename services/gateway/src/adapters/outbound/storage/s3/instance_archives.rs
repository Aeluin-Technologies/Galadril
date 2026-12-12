//! Private archive storage uses the internal client and artifact bucket.
//! Never expose an upload credential, signed URL or object path here.

use anyhow::Result;
use aws_sdk_s3::Client;
use galadril_ontology::archive::instances::InstanceArchive;
use galadril_ontology::archive::remote::instances::InstanceObjects;
use tokio::sync::OnceCell;
use uuid::Uuid;

use super::S3Uploader;
use crate::application::ports::instance_archives::ArchiveObjects;

struct Objects {
    client: Client,
    bucket: String,
    verified: OnceCell<InstanceObjects>,
}

impl S3Uploader {
    /// Probe on first pending work. A transient failure leaves the outbox
    /// intact and the next lease will retry initialization.
    pub(crate) fn instance_archives(
        &self,
        bucket: String,
    ) -> Box<dyn ArchiveObjects> {
        Box::new(Objects {
            client: self.client.clone(),
            bucket,
            verified: OnceCell::new(),
        })
    }
}

impl Objects {
    async fn storage(&self) -> Result<&InstanceObjects> {
        Ok(self
            .verified
            .get_or_try_init(|| {
                InstanceObjects::connect(self.client.clone(), &self.bucket)
            })
            .await?)
    }
}

#[async_trait::async_trait]
impl ArchiveObjects for Objects {
    async fn publish(
        &self,
        object: Uuid,
        archive: &InstanceArchive,
    ) -> Result<()> {
        self.storage().await?.publish(object, archive).await?;
        Ok(())
    }

    async fn remove(&self, object: Uuid) -> Result<()> {
        self.storage().await?.remove(object).await?;
        Ok(())
    }
}
