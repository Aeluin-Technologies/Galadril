//! Integrity, range coalescing and transport metadata checks.

use std::collections::BTreeSet;
use std::io;
use std::sync::Arc;
use std::time::Duration;

use aws_sdk_s3::config::retry::RetryConfig;
use aws_sdk_s3::config::{BehaviorVersion, Credentials, Region};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;

use super::{
    Artifact, Generation, RemoteError, S3, Source, Window, group_ranges,
};
use crate::archive::remote::cache::Cache;
use crate::archive::remote::{RemoteOptions, RemoteStore};
use crate::archive::{RangeReader, RangeRequest};

type TestError = Box<dyn std::error::Error>;

#[test]
fn batches_only_adjacent_bounded_ranges() {
    let range = |index, offset, length| {
        (
            index,
            RangeRequest {
                offset,
                length,
                sha256: [0; 32],
            },
            offset + length as u64,
        )
    };
    let groups = group_ranges(vec![
        range(0, 20, 4),
        range(1, 10, 8),
        range(2, 24, 4),
        range(3, 28, super::MAX_BLOCK),
    ]);
    let windows: Vec<_> = groups
        .iter()
        .map(|group| (group.start, group.end, group.members.len()))
        .collect();
    assert_eq!(
        windows,
        [
            (10, 18, 1),
            (20, 28, 2),
            (28, 28 + super::MAX_BLOCK as u64, 1)
        ]
    );
}

