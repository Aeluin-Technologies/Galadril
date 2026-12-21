//! Reads raw objects and Gateway-owned admission metadata from S3.

use std::collections::HashMap;
use std::time::Duration;

use anyhow::{Context, Result, anyhow, bail};
use async_trait::async_trait;
use aws_config::Region;
use aws_config::timeout::TimeoutConfig;
use aws_sdk_s3::Client;
use aws_sdk_s3::config::Credentials;
use aws_sdk_s3::operation::head_object::HeadObjectError;
use bytes::Bytes;
use secrecy::{ExposeSecret as _, SecretString};

use crate::domain::object_key::validate_component;
use crate::domain::ports::{
    AuthzHints, BlobStorage, ObjectMetadata, RetiredObject,
};

const META_TENANT: &str = "tenant";
const META_VIEWER: &str = "viewer";
const META_OWNER: &str = "owner";
const META_AUTHZ_ORIGIN: &str = "authz-origin";
const META_AUTHZ_PERMISSION: &str = "authz-permission";
const META_AUTHZ_RESOURCE: &str = "authz-resource";
const META_AUTHZ_ISSUER: &str = "authz-issuer";
const META_AUTHZ_DELEGATION_ID: &str = "authz-delegation-id";
const META_GOL_ADMISSION: &str = "authz-gol-admission";
const MAX_ALLOWED_DOWNLOAD_SIZE: i64 = 32 * 1024 * 1024;

/// Reads the configured raw bucket via a shared connection pool.
pub struct S3Adapter {
    client: Client,
    bucket: String,
}

impl S3Adapter {
    /// Requires bucket access before accepting notifications.
    /// Consumes the bootstrap secrets and clears them after handing them to
    /// the SDK.
    ///
    /// # Errors
    ///
    /// Returns an error if the bucket listing fails or exceeds the startup
    /// deadline.
    pub async fn new(
        endpoint: &str,
        bucket: &str,
        region: &str,
        access_key: SecretString,
        secret_key: SecretString,
    ) -> Result<Self> {
        let timeout_config = TimeoutConfig::builder()
            .connect_timeout(Duration::from_secs(5))
            .operation_timeout(Duration::from_secs(30))
            .operation_attempt_timeout(Duration::from_secs(10))
            .build();

        let config = aws_config::from_env()
            .endpoint_url(endpoint)
            .region(Region::new(region.to_string()))
            .timeout_config(timeout_config)
            .load()
            .await;

        let credentials = Credentials::new(
            access_key.expose_secret(),
            secret_key.expose_secret(),
            None,
            None,
            "static",
        );
        drop((access_key, secret_key));
        let s3_config = aws_sdk_s3::config::Builder::from(&config)
            .credentials_provider(credentials)
            .force_path_style(true)
            .build();

        let client = Client::from_conf(s3_config);

        tokio::time::timeout(
            Duration::from_secs(5),
            client.list_objects_v2().bucket(bucket).max_keys(1).send(),
        )
        .await
        .map_err(|_| anyhow!("Timeout reached while connecting to S3 bucket"))?
        .map_err(|_| anyhow!("S3 bucket not reachable"))?;

        Ok(Self {
            client,
            bucket: bucket.to_string(),
        })
    }

    /// HEAD alone can return 404 for a missing bucket or proxy route.
    /// Require a strongly consistent listing for the immutable key.
    async fn confirm_absence(&self, key: &str) -> Result<()> {
        let page = self
            .client
            .list_objects_v2()
            .bucket(&self.bucket)
            .prefix(key)
            .max_keys(1)
            .send()
            .await
            .context("Object absence verification failed")?;
        anyhow::ensure!(
            page.name() == Some(self.bucket.as_str()) &&
                page.prefix() == Some(key) &&
                page.is_truncated() == Some(false) &&
                page.key_count() == Some(0) &&
                page.contents().is_empty(),
            "Object absence not confirmed"
        );
        Ok(())
    }

