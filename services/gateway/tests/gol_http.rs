//! Worker authentication precedes body parsing and every failure hides
//! metadata.

#[path = "../src/adapters/inbound/gol/wire.rs"]
mod wire;

use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::task::Poll;

use axum::body::{Body, Bytes, to_bytes};
use axum::http::{Request, StatusCode, header};
use axum::response::IntoResponse;
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Input {
    value: String,
}

#[test]
fn broker_handoff_issuer_requires_its_own_exact_header()
-> Result<(), Box<dyn std::error::Error>> {
    let worker = "a".repeat(64);
    let issuer = "b".repeat(64);
    let empty = axum::http::HeaderMap::new();
    assert!(!wire::authenticates_handoff_issuer(&empty, |_| true));
    let mut headers = empty;
    headers.insert("x-galadril-gol-worker-key", worker.parse()?);
    assert!(!wire::authenticates_handoff_issuer(&headers, |_| true));
    headers.insert("x-galadril-gol-handoff-key", worker.parse()?);
    assert!(!wire::authenticates_handoff_issuer(&headers, |key| key == issuer));
    headers.insert("x-galadril-gol-handoff-key", issuer.parse()?);
    assert!(wire::authenticates_handoff_issuer(&headers, |key| key == issuer));
    headers.append("x-galadril-gol-handoff-key", issuer.parse()?);
    assert!(!wire::authenticates_handoff_issuer(&headers, |_| true));

    Ok(())
}

#[tokio::test]
async fn unauthenticated_body_is_never_polled()
-> Result<(), Box<dyn std::error::Error>> {
    let polls = Arc::new(AtomicUsize::new(0));
    let observed = Arc::clone(&polls);
    let body = Body::from_stream(futures::stream::poll_fn(move |_| {
        observed.fetch_add(1, Ordering::SeqCst);
        Poll::Ready(Some(Ok::<Bytes, std::io::Error>(Bytes::from_static(
            b"secret",
        ))))
    }));
    let request = Request::builder().method("POST").body(body)?;
    let result = wire::decode::<Input>(request, 64, |_| true).await;
    assert!(result.is_err());
    assert_eq!(polls.load(Ordering::SeqCst), 0);
    Ok(())
}

#[tokio::test]
async fn missing_invalid_duplicate_or_unknown_key_never_reaches_json()
-> Result<(), Box<dyn std::error::Error>> {
    let key = "a".repeat(64);
    for values in [
        vec![],
        vec!["bad"],
        vec![key.as_str(), key.as_str()],
        vec![key.as_str()],
    ] {
        let mut request = Request::builder().method("POST");
        for value in values {
            request = request.header("x-galadril-gol-worker-key", value);
        }
        let result = wire::decode::<Input>(
            request.body(Body::from("secret malformed syntax"))?,
            64,
            |_| false,
        )
        .await;
        let Err(wire::DecodeFailure::Forbidden) = result else {
            return Err("Invalid credentials admitted a request".into());
        };
        let response = wire::DecodeFailure::Forbidden.into_response();
        assert_eq!(response.status(), StatusCode::FORBIDDEN);
        assert_eq!(
            response
                .headers()
                .get(header::CACHE_CONTROL)
                .and_then(|value| value.to_str().ok()),
            Some("no-store")
        );
        let body = to_bytes(response.into_body(), 1024).await?;
        assert!(!String::from_utf8_lossy(&body).contains("secret"));
    }
    Ok(())
}

#[tokio::test]
async fn admitted_json_is_bounded_and_errors_do_not_expose_names()
-> Result<(), Box<dyn std::error::Error>> {
    for body in [
        "{\"secret_field_name\":true}",
        "{",
        "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    ] {
        let request = Request::builder()
            .method("POST")
            .header("x-galadril-gol-worker-key", "a".repeat(64))
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from(body))?;
        let Err(wire::DecodeFailure::InvalidBody) =
            wire::decode::<Input>(request, 64, |_| true).await
        else {
            return Err("Invalid JSON was accepted".into());
        };
        let response = wire::DecodeFailure::InvalidBody.into_response();
        assert_eq!(response.status(), StatusCode::BAD_REQUEST);
        assert_eq!(
            response
                .headers()
                .get(header::CACHE_CONTROL)
                .and_then(|value| value.to_str().ok()),
            Some("no-store")
        );
        let body = to_bytes(response.into_body(), 1024).await?;
        assert!(!String::from_utf8_lossy(&body).contains("secret_field_name"));
    }
    let request = Request::builder()
        .method("POST")
        .header("x-galadril-gol-worker-key", "a".repeat(64))
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from("{\"value\":\"accepted\"}"))?;
    let Ok(input) = wire::decode::<Input>(request, 64, |_| true).await else {
        return Err("Valid worker JSON was rejected".into());
    };
    assert_eq!(input.value, "accepted");
    Ok(())
}

