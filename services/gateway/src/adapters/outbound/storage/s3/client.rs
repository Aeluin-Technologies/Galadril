use anyhow::{Context, Result};
use aws_config::Region;
use aws_sdk_s3::Client;
use aws_sdk_s3::config::Credentials;

/// Shared internal and presigning clients bound to the configured buckets.
pub struct S3Uploader {
    pub(super) controls: Box<
        dyn crate::application::ports::upload_inspection::UploadInspection,
    >,
    pub(super) client: Client,
    pub(super) upload_client: Client,
    pub(super) staging_bucket: String,
    pub(super) destination_bucket: String,
}

impl S3Uploader {
    /// Creates a new uploader configured for S3-compatible endpoints.
    pub async fn new(
        endpoint: &str,
        public_endpoint: Option<&str>,
        staging_bucket: &str,
        destination_bucket: &str,
        region: &str,
        access_key: &str,
        secret_key: &str,
    ) -> Result<Self> {
        anyhow::ensure!(
            staging_bucket != destination_bucket,
            "Staging requires a dedicated bucket"
        );
        let config = aws_config::from_env()
            .endpoint_url(endpoint)
            .region(Region::new(region.to_owned()))
            .load()
            .await;

        let credentials =
            Credentials::new(access_key, secret_key, None, None, "static");

        let client = Client::from_conf(
            aws_sdk_s3::config::Builder::from(&config)
                .credentials_provider(credentials.clone())
                .force_path_style(true)
                .build(),
        );

        let upload_client = Client::from_conf(
            aws_sdk_s3::config::Builder::from(&config)
                .endpoint_url(public_endpoint.unwrap_or(endpoint))
                .credentials_provider(credentials)
                .force_path_style(true)
                .build(),
        );

        // Verify reachability of both critical storage buckets.
        Self::verify_bucket(&client, staging_bucket).await?;
        Self::verify_bucket(&client, destination_bucket).await?;

        Ok(Self {
            controls: Box::new(
                crate::adapters::outbound::inspection::ExecutionControls,
            ),
            client,
            upload_client,
            staging_bucket: staging_bucket.to_owned(),
            destination_bucket: destination_bucket.to_owned(),
        })
    }

    /// Fails startup when a required storage bucket is unavailable.
    async fn verify_bucket(client: &Client, bucket: &str) -> Result<()> {
        client
            .head_bucket()
            .bucket(bucket)
            .send()
            .await
            .with_context(|| format!("Bucket {bucket:?} is not reachable"))?;

        Ok(())
    }
}