    fn normalize_kv(map: &HashMap<String, String>) -> HashMap<String, String> {
        map.iter()
            .map(|(k, v)| (k.trim().to_lowercase(), v.trim().to_string()))
            .collect()
    }

    fn sanitize_key(key: &str) -> Result<()> {
        let key = key.trim().trim_start_matches('/');
        if key.is_empty() {
            bail!("S3 key is empty");
        }

        if key.contains("../") || key.contains("..\\") || key.contains('\0') {
            bail!("Malicious path segments or null bytes detected in S3 key");
        }

        let mut segments = key.split('/');
        let tenant = segments
            .next()
            .context("S3 key has no valid structural segments")?;
        validate_component(tenant, 64, true)?;

        for segment in segments {
            if segment.is_empty() {
                continue;
            }
            validate_component(segment, 256, false)?;
        }

        Ok(())
    }
}

#[async_trait]
impl BlobStorage for S3Adapter {
    async fn download_file(&self, key: &str, e_tag: &str) -> Result<Bytes> {
        Self::sanitize_key(key)?;

        let response = self
            .client
            .get_object()
            .bucket(&self.bucket)
            .key(key)
            .if_match(e_tag)
            .send()
            .await?;

        let length = response
            .content_length()
            .context("S3 omitted the object length")?;
        anyhow::ensure!(
            (0..=MAX_ALLOWED_DOWNLOAD_SIZE).contains(&length),
            "S3 object length is outside the permitted download range"
        );

        let expected = usize::try_from(length)?;
        let mut body = response.body;
        let mut bytes = Vec::with_capacity(expected);
        while let Some(chunk) = body.next().await {
            let chunk = chunk?;
            anyhow::ensure!(
                bytes.len() + chunk.len() <= expected,
                "S3 length mismatch"
            );
            bytes.extend_from_slice(&chunk);
        }
        anyhow::ensure!(bytes.len() == expected, "Incomplete S3 object");
        Ok(bytes.into())
    }