#[tokio::test]
async fn only_private_posts_authenticate_before_their_declared_body_limit()
-> Result<(), Box<dyn std::error::Error>> {
    use axum::Router;
    use axum::middleware::{self, Next};
    use axum::response::Response;
    use axum::routing::any;

    async fn limit(request: Request<Body>, next: Next) -> Response {
        wire::enforce_content_length(request, next, 64).await
    }
    async fn handler(request: Request<Body>) -> Response {
        match wire::decode::<Input>(request, 64, |_| false).await {
            Err(failure) => failure.into_response(),
            Ok(_) => wire::failure(StatusCode::INTERNAL_SERVER_ERROR),
        }
    }
    let router = Router::new()
        .route("/internal/gol/runtime", any(handler))
        .route("/internal/gol/effect", any(handler))
        .route("/internal/gol/runtime/extra", any(handler))
        .route("/graphql", any(handler))
        .layer(middleware::from_fn(limit));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let address = listener.local_addr()?;
    let server =
        tokio::spawn(async move { axum::serve(listener, router).await });
    let result = async {
        let client = reqwest::Client::new();
        for (method, path, expected) in [
            ("POST", "/internal/gol/runtime", StatusCode::FORBIDDEN),
            ("POST", "/internal/gol/effect", StatusCode::FORBIDDEN),
            (
                "GET",
                "/internal/gol/runtime",
                StatusCode::PAYLOAD_TOO_LARGE,
            ),
            (
                "POST",
                "/internal/gol/runtime/extra",
                StatusCode::PAYLOAD_TOO_LARGE,
            ),
            ("POST", "/graphql", StatusCode::PAYLOAD_TOO_LARGE),
        ] {
            let response = client
                .request(method.parse()?, format!("http://{address}{path}"))
                .header(header::CONTENT_TYPE, "application/json")
                .body("x".repeat(128))
                .send()
                .await?;
            assert_eq!(response.status(), expected, "{method} {path}");
            if expected == StatusCode::FORBIDDEN {
                assert_eq!(
                    response
                        .headers()
                        .get(header::CACHE_CONTROL)
                        .and_then(|value| value.to_str().ok()),
                    Some("no-store")
                );
            }
        }
        Ok::<(), Box<dyn std::error::Error>>(())
    }
    .await;
    server.abort();
    match server.await {
        Err(error) if error.is_cancelled() => {},
        Err(error) => return Err(error.into()),
        Ok(result) => result?,
    }
    result
}

#[tokio::test]
async fn content_type_is_checked_before_the_worker_body_is_polled()
-> Result<(), Box<dyn std::error::Error>> {
    let polls = Arc::new(AtomicUsize::new(0));
    let observed = Arc::clone(&polls);
    let body = Body::from_stream(futures::stream::poll_fn(move |_| {
        observed.fetch_add(1, Ordering::Relaxed);
        Poll::Ready(None::<Result<Bytes, std::io::Error>>)
    }));
    let request = Request::builder()
        .method("POST")
        .header("x-galadril-gol-worker-key", "a".repeat(64))
        .header(header::CONTENT_TYPE, "application/json")
        .header(header::CONTENT_TYPE, "text/plain")
        .body(body)?;

    let result = wire::decode::<Input>(request, 64, |_| true).await;

    assert!(matches!(result, Err(wire::DecodeFailure::InvalidBody)));
    assert_eq!(polls.load(Ordering::Relaxed), 0);
    Ok(())
}

#[tokio::test]
async fn attachment_receiver_never_accepts_the_worker_header()
-> Result<(), Box<dyn std::error::Error>> {
    let dedicated = "b".repeat(64);
    let sender = "a".repeat(64);
    for (header_name, key, accepted) in [
        ("x-galadril-gol-worker-key", &dedicated, false),
        ("x-galadril-gol-handoff-key", &dedicated, false),
        ("x-galadril-scribe-attachment-key", &sender, false),
        ("x-galadril-scribe-attachment-key", &dedicated, true),
    ] {
        let request = Request::builder()
            .method("POST")
            .header(header_name, key)
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from("{\"value\":\"accepted\"}"))?;
        let result =
            wire::decode_attachment_receiver::<Input>(request, |value| {
                value == dedicated
            })
            .await;
        assert_eq!(result.is_ok(), accepted);
    }
    let request = Request::builder()
        .method("POST")
        .header("x-galadril-scribe-attachment-key", &dedicated)
        .header("x-galadril-scribe-attachment-key", &dedicated)
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from("malformed"))?;
    assert!(matches!(
        wire::decode_attachment_receiver::<Input>(request, |_| true).await,
        Err(wire::DecodeFailure::Forbidden)
    ));
    Ok(())
}

#[tokio::test]
async fn document_receiver_credential_is_never_inferred_from_another_channel()
-> Result<(), Box<dyn std::error::Error>> {
    let dedicated = "b".repeat(64);
    let sender = "a".repeat(64);
    for (header_name, key, accepted) in [
        ("x-galadril-gol-worker-key", &dedicated, false),
        ("x-galadril-scribe-attachment-key", &dedicated, false),
        ("x-galadril-scribe-document-receiver-key", &sender, false),
        ("x-galadril-scribe-document-receiver-key", &dedicated, true),
    ] {
        let request = Request::builder()
            .method("POST")
            .header(header_name, key)
            .header(header::CONTENT_TYPE, "application/json")
            .body(Body::from("{\"value\":\"accepted\"}"))?;
        let result =
            wire::decode_document_receiver::<Input>(request, |value| {
                value == dedicated
            })
            .await;
        assert_eq!(result.is_ok(), accepted);
    }
    Ok(())
}
