use anyhow::Context;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::oneshot;
use tokio::task::JoinHandle;

use super::*;

const HEAD: &str = "aaaaaaaaaaaaaaaaaaaa";
const NEXT: &str = "bbbbbbbbbbbbbbbbbbbb";

struct MockResponse {
    status: &'static str,
    body: String,
}

fn response(status: &'static str, body: impl Into<String>) -> MockResponse {
    MockResponse {
        status,
        body: body.into(),
    }
}

fn branch_response(head: &str) -> MockResponse {
    response("200 OK", format!(r#"{{"id":"main","commit_id":"{head}"}}"#))
}

async fn mock_lakefs(
    responses: Vec<MockResponse>,
) -> Result<(String, JoinHandle<Result<Vec<String>>>)> {
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let address = listener.local_addr()?;
    let handle = tokio::spawn(async move {
        let mut requests = Vec::with_capacity(responses.len());
        for response in responses {
            let (mut stream, _) = listener.accept().await?;
            requests.push(read_request(&mut stream).await?);
            send_response(&mut stream, response).await?;
        }
        Ok(requests)
    });
    Ok((format!("http://{address}"), handle))
}

async fn send_response(
    stream: &mut TcpStream,
    response: MockResponse,
) -> Result<()> {
    let message = format!(
        "HTTP/1.1 {}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}",
        response.status,
        response.body.len(),
        response.body
    );
    stream.write_all(message.as_bytes()).await?;
    stream.shutdown().await?;
    Ok(())
}

async fn read_request(stream: &mut TcpStream) -> Result<String> {
    let mut request = Vec::with_capacity(4096);
    let mut chunk = [0_u8; 4096];
    loop {
        let read = stream.read(&mut chunk).await?;
        ensure!(read != 0, "mock request ended before headers");
        request.extend_from_slice(
            chunk.get(..read).context("invalid mock read length")?,
        );
        let Some(header_end) = request
            .windows(4)
            .position(|window| window == b"\r\n\r\n")
            .map(|position| position + 4)
        else {
            continue;
        };
        let headers = std::str::from_utf8(
            request
                .get(..header_end)
                .context("invalid mock header length")?,
        )?;
        let content_length = headers
            .lines()
            .find_map(|line| {
                line.to_ascii_lowercase()
                    .strip_prefix("content-length:")
                    .map(str::trim)
                    .and_then(|value| value.parse::<usize>().ok())
            })
            .unwrap_or_default();
        if request.len() >= header_end + content_length {
            return String::from_utf8(request).map_err(Into::into);
        }
    }
}

fn config(endpoint: &str) -> LakeFsConfig {
    LakeFsConfig {
        endpoint: endpoint.to_owned(),
        access_key: "registry".to_owned(),
        secret_key: SecretString::from("secret"),
        repository_prefix: "galadril".to_owned(),
        storage_namespace: "s3://lake/".to_owned(),
        branch: "main".to_owned(),
    }
}

fn s3_config(endpoint: &str) -> S3Config {
    S3Config {
        endpoint: endpoint.to_owned(),
        region: "us-east-1".to_owned(),
        access_key: "minio".to_owned(),
        secret_key: SecretString::from("secret"),
    }
}

fn tenant_marker(tenant_id: &str) -> String {
    let repository =
        format!("galadril-{:x}", Sha256::digest(tenant_id.as_bytes()))
            .chars()
            .take(63)
            .collect::<String>();
    json!({
        "version": TENANT_MARKER_VERSION,
        "tenant_id": tenant_id,
        "repository": repository,
    })
    .to_string()
}

fn s3_missing() -> MockResponse {
    response(
        "404 Not Found",
        "<Error><Code>NoSuchKey</Code><Message>missing</Message></Error>",
    )
}

#[tokio::test]
async fn discovery_pages_only_initialized_tenants_inside_registry_namespace()
-> Result<()> {
    let listing = "<ListBucketResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\"><IsTruncated>true</IsTruncated><NextContinuationToken>opaque-next</NextContinuationToken><CommonPrefixes><Prefix>registry/tenant_a/</Prefix></CommonPrefixes><CommonPrefixes><Prefix>registry/uninitialized/</Prefix></CommonPrefixes></ListBucketResult>";
    let (endpoint, handle) = mock_lakefs(vec![
        response("200 OK", listing),
        response("200 OK", tenant_marker("tenant_a")),
        s3_missing(),
        response("200 OK", "<ListBucketResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\"><IsTruncated>false</IsTruncated><CommonPrefixes><Prefix>registry/tenant_b/</Prefix></CommonPrefixes></ListBucketResult>"),
        response("200 OK", tenant_marker("tenant_b")),
    ]).await?;
    let mut settings = config("http://127.0.0.1:1");
    settings.storage_namespace = "s3://lake/registry/".to_owned();
    let store = LakeFsStore::new(settings, s3_config(&endpoint))?;
    let first = store.list_tenants(100, None).await?;
    assert_eq!(first.tenant_ids, ["tenant_a"]);
    assert_eq!(first.next_page_token.as_deref(), Some("opaque-next"));
    let second = store
        .list_tenants(100, first.next_page_token.as_deref())
        .await?;
    assert_eq!(second.tenant_ids, ["tenant_b"]);
    assert!(second.next_page_token.is_none());
    let requests = handle.await??;
    assert!(
        requests
            .first()
            .context("first page")?
            .contains("prefix=registry%2F")
    );
    assert!(
        requests
            .get(3)
            .context("next page")?
            .contains("continuation-token=opaque-next")
    );
    assert!(requests.iter().all(|request| request.starts_with("GET ")));
    Ok(())
}

#[tokio::test]
async fn discovery_rejects_foreign_prefixes_and_invalid_bounds() -> Result<()>
{
    let (endpoint, handle) = mock_lakefs(vec![response("200 OK", "<ListBucketResult xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\"><IsTruncated>false</IsTruncated><CommonPrefixes><Prefix>foreign/tenant_a/</Prefix></CommonPrefixes></ListBucketResult>")]).await?;
    let mut settings = config("http://127.0.0.1:1");
    settings.storage_namespace = "s3://lake/registry/".to_owned();
    let store = LakeFsStore::new(settings, s3_config(&endpoint))?;
    assert!(store.list_tenants(0, None).await.is_err());
    assert!(store.list_tenants(101, None).await.is_err());
    assert!(
        store
            .list_tenants(100, Some(&"a".repeat(4097)))
            .await
            .is_err()
    );
    assert!(store.list_tenants(100, None).await.is_err());
    assert_eq!(handle.await??.len(), 1);
    Ok(())
}

#[test]
fn repository_resolution_is_server_owned_and_non_reversible() -> Result<()> {
    let store = LakeFsStore::new(
        config("http://lakefs:8000"),
        s3_config("http://minio:9000"),
    )?;
    let repository = store.repository_for_tenant("tenant_a")?;
    assert!(repository.starts_with("galadril-"));
    assert!(!repository.contains("tenant_a"));
    assert!(store.repository_for_tenant("../tenant_b").is_err());
    assert!(valid_tenant("tenant-1"));
    assert!(!valid_tenant(""));
    assert!(!valid_tenant(&"a".repeat(65)));
    assert!(valid_segment("registry-1"));
    assert!(!valid_segment("Registry"));
    assert!(valid_revision(HEAD));
    assert!(!valid_revision("short"));
    Ok(())
}

#[test]
fn configuration_rejects_unsafe_storage_coordinates() {
    assert!(
        LakeFsStore::new(
            config("ftp://lakefs:8000"),
            s3_config("http://minio:9000")
        )
        .is_err()
    );
    assert!(
        LakeFsStore::new(
            config("http://user@lakefs:8000"),
            s3_config("http://minio:9000")
        )
        .is_err()
    );

    let mut invalid_prefix = config("http://lakefs:8000");
    invalid_prefix.repository_prefix = "Registry".to_owned();
    assert!(
        LakeFsStore::new(invalid_prefix, s3_config("http://minio:9000"))
            .is_err()
    );

    let mut invalid_branch = config("http://lakefs:8000");
    invalid_branch.branch = "feature/x".to_owned();
    assert!(
        LakeFsStore::new(invalid_branch, s3_config("http://minio:9000"))
            .is_err()
    );

    let mut invalid_namespace = config("http://lakefs:8000");
    invalid_namespace.storage_namespace = "s3://lake".to_owned();
    assert!(
        LakeFsStore::new(invalid_namespace, s3_config("http://minio:9000"))
            .is_err()
    );

    let invalid_s3 = s3_config("ftp://minio:9000");
    assert!(
        LakeFsStore::new(config("http://lakefs:8000"), invalid_s3).is_err()
    );
}

#[tokio::test]
async fn ensure_tenant_provisions_repository_and_physical_s3_marker()
-> Result<()> {
    let (endpoint, handle) = mock_lakefs(vec![
        response("404 Not Found", "{}"),
        response("201 Created", "{}"),
        branch_response(HEAD),
    ])
    .await?;
    let (s3_endpoint, s3_handle) =
        mock_lakefs(vec![s3_missing(), response("200 OK", "")]).await?;
    let store = LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;

    let snapshot = store.ensure_tenant("tenant_a").await?;

    assert_eq!(snapshot.revision_id, HEAD);
    let requests = handle.await??;
    let create = requests
        .get(1)
        .context("repository creation request missing")?;
    assert!(create.starts_with("POST /api/v1/repositories "));
    assert!(create.contains("s3://lake/tenant_a/_lakefs/"));
    assert!(create.to_ascii_lowercase().contains("authorization: basic"));
    let s3_requests = s3_handle.await??;
    assert!(
        s3_requests
            .first()
            .context("marker lookup missing")?
            .starts_with("GET /lake/tenant_a/_registry/tenant.json")
    );
    let marker_write = s3_requests.get(1).context("marker write missing")?;
    assert!(
        marker_write.starts_with("PUT /lake/tenant_a/_registry/tenant.json")
    );
    assert!(marker_write.contains("tenant_a"));
    Ok(())
}

#[tokio::test]
async fn load_reads_a_pinned_immutable_state() -> Result<()> {
    let pipeline = serde_json::to_string(&PipelineState::default())?;
    let ontology = serde_json::to_string(&OntologyState::default())?;
    let (endpoint, handle) = mock_lakefs(vec![
        response("200 OK", pipeline),
        response("200 OK", ontology),
    ])
    .await?;
    let (s3_endpoint, s3_handle) =
        mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
            .await?;
    let store = LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;

    let snapshot = store.load("tenant_a", Some(HEAD)).await?;

    assert_eq!(snapshot.revision_id, HEAD);
    let requests = handle.await??;
    assert_eq!(requests.len(), 2);
    assert!(requests.first().context("state request missing")?.contains(
        &format!("/refs/{HEAD}/objects?path=pipeline%2Fstate.json")
    ));
    assert!(
        requests
            .get(1)
            .context("ontology request missing")?
            .contains(&format!(
                "/refs/{HEAD}/objects?path=gol%2Fsources.json"
            ))
    );
    assert_eq!(s3_handle.await??.len(), 1);
    Ok(())
}

#[tokio::test]
async fn read_and_delete_fail_closed_for_unknown_tenants() -> Result<()> {
    let (s3_endpoint, s3_handle) = mock_lakefs(vec![s3_missing()]).await?;
    let store = LakeFsStore::new(
        config("http://127.0.0.1:1"),
        s3_config(&s3_endpoint),
    )?;

    assert!(store.load("tenant_a", None).await.is_err());
    assert!(store.delete_tenant("tenant_a").await.is_err());
    assert_eq!(s3_handle.await??.len(), 1);
    Ok(())
}

#[tokio::test]
async fn tenant_validation_rejects_tampered_s3_markers() -> Result<()> {
    let (s3_endpoint, s3_handle) =
        mock_lakefs(vec![response("200 OK", tenant_marker("tenant_b"))])
            .await?;
    let store = LakeFsStore::new(
        config("http://127.0.0.1:1"),
        s3_config(&s3_endpoint),
    )?;

    assert!(store.tenant_exists("tenant_a").await.is_err());
    assert_eq!(s3_handle.await??.len(), 1);
    Ok(())
}

#[tokio::test]
async fn tenant_validation_caches_one_s3_marker_lookup() -> Result<()> {
    let (s3_endpoint, s3_handle) =
        mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
            .await?;
    let store = LakeFsStore::new(
        config("http://127.0.0.1:1"),
        s3_config(&s3_endpoint),
    )?;

    assert!(store.tenant_exists("tenant_a").await?);
    assert!(store.tenant_exists("tenant_a").await?);
    assert_eq!(s3_handle.await??.len(), 1);
    Ok(())
}

#[tokio::test]
async fn gdpr_delete_removes_lakefs_repository_and_physical_s3_data()
-> Result<()> {
    let repository = format!("galadril-{:x}", Sha256::digest(b"tenant_a"))
        .chars()
        .take(63)
        .collect::<String>();
    let (endpoint, handle) =
        mock_lakefs(vec![response("204 No Content", "")]).await?;
    let listed = "<ListBucketResult><Name>lake</Name><Prefix>tenant_a/</Prefix><KeyCount>1</KeyCount><MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated><Contents><Key>tenant_a/_lakefs/data/object</Key><Size>1</Size></Contents></ListBucketResult>".to_owned();
    let empty = "<ListBucketResult><Name>lake</Name><Prefix>tenant_a/</Prefix><KeyCount>0</KeyCount><MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated></ListBucketResult>".to_owned();
    let (s3_endpoint, s3_handle) = mock_lakefs(vec![
        response("200 OK", tenant_marker("tenant_a")),
        response("200 OK", listed),
        response("200 OK", "<DeleteResult/>"),
        response("200 OK", empty),
    ])
    .await?;
    let store = LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;

    store.delete_tenant("tenant_a").await?;

    let lakefs = handle.await??;
    assert!(
        lakefs
            .first()
            .context("repository purge missing")?
            .starts_with(&format!(
                "DELETE /api/v1/repositories/{repository} "
            ))
    );
    let s3 = s3_handle.await??;
    assert!(
        s3.get(1)
            .context("object listing missing")?
            .contains("prefix=tenant_a%2F")
    );
    let object_purge = s3.get(2).context("object purge missing")?;
    assert!(object_purge.starts_with("POST /lake"));
    assert!(object_purge.contains("delete"));
    assert_eq!(s3.len(), 4);
    Ok(())
}

#[tokio::test]
async fn commit_stages_state_and_returns_the_lakefs_commit_id() -> Result<()> {
    let (endpoint, handle) = mock_lakefs(vec![
        branch_response(HEAD),
        response("201 Created", "{}"),
        response("201 Created", "{}"),
        response("201 Created", "{}"),
        response("201 Created", "{}"),
        response("201 Created", format!(r#"{{"id":"{NEXT}"}}"#)),
        branch_response(HEAD),
        response("200 OK", format!(r#"{{"reference":"{NEXT}"}}"#)),
        response("204 No Content", ""),
    ])
    .await?;
    let (s3_endpoint, s3_handle) =
        mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
            .await?;
    let store = LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;

    let revision = store
        .commit(
            "tenant_a",
            HEAD,
            &TenantState::default(),
            "author",
            "message",
        )
        .await?;

    assert_eq!(revision, NEXT);
    let requests = handle.await??;
    assert!(
        requests
            .get(2)
            .context("state upload missing")?
            .starts_with("POST /api/v1/repositories/")
    );
    assert!(
        requests
            .get(2)
            .context("pipeline upload missing")?
            .contains("path=pipeline%2Fstate.json")
    );
    assert!(
        requests
            .get(3)
            .context("ontology upload missing")?
            .contains("path=gol%2Fsources.json")
    );
    let commit = requests.get(5).context("commit request missing")?;
    assert!(
        commit.contains("/branches/registry-write-") &&
            commit.contains("/commits ")
    );
    assert!(
        requests
            .iter()
            .all(|request| !request.contains("/branches/main/objects"))
    );
    let witness = requests.get(4).context("write witness missing")?;
    assert!(witness.contains("path=_registry%2Fwrite.json"));
    let merge = requests.get(7).context("isolated merge missing")?;
    assert!(
        merge.contains(&format!("/refs/{NEXT}/merge/main")) &&
            !merge.contains("strategy")
    );
    assert!(
        requests
            .get(8)
            .context("branch cleanup missing")?
            .starts_with("DELETE ")
    );
    assert!(commit.contains(r#""tenant_digest":"galadril-"#));
    assert_eq!(s3_handle.await??.len(), 1);
    Ok(())
}

#[tokio::test]
async fn replay_reads_the_committed_head_while_branch_cleanup_is_pending()
-> Result<()> {
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let endpoint = format!("http://{}", listener.local_addr()?);
    let (s3_endpoint, s3_handle) =
        mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
            .await?;
    let store = LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?;
    let (cleanup_requested, wait_for_cleanup) = oneshot::channel();
    let (writer_cancelled, wait_for_cancellation) = oneshot::channel();

    let server = async {
        for response in [
            branch_response(HEAD),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", "{}"),
            response("201 Created", format!(r#"{{"id":"{NEXT}"}}"#)),
            branch_response(HEAD),
            response("200 OK", format!(r#"{{"reference":"{NEXT}"}}"#)),
        ] {
            let (mut request, _) = listener.accept().await?;
            read_request(&mut request).await?;
            send_response(&mut request, response).await?;
        }
        let (mut cleanup, _) = listener.accept().await?;
        assert!(read_request(&mut cleanup).await?.starts_with("DELETE "));
        cleanup_requested
            .send(())
            .map_err(|()| anyhow::anyhow!("writer ended before cleanup"))?;

        let (mut replay, _) = listener.accept().await?;
        let replay_request = read_request(&mut replay).await?;
        assert!(
            replay_request.starts_with("GET ") &&
                replay_request.contains("/branches/main ")
        );
        send_response(&mut replay, branch_response(NEXT)).await?;
        wait_for_cancellation.await?;
        drop(cleanup);
        Ok::<_, anyhow::Error>(())
    };

    let requests = async {
        let state = TenantState::default();
        {
            let write =
                store.commit("tenant_a", HEAD, &state, "author", "write");
            tokio::pin!(write);
            tokio::select! {
                result = &mut write => bail!("writer returned before cleanup: {result:?}"),
                result = wait_for_cleanup => result?,
            }

            let replay =
                store.commit("tenant_a", HEAD, &state, "author", "replay");
            let error = tokio::select! {
                result = &mut write => bail!("writer returned while cleanup waited: {result:?}"),
                result = tokio::time::timeout(Duration::from_secs(2), replay) => {
                    result.context("cleanup prevented the replay from reading the new head")?
                }
            };
            assert_eq!(
                error.err().context("stale replay committed")?.to_string(),
                "registry revision changed"
            );
        }
        writer_cancelled.send(()).map_err(|()| {
            anyhow::anyhow!("fixture closed before cancellation")
        })?;
        Ok::<_, anyhow::Error>(())
    };

    tokio::time::timeout(Duration::from_secs(8), async {
        tokio::try_join!(server, requests)
    })
    .await??;
    assert_eq!(s3_handle.await??.len(), 1);
    Ok(())
}

#[tokio::test]
async fn commit_rejects_stale_heads_and_lakefs_conflicts() -> Result<()> {
    let (stale_endpoint, stale_handle) =
        mock_lakefs(vec![branch_response(NEXT)]).await?;
    let (stale_s3, stale_s3_handle) =
        mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
            .await?;
    let stale_store =
        LakeFsStore::new(config(&stale_endpoint), s3_config(&stale_s3))?;
    assert!(
        stale_store
            .commit(
                "tenant_a",
                HEAD,
                &TenantState::default(),
                "author",
                "message"
            )
            .await
            .is_err()
    );
    assert_eq!(stale_handle.await??.len(), 1);
    assert_eq!(stale_s3_handle.await??.len(), 1);

    let (conflict_endpoint, conflict_handle) = mock_lakefs(vec![
        branch_response(HEAD),
        response("201 Created", "{}"),
        response("201 Created", "{}"),
        response("201 Created", "{}"),
        response("201 Created", "{}"),
        response("201 Created", format!(r#"{{"id":"{NEXT}"}}"#)),
        branch_response(HEAD),
        response("409 Conflict", "{}"),
        response("204 No Content", ""),
    ])
    .await?;
    let (conflict_s3, conflict_s3_handle) =
        mock_lakefs(vec![response("200 OK", tenant_marker("tenant_a"))])
            .await?;
    let conflict_store =
        LakeFsStore::new(config(&conflict_endpoint), s3_config(&conflict_s3))?;
    assert!(
        conflict_store
            .commit(
                "tenant_a",
                HEAD,
                &TenantState::default(),
                "author",
                "message"
            )
            .await
            .is_err()
    );
    assert_eq!(conflict_handle.await??.len(), 9);
    assert_eq!(conflict_s3_handle.await??.len(), 1);
    Ok(())
}

#[tokio::test]
async fn storage_errors_fail_closed() -> Result<()> {
    let store = LakeFsStore::new(
        config("http://127.0.0.1:1"),
        s3_config("http://127.0.0.1:1"),
    )?;
    assert!(store.load("../tenant", None).await.is_err());
    assert!(store.load("tenant", Some("short")).await.is_err());
    assert!(
        store
            .commit(
                "tenant",
                "short",
                &TenantState::default(),
                "author",
                "message"
            )
            .await
            .is_err()
    );
    assert!(
        store
            .commit("tenant", HEAD, &TenantState::default(), "", "message")
            .await
            .is_err()
    );
    assert!(
        store
            .commit("tenant", HEAD, &TenantState::default(), "author", "")
            .await
            .is_err()
    );

    let (endpoint, handle) =
        mock_lakefs(vec![response("500 Internal Server Error", "{}")]).await?;
    let (s3_endpoint, s3_handle) =
        mock_lakefs(vec![response("200 OK", tenant_marker("tenant"))]).await?;
    assert!(
        LakeFsStore::new(config(&endpoint), s3_config(&s3_endpoint))?
            .load("tenant", None)
            .await
            .is_err()
    );
    assert_eq!(handle.await??.len(), 1);
    assert_eq!(s3_handle.await??.len(), 1);
    Ok(())
}
