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
        controls: Box::new(super::library::FixtureControls),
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
            digest_hex:"44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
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
        .key(&destination)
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
            digest_hex:"44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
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
    {
        use base64::Engine as _;
        use sha2::{Digest as _, Sha256};

        use crate::domain::upload::{Session, State};
        let mut aborted = Session::fixture();
        aborted.state = State::Rejected;
        aborted.reason = Some("expired_pending".into());
        aborted.object = destination.clone();
        aborted.issuer = "test".into();
        aborted.group = "email".into();
        aborted.file.name = "mail.json".into();
        aborted.staging = staging_key.into();
        aborted.file.size = 2;
        aborted.file.mime = "application/json".into();
        aborted.file.checksum = base64::engine::general_purpose::STANDARD
            .encode(Sha256::digest(b"{}"));
        aborted.admission_hash =
            Sha256::digest(b"trusted-ingress-receipt").to_vec();
        aborted.delegation = "different".into();
        assert!(uploader.purge_unadmitted(&aborted).await.is_err());
        aborted.delegation = "delegation".into();
        aborted.object_etag = "stale".into();
        assert!(uploader.purge_unadmitted(&aborted).await.is_err());
        aborted.object_etag.clear();
        aborted.state = State::Admitted;
        assert!(uploader.purge_unadmitted(&aborted).await.is_err());
        assert!(uploader.promoted(&aborted).await?.is_some());
        aborted.state = State::Rejected;
        uploader.purge_unadmitted(&aborted).await?;
        uploader.purge_unadmitted(&aborted).await?;
        assert!(uploader.promoted(&aborted).await?.is_none());
    }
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
    let incorrect = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=";
    assert!(uploader.read(file.destination, incorrect).await.is_err());
    assert!(
        uploader
            .download_url(file.destination, incorrect, 60)
            .await
            .is_err()
    );
    assert!(uploader.read(file.destination, file.checksum).await.is_ok());
    assert!(
        uploader
            .download_url(file.destination, file.checksum, 60)
            .await
            .is_ok()
    );
    uploader.delete(file.destination).await?;
    uploader.delete_staging(file.source).await?;

    // Both cancellations and successful copies can be followed by a late
    // signed PUT. A subsequent sweep must clean these without touching
    // unrelated keys or a fresh upload.
    let foreign = "tenant/owner/other/name.txt";
    for key in [file.source, foreign] {
        client
            .put_object()
            .bucket("staging")
            .key(key)
            .body(aws_sdk_s3::primitives::ByteStream::from_static(b"late"))
            .send()
            .await?;
    }
    let now = chrono::Utc::now().timestamp();
    let mut cursor = Default::default();
    uploader.sweep_staging(&mut cursor, now).await?;
    for key in [file.source, staging_key, foreign] {
        assert!(uploader.staging_revision(key).await.is_ok());
    }
    uploader.sweep_staging(&mut cursor, now + 7200).await?;
    for key in [file.source, staging_key] {
        assert!(uploader.staging_revision(key).await.is_err());
    }
    assert!(uploader.staging_revision(foreign).await.is_ok());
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
        controls: Box::new(super::library::FixtureControls),
        client: Client::from_conf(config.clone()),
        upload_client: Client::from_conf(
            config
                .to_builder()
                .endpoint_url("https://studio.example")
                .build(),
        ),
        staging_bucket: "staging".into(),
        destination_bucket: "lake".into(),
    };
    let declaration = crate::domain::upload::Declaration::fixture("input.txt");
    let (raw_url, raw_headers) = uploader
        .presign_upload(
            "tenant/user/group/nonce",
            Duration::from_secs(60),
            &declaration,
            crate::application::ports::upload_store::UploadAudience::Interactive,
        )
        .await?;
    let (internal, signed_headers) = uploader
        .presign_upload(
            "tenant/user/group/nonce",
            Duration::from_secs(60),
            &declaration,
            crate::application::ports::upload_store::UploadAudience::Extension,
        )
        .await?;
    assert!(raw_url.starts_with(
        "https://studio.example/staging/tenant/user/group/nonce?"
    ));
    assert!(internal.starts_with(
        "http://localhost:19000/staging/tenant/user/group/nonce?"
    ));
    assert_eq!(signed_headers, raw_headers);
    assert_eq!(
        signed_headers.get("x-amz-checksum-sha256"),
        Some(&declaration.checksum)
    );
    assert_eq!(
        raw_headers.get("if-none-match").map(String::as_str),
        Some("*")
    );
    assert_eq!(
        raw_headers.get("content-type").map(String::as_str),
        Some("text/plain")
    );
    let signed = reqwest::Url::parse(&raw_url)?;
    let fields = signed
        .query_pairs()
        .find(|(k, _)| k.eq_ignore_ascii_case("x-amz-signedheaders"))
        .context("Missing signed upload headers")?
        .1;
    assert!(fields.split(';').any(|field| field == "content-length"));
    assert!(
        raw_headers.get("x-amz-checksum-sha256") ==
            Some(&declaration.checksum) ||
            signed.query_pairs().any(|(k, v)| k
                .eq_ignore_ascii_case("x-amz-checksum-sha256") &&
                v == declaration.checksum)
    );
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
    assert_eq!(
        headers.get("x-amz-checksum-sha256").map(String::as_str),
        Some("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")
    );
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
    assert!(
        uploader
            .download_url("tenant/file.txt", &declaration.checksum, 301)
            .await
            .is_err()
    );
    Ok(())
}

pub(super) struct FixtureControls;

#[async_trait::async_trait]
impl crate::application::ports::upload_inspection::UploadInspection
    for FixtureControls
{
    async fn verify(
        &self,
        _scope: crate::application::ports::upload_inspection::InspectionScope<
            '_,
        >,
        mime: &str,
        content: &[u8],
    ) -> Result<()> {
        anyhow::ensure!(
            mime == "text/plain" && content == b"hello",
            "Unexpected fixture content"
        );
        Ok(())
    }
}