async fn assert_range_request(
    socket: &mut TcpStream,
    range: &str,
) -> io::Result<()> {
    let mut request = Vec::new();
    loop {
        let mut chunk = [0; 256];
        let count = socket.read(&mut chunk).await?;
        let data = chunk.get(..count).ok_or(io::ErrorKind::InvalidData)?;
        request.extend_from_slice(data);
        if count == 0 || request.len() > 8192 {
            return Err(io::ErrorKind::InvalidData.into());
        }
        if request.windows(4).any(|marker| marker == b"\r\n\r\n") {
            break;
        }
    }
    let request = String::from_utf8_lossy(&request).to_ascii_lowercase();
    if !request.lines().any(|line| line == range) ||
        !request.lines().any(|line| line == "if-match: \"fixture\"")
    {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    Ok(())
}

fn fixture_client(endpoint: &str) -> aws_sdk_s3::Client {
    aws_sdk_s3::Client::from_conf(
        aws_sdk_s3::config::Builder::new()
            .behavior_version(BehaviorVersion::latest())
            .region(Region::new("us-east-1"))
            .credentials_provider(Credentials::new(
                "fixture_user",
                "fixture_secret",
                None,
                None,
                "test",
            ))
            .retry_config(RetryConfig::disabled())
            .endpoint_url(endpoint)
            .force_path_style(true)
            .build(),
    )
}

#[tokio::test]
#[ignore = "opens an ephemeral loopback socket for cold range reads"]
async fn cold_32_readers_share_one_exact_range() -> Result<(), TestError> {
    const READERS: usize = 32;
    const BYTES: usize = 256 * 1024;
    let content: Arc<[u8]> = vec![42; BYTES].into();
    let range = RangeRequest {
        sha256: super::digest(&content),
        offset: 0,
        length: BYTES,
    };
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let (stop, mut shutdown) = tokio::sync::oneshot::channel::<()>();
    let payload = Arc::clone(&content);
    let peer = tokio::spawn(async move {
        let mut requests = tokio::task::JoinSet::new();
        loop {
            tokio::select! {
                biased;
                _ = &mut shutdown => break,
                accepted = listener.accept() => {
                    let (mut socket, _) = accepted?;
                    let payload = Arc::clone(&payload);
                    requests.spawn(async move {
                        let last = BYTES - 1;
                        assert_range_request(
                            &mut socket, &format!("range: bytes=0-{last}")
                        ).await?;
                        let headers = format!(
                            "HTTP/1.1 206 Partial Content\r\nContent-Range: bytes 0-{last}/{BYTES}\r\nContent-Length: {BYTES}\r\nETag: \"fixture\"\r\nConnection: close\r\n\r\n"
                        );
                        tokio::time::sleep(Duration::from_millis(20)).await;
                        socket.write_all(headers.as_bytes()).await?;
                        socket.write_all(&payload).await?;
                        socket.shutdown().await
                    });
                },
            }
        }
        while let Some(request) = requests.join_next().await {
            request.map_err(io::Error::other)??;
        }
        Ok::<_, io::Error>(())
    });

    let options = RemoteOptions {
        ram_bytes: 0,
        ..RemoteOptions::default()
    };
    let store = RemoteStore {
        storage: S3::new(
            fixture_client(&endpoint),
            "fixture",
            "fixture/".into(),
            options.timeout,
        ),
        tenant: "fixture".into(),
        cache: Arc::new(Cache::new(0, None)),
        counters: Arc::default(),
        range_flights: Arc::default(),
        options,
    };
    let artifact = Artifact {
        id: Generation::new(),
        pin: [0; 32],
        bytes: BYTES as u64,
        etag: "\"fixture\"".into(),
        provenance: None,
    };
    let source = Source::new(
        &store,
        artifact,
        Window::new(store.options.reader_window),
    );
    let started = std::time::Instant::now();
    let received = futures::future::try_join_all(
        (0..READERS).map(|_| source.fetch(range)),
    )
    .await?;
    let elapsed = started.elapsed().as_micros();
    stop.send(()).map_err(|()| "fixture server stopped early")?;
    peer.await??;

    assert_eq!(received.len(), READERS);
    assert!(
        received
            .iter()
            .all(|body| body.as_ref() == content.as_ref())
    );
    let distinct_buffers = received
        .iter()
        .map(|body| body.as_ptr())
        .collect::<BTreeSet<_>>()
        .len();
    let metrics = store.metrics();
    eprintln!(
        "readers={READERS} requests={} wire_bytes={} distinct_buffers={distinct_buffers} payload_bytes={} elapsed_us={elapsed}",
        metrics.requests,
        metrics.bytes,
        distinct_buffers * BYTES
    );
    assert_eq!(metrics.requests, 1);
    assert_eq!(metrics.bytes, BYTES as u64);
    assert_eq!(distinct_buffers, 1);
    Ok(())
}

async fn faulty_response(
    headers: &'static str,
    body: &'static [u8],
    delay: Duration,
) -> Result<RemoteError, TestError> {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let peer = tokio::spawn(async move {
        let (mut socket, _) = listener.accept().await?;
        assert_range_request(&mut socket, "range: bytes=0-63").await?;
        socket.write_all(headers.as_bytes()).await?;
        if !delay.is_zero() {
            tokio::time::sleep(delay).await;
        }
        if !body.is_empty() {
            socket.write_all(body).await?;
        }
        socket.shutdown().await
    });
    let client = fixture_client(&endpoint);
    let storage = S3::new(
        client,
        "fixture",
        "fixture/".into(),
        Duration::from_millis(350),
    );
    let artifact = Artifact {
        id: Generation::new(),
        pin: [0; 32],
        bytes: 100,
        etag: "\"fixture\"".into(),
        provenance: None,
    };
    let response = storage.range("object", &artifact, 0, 64).await;
    if delay.is_zero() {
        peer.await??;
    } else {
        peer.abort();
    }
    response
        .err()
        .ok_or_else(|| "faulty GET was accepted".into())
}

#[tokio::test]
#[ignore = "opens an ephemeral loopback socket for HTTP fault injection"]
async fn http_incomplete_or_non_range_responses_are_rejected()
-> Result<(), TestError> {
    let partial = "HTTP/1.1 206 Partial Content\r\nContent-Range: bytes 0-63/100\r\nContent-Length: 64\r\nETag: \"fixture\"\r\nConnection: close\r\n\r\n";
    let whole = "HTTP/1.1 200 OK\r\nContent-Length: 100\r\nETag: \"fixture\"\r\nConnection: close\r\n\r\n";
    assert_eq!(
        faulty_response(partial, b"short", Duration::ZERO).await?,
        RemoteError::Integrity
    );
    assert_eq!(
        faulty_response(whole, &[0; 100], Duration::ZERO).await?,
        RemoteError::Integrity
    );
    assert_eq!(
        faulty_response(partial, b"", Duration::from_secs(2)).await?,
        RemoteError::Timeout
    );
    Ok(())
}
