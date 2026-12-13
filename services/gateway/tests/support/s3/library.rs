use std::time::Duration;

use anyhow::{Context, Result};
use aws_config::Region;
use aws_sdk_s3::Client;
use aws_sdk_s3::config::Credentials;

use super::super::S3Uploader;
use crate::application::ports::pengolo_store::PengoloObjects;
use crate::application::ports::upload_store::{
    UploadFinalization, UploadStore,
};

#[tokio::test]
async fn pengolo_storage_server_enforces_checksums_and_copy_preconditions()
-> Result<()> {
    use testcontainers_modules::testcontainers::core::{
        IntoContainerPort, WaitFor,
    };
    use testcontainers_modules::testcontainers::runners::AsyncRunner;
    use testcontainers_modules::testcontainers::{GenericImage, ImageExt};
    let container=GenericImage::new("rustfs/rustfs","1.0.1@sha256:1803faef57627e2d9c2e7d89d655d712ddded5389040054987163043fecb6a3c")
        .with_exposed_port(9000.tcp()).with_wait_for(WaitFor::Nothing)
        .with_env_var("RUSTFS_ACCESS_KEY","minioadmin").with_env_var("RUSTFS_SECRET_KEY","minioadmin")
        .with_env_var("RUSTFS_CONSOLE_ENABLE","false").with_cmd(["rustfs","/data"]).start().await?;
    let endpoint = format!(
        "http://{}:{}",
        container.get_host().await?,
        container.get_host_port_ipv4(9000).await?
    );
    let http = reqwest::Client::builder()
        .no_proxy()
        .timeout(Duration::from_secs(1))
        .build()?;
    let deadline = tokio::time::Instant::now() + Duration::from_secs(60);
    // Liveness precedes storage and IAM initialization; only readiness
    // gates S3 writes.
    loop {
        if http
            .get(format!("{endpoint}/health/ready"))
            .send()
            .await
            .is_ok_and(|response| response.status().is_success())
        {
            break;
        }
        anyhow::ensure!(
            tokio::time::Instant::now() < deadline,
            "Storage fixture failed storage/IAM readiness"
        );
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    let config = aws_sdk_s3::config::Builder::new()
        .behavior_version_latest()
        .region(Region::new("us-east-1"))
        .credentials_provider(Credentials::new(
            "minioadmin",
            "minioadmin",
            None,
            None,
            "test",
        ))
        .endpoint_url(&endpoint)
        .force_path_style(true)
        .build();
    let client = Client::from_conf(config);
    client
        .list_buckets()
        .send()
        .await
        .context("Authenticating storage fixture before writes")?;
    for bucket in ["staging", "lake"] {
        client
            .create_bucket()
            .bucket(bucket)
            .send()
            .await
            .with_context(|| {
                format!("Creating storage fixture bucket {bucket}")
            })?;
    }
    let uploader = S3Uploader {
        client: client.clone(),
        upload_client: client.clone(),
        staging_bucket: "staging".into(),
        destination_bucket: "lake".into(),
    };
    // Raw ingestion uses a separate promotion path from Pengolo. Its MIME
    // type must survive replacement of untrusted authorization metadata.
    let staging_key = "tenant/owner/email/11111111111111111111111111111111";
    client
        .put_object()
        .bucket("staging")
        .key(staging_key)
        .body(aws_sdk_s3::primitives::ByteStream::from_static(b"{}"))
        .content_type("application/json")
        .metadata("owner", "untrusted")
        .send()
        .await?;
    let destination = uploader
        .finalize_upload(UploadFinalization {
            staging_key,
            staging_revision: &uploader.staging_revision(staging_key).await?,
            gol_admission: "trusted-ingress-receipt",
            destination_key: "tenant/raw/email/11111111111111111111111111111111/mail.json",
            tenant_id: "tenant",
            user_id: "owner",
            authn_issuer: "test",
            delegation_id: "delegation",
            tagging_query: None,
        })
        .await?;
    let promoted = client
        .head_object()
        .bucket("lake")
        .key(destination)
        .send()
        .await?;
    assert_eq!(promoted.content_type(), Some("application/json"));
    assert_eq!(
        promoted
            .metadata()
            .and_then(|metadata| metadata.get("authz-gol-admission"))
            .map(String::as_str),
        Some("trusted-ingress-receipt")
    );
    assert_eq!(
        promoted
            .metadata()
            .and_then(|metadata| metadata.get("owner"))
            .map(String::as_str),
        Some("owner")
    );
    client
        .put_object()
        .bucket("staging")
        .key(staging_key)
        .body(aws_sdk_s3::primitives::ByteStream::from_static(b"{}"))
        .send()
        .await?;
    assert!(uploader.finalize_upload(UploadFinalization {
        staging_key,
        staging_revision: &uploader.staging_revision(staging_key).await?,
        gol_admission: "replacement-must-not-appear",
        destination_key: "tenant/raw/email/11111111111111111111111111111111/mail.json",
        tenant_id: "tenant", user_id: "owner", authn_issuer: "test", delegation_id: "replay", tagging_query: None,
    }).await.is_err());
    let unchanged = client
        .head_object()
        .bucket("lake")
        .key("tenant/raw/email/11111111111111111111111111111111/mail.json")
        .send()
        .await?;
    assert_eq!(
        unchanged
            .metadata()
            .and_then(|metadata| metadata.get("authz-gol-admission"))
            .map(String::as_str),
        Some("trusted-ingress-receipt")
    );
    let file = crate::application::ports::pengolo_store::StagedFile {
        generated: false,
        tenant: "tenant",
        owner: "owner",
        source: "tenant/owner/pengolo/00000000000000000000000000000001",
        destination: "tenant/owner/pengolo/file.txt",
        mime: "text/plain",
        size: 5,
        name: "file.txt",
        checksum: "LPJNul+wow4m6DsqxbninhsWHlwfp0JecwQzYpOLmCQ=",
    };
    let (url, headers) = uploader.upload_url(&file).await?;
    let http = reqwest::Client::builder().no_proxy().build()?;
    let put = |content: &'static str| {
        let mut request = http.put(&url);
        for (name, value) in &headers {
            request = request.header(name, value);
        }
        request.body(content)
    };
    assert!(!put("wrong").send().await?.status().is_success());
    assert!(put("hello").send().await?.status().is_success());
    assert_eq!(
        put("hello").send().await?.status(),
        reqwest::StatusCode::PRECONDITION_FAILED
    );
    client
        .put_object()
        .bucket("lake")
        .key(file.destination)
        .body(aws_sdk_s3::primitives::ByteStream::from_static(b"other"))
        .send()
        .await
        .context("Writing conflicting destination")?;
    assert!(
        uploader.finalize(&file).await.is_err(),
        "Existing destination must never be overwritten"
    );
    let existing = client
        .get_object()
        .bucket("lake")
        .key(file.destination)
        .send()
        .await
        .context("Reading conflicting destination")?
        .body
        .collect()
        .await?
        .into_bytes();
    assert_eq!(existing.as_ref(), b"other");
    uploader.delete(file.destination).await?;
    client
        .put_object()
        .bucket("lake")
        .key(file.destination)
        .content_type(file.mime)
        .metadata("owner", file.owner)
        .metadata("tenant", "other-tenant")
        .metadata("purpose", "pengolo")
        .metadata("upload-sha256", file.checksum)
        .metadata("filename", file.name)
        .body(aws_sdk_s3::primitives::ByteStream::from_static(b"hello"))
        .send()
        .await
        .context("Writing conflicting destination")?;
    assert!(
        uploader.finalize(&file).await.is_err(),
        "A conflicting destination cannot be accepted as an idempotent retry"
    );
    uploader.delete(file.destination).await?;
    assert!(uploader.finalize(&file).await? > 0);
    assert!(uploader.finalize(&file).await? > 0);
    uploader.delete(file.destination).await?;
    uploader.delete_staging(file.source).await?;
    Ok(())
}