    async fn object_metadata(
        &self,
        bucket: &str,
        key: &str,
    ) -> Result<ObjectMetadata> {
        if bucket != self.bucket {
            bail!("Access denied: bucket execution context mismatch");
        }
        Self::sanitize_key(key)?;

        let head = match self
            .client
            .head_object()
            .bucket(&self.bucket)
            .key(key)
            .send()
            .await
        {
            Ok(head) => head,
            Err(error)
                if error
                    .as_service_error()
                    .is_some_and(HeadObjectError::is_not_found) =>
            {
                self.confirm_absence(key).await?;
                return Err(RetiredObject.into());
            },
            Err(error) => return Err(error).context("head_object failed"),
        };

        let empty_map = HashMap::new();
        let meta_raw = head.metadata().unwrap_or(&empty_map);
        let meta = Self::normalize_kv(meta_raw);

        let viewers_from_meta = meta
            .get(META_VIEWER)
            .map(|s| {
                s.split(',')
                    .map(str::trim)
                    .filter(|x| !x.is_empty())
                    .map(String::from)
                    .collect::<Vec<_>>()
            })
            .unwrap_or_default();

        // Security context is accepted only from Gateway-replaced metadata.
        // Object tags can be user-controlled on some S3-compatible stores.
        let tenant = meta.get(META_TENANT).cloned();
        let owner = meta.get(META_OWNER).cloned();

        let authorization = AuthzHints {
            tenant,
            viewers: viewers_from_meta,
            owner,
            source_principal: meta
                .get(META_AUTHZ_ORIGIN)
                .map(|origin| format!("service:{origin}")),
            permission: meta.get(META_AUTHZ_PERMISSION).cloned(),
            resource: meta.get(META_AUTHZ_RESOURCE).cloned(),
            authentication_provenance: meta.get(META_AUTHZ_ISSUER).cloned(),
            delegation_id: meta.get(META_AUTHZ_DELEGATION_ID).cloned(),
            gol_admission: meta.get(META_GOL_ADMISSION).cloned(),
        };
        Ok(ObjectMetadata {
            sha256: meta
                .get("ingestion-sha256")
                .context("Missing ingestion digest")?
                .clone(),
            size: head.content_length().context("Missing object size")?,
            authorization,
            e_tag: head
                .e_tag()
                .context("S3 omitted the object ETag")?
                .to_owned(),
            content_type: head.content_type().map(str::to_owned),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    async fn respond_once(
        response: &'static [u8],
        expected_if_match: Option<&'static str>,
    ) -> Result<(S3Adapter, tokio::task::JoinHandle<Result<()>>)> {
        respond_with(vec![response.to_vec()], expected_if_match).await
    }

    async fn respond_with(
        responses: Vec<Vec<u8>>,
        expected_if_match: Option<&'static str>,
    ) -> Result<(S3Adapter, tokio::task::JoinHandle<Result<()>>)> {
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        use tokio::net::TcpListener;

        let listener = TcpListener::bind("127.0.0.1:0").await?;
        let endpoint = format!("http://{}", listener.local_addr()?);
        let config = aws_sdk_s3::config::Builder::new()
            .behavior_version_latest()
            .retry_config(
                aws_config::retry::RetryConfig::standard()
                    .with_max_attempts(1),
            )
            .endpoint_url(endpoint)
            .region(Region::new("us-east-1"))
            .credentials_provider(Credentials::new(
                "test", "test", None, None, "test",
            ))
            .force_path_style(true)
            .build();
        let adapter = S3Adapter {
            client: Client::from_conf(config),
            bucket: "raw-test".to_owned(),
        };
        let server = tokio::spawn(async move {
            for response in responses {
                let (mut client, _) = listener.accept().await?;
                let mut request = Vec::new();
                let mut buffer = [0; 1024];
                while !request.ends_with(b"\r\n\r\n") {
                    let count = client.read(&mut buffer).await?;
                    anyhow::ensure!(
                        count > 0,
                        "S3 test client closed before sending headers"
                    );
                    request.extend_from_slice(
                        buffer.get(..count).context("invalid read size")?,
                    );
                }
                if let Some(expected) = expected_if_match {
                    anyhow::ensure!(
                        std::str::from_utf8(&request)?.lines().any(|line| {
                            line.split_once(':').is_some_and(
                                |(header, value)| {
                                    header.eq_ignore_ascii_case("if-match") &&
                                        value.trim() == expected
                                },
                            )
                        }),
                        "S3 download did not use the inspected object ETag"
                    );
                }
                client.write_all(&response).await?;
                client.shutdown().await?;
            }
            Ok(())
        });
        Ok((adapter, server))
    }

    #[tokio::test]
    async fn missing_object_requires_positive_bucket_evidence() -> Result<()> {
        const KEY: &str = "tenant/raw/document.txt";
        let missing=b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
        let denied=b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
        let unavailable=b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
        let list = |count: u8| {
            let body = format!(
                "<ListBucketResult><Name>raw-test</Name><Prefix>{KEY}</Prefix><KeyCount>{count}</KeyCount><IsTruncated>false</IsTruncated></ListBucketResult>"
            );
            format!("HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",body.len()).into_bytes()
        };
        for (responses, retired) in [
            (vec![missing.to_vec(), list(0)], true),
            (vec![missing.to_vec(), list(1)], false),
            (vec![missing.to_vec(), missing.to_vec()], false),
            (vec![missing.to_vec(), denied.to_vec()], false),
            (vec![denied.to_vec()], false),
            (vec![unavailable.to_vec()], false),
            (vec![Vec::new()], false),
        ] {
            let (store, server) = respond_with(responses, None).await?;
            let failure = tokio::time::timeout(
                Duration::from_secs(5),
                store.object_metadata("raw-test", KEY),
            )
            .await?
            .err()
            .context("unexpected metadata")?;
            tokio::time::timeout(Duration::from_secs(5), server).await???;
            assert_eq!(failure.is::<RetiredObject>(), retired);
        }
        Ok(())
    }

    #[tokio::test]
    async fn download_reads_admitted_bytes_and_rejects_oversized_objects()
    -> Result<()> {
        let (storage, server) = respond_once(
            b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\nConnection: close\r\n\r\nraw",
            Some("\"admitted-etag\""),
        ).await?;
        let result = tokio::time::timeout(
            Duration::from_secs(5),
            storage
                .download_file("tenant/raw/object.txt", "\"admitted-etag\""),
        )
        .await??;
        assert_eq!(result, Bytes::from_static(b"raw"));
        server.await??;

        let (storage, server) = respond_once(
            b"HTTP/1.1 200 OK\r\nContent-Length: 52428801\r\nConnection: close\r\n\r\n",
            Some("\"admitted-etag\""),
        ).await?;
        let result = tokio::time::timeout(
            Duration::from_secs(5),
            storage
                .download_file("tenant/raw/object.txt", "\"admitted-etag\""),
        )
        .await?;
        assert!(
            result.is_err_and(|error| error
                .to_string()
                .contains("download range"))
        );
        server.await??;
        Ok(())
    }

    #[tokio::test]
    async fn admission_uses_gateway_metadata_from_only_the_configured_bucket()
    -> Result<()> {
        let (storage, server) = respond_once(
            b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nContent-Type: text/plain\r\nETag: \"admitted-etag\"\r\nConnection: close\r\nx-amz-meta-tenant: tenant\r\nx-amz-meta-owner: example-owner\r\nx-amz-meta-viewer: user:reader, , user:other\r\nx-amz-meta-authz-origin: gateway\r\nx-amz-meta-authz-permission: ingest\r\nx-amz-meta-authz-resource: raw:tenant/raw/object.txt\r\nx-amz-meta-authz-issuer: https://issuer.example\r\nx-amz-meta-authz-delegation-id: delegation\r\nx-amz-meta-authz-gol-admission: example-handle\r\nx-amz-meta-ingestion-sha256: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\r\n\r\n",
            None,
        ).await?;
        let key = "tenant/raw/object.txt";
        assert!(storage.object_metadata("foreign", key).await.is_err());
        let metadata = tokio::time::timeout(
            Duration::from_secs(5),
            storage.object_metadata("raw-test", key),
        )
        .await??;

        assert_eq!(
            metadata.authorization.require_trusted_ingestion(key)?,
            "tenant"
        );
        assert_eq!(
            metadata.authorization.viewers,
            ["user:reader", "user:other"]
        );
        assert_eq!(metadata.e_tag, "\"admitted-etag\"");
        assert_eq!(metadata.content_type.as_deref(), Some("text/plain"));
        server.await??;
        Ok(())
    }

    #[test]
    fn test_sanitize_key_with_valid_paths() {
        assert!(S3Adapter::sanitize_key("tenant1/group1/file.json").is_ok());
        assert!(S3Adapter::sanitize_key("acme_tenant/config.yaml").is_ok());
    }

    #[test]
    fn test_sanitize_key_rejects_path_traversal() {
        assert!(S3Adapter::sanitize_key("tenant1/../../etc/passwd").is_err());
        assert!(S3Adapter::sanitize_key("..\\..\\secret.txt").is_err());
    }

    #[test]
    fn test_sanitize_key_rejects_null_bytes() {
        assert!(S3Adapter::sanitize_key("tenant1/file\0name.bin").is_err());
    }

    #[test]
    fn test_sanitize_key_enforces_strict_tenant_boundaries() {
        assert!(
            S3Adapter::sanitize_key("invalid.tenant/group/file.txt").is_err()
        );

        let huge_tenant = "a".repeat(65);
        assert!(
            S3Adapter::sanitize_key(&format!("{huge_tenant}/group/file.txt"))
                .is_err()
        );
    }

    #[test]
    fn test_sanitize_key_rejects_reserved_os_names() {
        assert!(S3Adapter::sanitize_key("CON/group/file.txt").is_err());
        assert!(S3Adapter::sanitize_key("tenant1/NUL/file.txt").is_err());
    }
}
