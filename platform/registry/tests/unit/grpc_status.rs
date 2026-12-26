//! Transport failures must not disclose Registry's private storage
//! coordinates.

use anyhow::{Context, Result};
use galadril_ontology::archive::remote::RemoteError;
use tonic::Code;

use super::domain_status;

#[test]
fn remote_archive_conflicts_are_structured_and_storage_failures_are_private() {
    let conflict = domain_status(RemoteError::Conflict.into());
    assert_eq!(conflict.code(), Code::Aborted);
    assert_eq!(conflict.message(), "Registry publication changed");
    let unavailable = domain_status(RemoteError::Unavailable.into());
    assert_eq!(unavailable.code(), Code::Unavailable);
    assert_eq!(unavailable.message(), "Registry storage is unavailable");
    let corrupt = domain_status(RemoteError::Integrity.into());
    assert_eq!(corrupt.code(), Code::DataLoss);
    assert_eq!(
        corrupt.message(),
        "Registry persisted state failed validation"
    );
}

#[test]
fn http_failure_cannot_reveal_repository_paths_or_signed_query_strings()
-> Result<()> {
    let response = tonic::codegen::http::Response::builder()
        .status(503)
        .body(String::new())?;
    let error=reqwest::Response::from(response).error_for_status().err().context("fixture did not produce an HTTP error")?.with_url("http://private-storage.invalid/repositories/secret-repository?signature=sensitive-test-value".parse()?);
    let status = domain_status(anyhow::Error::new(error));
    assert_eq!(status.code(), Code::Unavailable);
    assert_eq!(status.message(), "Registry storage is unavailable");
    assert!(!status.to_string().contains("secret-repository"));
    assert!(!status.to_string().contains("signature"));
    Ok(())
}

#[test]
fn gateway_metadata_preserves_wire_format_and_redacts_debug_output()
-> Result<()> {
    use tonic::service::Interceptor;

    let mut credential = super::GatewayCredential::from_key(&[0xa5; 32])?;
    let request = credential.call(tonic::Request::new(()))?;
    let value = request
        .metadata()
        .get("x-galadril-registry-key")
        .context("Missing Gateway credential")?;
    let expected = "a5".repeat(32);
    assert!(value.to_str()? == expected);
    assert!(value.is_sensitive());
    assert!(!format!("{request:?}").contains(&expected));
    assert!(super::GatewayCredential::from_key(&[0; 31]).is_err());
    Ok(())
}

#[test]
fn typed_publication_negotiation_requires_one_exact_version() {
    use tonic::metadata::MetadataValue;

    use super::{PROJECTION_PROTOCOL, accepts_typed_binding};

    let mut request =
        tonic::Request::new(crate::proto::GetGolBindingRequest::default());
    assert!(!accepts_typed_binding(&request));
    request
        .metadata_mut()
        .insert(PROJECTION_PROTOCOL, MetadataValue::from_static("1"));
    assert!(!accepts_typed_binding(&request));
    request
        .metadata_mut()
        .insert(PROJECTION_PROTOCOL, MetadataValue::from_static("2"));
    assert!(accepts_typed_binding(&request));
    request
        .metadata_mut()
        .append(PROJECTION_PROTOCOL, MetadataValue::from_static("2"));
    assert!(!accepts_typed_binding(&request));
}