#[tokio::test]
async fn pengolo_uploads_are_write_once_and_bind_metadata() -> Result<()> {
    let config = aws_sdk_s3::config::Builder::new()
        .behavior_version_latest()
        .region(Region::new("us-east-1"))
        .credentials_provider(Credentials::new(
            "fixture", "fixture", None, None, "test",
        ))
        .endpoint_url("http://localhost:19000")
        .force_path_style(true)
        .build();
    let uploader = S3Uploader {
        client: Client::from_conf(config.clone()),
        upload_client: Client::from_conf(config),
        staging_bucket: "staging".into(),
        destination_bucket: "lake".into(),
    };
    let (url, headers) = uploader
        .upload_url(&crate::application::ports::pengolo_store::StagedFile {
            generated: false,
            tenant: "tenant",
            owner: "owner",
            source: "tenant/owner/pengolo/00000000000000000000000000000001",
            destination: "tenant/owner/pengolo/file.txt",
            mime: "text/plain",
            size: 12,
            name: "file.txt",
            checksum: "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        })
        .await?;
    assert!(reqwest::Url::parse(&url)?.path().starts_with("/staging/"));
    assert!(headers.contains_key("content-disposition"));
    let signed = reqwest::Url::parse(&url)?
        .query_pairs()
        .find(|(name, _)| name == "X-Amz-SignedHeaders")
        .map(|(_, value)| value.into_owned())
        .context("Missing signed headers")?;
    assert!(signed.split(';').any(|name| name == "content-disposition"));
    assert!(signed.split(';').any(|name| name == "content-length"));
    assert!(signed.split(';').any(|name| name == "x-amz-meta-tenant"));
    assert_eq!(headers.get("if-none-match").map(String::as_str), Some("*"));
    assert_eq!(
        headers.get("x-amz-meta-tenant").map(String::as_str),
        Some("tenant")
    );
    assert!(uploader.download_url("tenant/file.txt", 301).await.is_err());
    Ok(())
}
