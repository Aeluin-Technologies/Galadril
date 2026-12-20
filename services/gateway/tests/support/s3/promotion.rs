use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

use anyhow::Result;
use aws_config::Region;
use aws_sdk_s3::Client;
use aws_sdk_s3::config::Credentials;
use axum::extract::Request;
use axum::http::{Method, StatusCode, header};
use axum::response::IntoResponse;

use super::super::S3Uploader;
use crate::application::ports::upload_store::{
    UploadFinalization, UploadStore,
};

#[tokio::test]
async fn promotion_requires_a_reported_final_revision_before_purging_staging()
-> Result<()> {
    let deletes = Arc::new(AtomicUsize::new(0));
    let observed = Arc::clone(&deletes);
    let storage = axum::Router::new().fallback(move |request: Request| {
        let observed = Arc::clone(&observed);
        async move {
            match *request.method() {
                Method::HEAD => (
                    StatusCode::OK,
                    [(header::ETAG, "\"admitted-stage\""), (header::CONTENT_TYPE, "application/json")],
                    "",
                ).into_response(),
                Method::PUT => {
                    let if_match = request.headers().get("x-amz-copy-source-if-match").and_then(|value| value.to_str().ok());
                    let if_absent = request.headers().get(header::IF_NONE_MATCH).and_then(|value| value.to_str().ok());
                    if if_match != Some("\"admitted-stage\"") || if_absent != Some("*") {
                        return StatusCode::PRECONDITION_FAILED.into_response();
                    }
                    let revision = if request.uri().path().ends_with("/known.json") {
                        "<ETag>&quot;different-final-version&quot;</ETag>"
                    } else {
                        ""
                    };
                    (
                        StatusCode::OK,
                        [(header::CONTENT_TYPE, "application/xml")],
                        format!("<CopyObjectResult><LastModified>2026-12-07T10:00:00Z</LastModified>{revision}</CopyObjectResult>"),
                    ).into_response()
                },
                Method::DELETE => {
                    observed.fetch_add(1, Ordering::Relaxed);
                    StatusCode::NO_CONTENT.into_response()
                },
                _ => StatusCode::BAD_REQUEST.into_response(),
            }
        }
    });
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let server =
        tokio::spawn(async move { axum::serve(listener, storage).await });
    let config = aws_sdk_s3::config::Builder::new()
        .behavior_version_latest()
        .region(Region::new("us-east-1"))
        .credentials_provider(Credentials::new(
            "fixture-access",
            "fixture-secret",
            None,
            None,
            "test",
        ))
        .endpoint_url(endpoint)
        .force_path_style(true)
        .build();
    let client = Client::from_conf(config);
    let uploader = S3Uploader {
        controls: Box::new(super::library::FixtureControls),
        client: client.clone(),
        upload_client: client,
        staging_bucket: "staging".into(),
        destination_bucket: "lake".into(),
    };
    let complete = |destination_key| {
        uploader.finalize_upload(UploadFinalization {
            digest_hex:"44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
            staging_key: "tenant/owner/email/11111111111111111111111111111111",
            staging_revision: "\"admitted-stage\"",
            gol_admission: "fixture-admission",
            destination_key,
            tenant_id: "tenant",
            user_id: "owner",
            authn_issuer: "fixture-authority",
            delegation_id: "fixture-delegation",
            tagging_query: None,
        })
    };
    let unknown =
        "tenant/raw/email/11111111111111111111111111111111/unknown.json";
    let known = "tenant/raw/email/22222222222222222222222222222222/known.json";
    let Err(error) = complete(unknown).await else {
        anyhow::bail!(
            "Promotion with unknown final revision was acknowledged"
        );
    };
    assert_eq!(
        error.to_string(),
        "Finalized upload revision is unavailable"
    );
    assert_eq!(deletes.load(Ordering::Relaxed), 0);
    assert_eq!(complete(known).await?, known);
    assert_eq!(deletes.load(Ordering::Relaxed), 1);
    server.abort();
    Ok(())
}
