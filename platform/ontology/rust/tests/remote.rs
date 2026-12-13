//! Verify RustFS preconditions before running the publication protocol.

#[path = "support/rustfs.rs"]
mod rustfs;

use galadril_ontology::archive::remote::{
    RemoteError, RemoteOptions, RemoteStore,
};

#[test]
fn remote_windows_require_whole_milliseconds_within_bounds() {
    use std::time::Duration;

    for reader_window in [
        Duration::ZERO,
        Duration::from_nanos(1_000_001),
        Duration::from_millis(3_600_001),
        Duration::MAX,
    ] {
        let options = RemoteOptions {
            reader_window,
            ..RemoteOptions::default()
        };
        assert!(matches!(
            options.validate(),
            Err(RemoteError::Configuration)
        ));
    }

    let options = RemoteOptions {
        reader_window: Duration::from_millis(1),
        publication_window: Duration::from_secs(3_600),
        timeout: Duration::from_millis(1_001),
        ..RemoteOptions::default()
    };
    assert!(options.validate().is_ok());
}

#[test]
fn publication_generations_reject_unparseable_identifiers()
-> Result<(), Box<dyn std::error::Error>> {
    use galadril_ontology::archive::remote::Generation;
    assert!("invalid".parse::<Generation>().is_err());
    let generation: Generation = "e2c31fa800614419aa21ccb13c009bff".parse()?;
    assert_eq!(generation.to_string(), "e2c31fa800614419aa21ccb13c009bff");
    Ok(())
}

#[tokio::test]
#[ignore = "starts the version-pinned local RustFS image"]
async fn docker_rustfs_preconditions_reject_versioned_buckets()
-> Result<(), rustfs::TestError> {
    use aws_sdk_s3::types::{BucketVersioningStatus, VersioningConfiguration};

    let fixture = rustfs::start().await?;
    let tenant: galadril_ontology::Name = "test_tenant".parse()?;
    let project: galadril_ontology::QualifiedName =
        "isolated.project".parse()?;
    let connect = || {
        RemoteStore::connect(
            fixture.client.clone(),
            rustfs::BUCKET,
            tenant.clone(),
            project.clone(),
            RemoteOptions::default(),
        )
    };
    let store = connect().await?;
    assert_eq!(store.active().await?, None);
    assert!(rustfs::object_keys(&fixture.client).await?.is_empty());
    let anonymous =
        reqwest::get(format!("{}/{}/", fixture.endpoint, rustfs::BUCKET))
            .await?;
    assert!(anonymous.status().is_client_error());
    fixture
        .client
        .put_bucket_versioning()
        .bucket(rustfs::BUCKET)
        .versioning_configuration(
            VersioningConfiguration::builder()
                .status(BucketVersioningStatus::Enabled)
                .build(),
        )
        .send()
        .await?;
    assert!(matches!(
        connect().await,
        Err(RemoteError::UnsupportedStorage)
    ));
    fixture.container.stop().await?;
    Ok(())
}
