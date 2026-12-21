//! Dedicated authenticated workload channel for delivery admission.

use std::fmt::Write;
use std::io::Read;
use std::time::Duration;

use anyhow::{Context, Result, bail, ensure};
use async_trait::async_trait;
use reqwest::{Client, StatusCode, Url};
use secrecy::zeroize::Zeroizing;
use secrecy::{ExposeSecret, SecretString};
use serde::Deserialize;
use serde::de::DeserializeOwned;

use crate::domain::permits::{DeliveryPermit, IngestionPermit, PermitRequest};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct BoundPermit<B> {
    permit: DeliveryPermit,
    binding: B,
}

/// The endpoint and workload identity are supplied only by the operator.
pub struct GatewayPermits {
    endpoint: Url,
    client: Client,
    secret: SecretString,
}

fn permit_url(origin: &str) -> Result<Url> {
    let root = match origin {
        "http://127.0.0.1:8081" => Url::parse("http://127.0.0.1:8081")?,
        "http://gateway:8081" => Url::parse("http://gateway:8081")?,
        _ => bail!("Invalid ingestion Gateway URL"),
    };
    Ok(root.join("internal/ingestion/permit")?)
}

fn workload_secret(reader: impl Read) -> Result<SecretString> {
    let mut bytes = Zeroizing::new(Vec::with_capacity(33));
    reader.take(33).read_to_end(&mut bytes)?;
    ensure!(bytes.len() == 32, "Invalid ingestion workload identity");
    let mut encoded = String::with_capacity(64);
    for byte in bytes.iter() {
        write!(&mut encoded, "{byte:02x}")?;
    }
    Ok(SecretString::from(encoded))
}

fn mounted_identity() -> Result<SecretString> {
    const KEY_FILE: &str = "/run/ingestion-secrets/intake-key";
    ensure!(
        std::env::var("GALADRIL_INGESTION_KEY_FILE")? == KEY_FILE,
        "Invalid ingestion credential mount"
    );
    workload_secret(std::fs::File::open(KEY_FILE)?)
}

impl GatewayPermits {
    /// Read the dedicated binary key before consuming any notifications.
    ///
    /// # Errors
    /// Rejects missing credentials, ambiguous URLs and client setup failures.
    pub fn from_environment() -> Result<Self> {
        Ok(Self {
            endpoint: permit_url(&std::env::var(
                "GALADRIL_INGESTION_GATEWAY_URL",
            )?)?,
            secret: mounted_identity()?,
            client: Client::builder()
                .no_proxy()
                .redirect(reqwest::redirect::Policy::none())
                .retry(reqwest::retry::never())
                .connect_timeout(Duration::from_secs(3))
                .timeout(Duration::from_secs(15))
                .build()?,
        })
    }
}

#[async_trait]
impl IngestionPermit for GatewayPermits {
    async fn authorize(
        &self,
        request: &PermitRequest<'_>,
    ) -> Result<Option<DeliveryPermit>> {
        self.request(request, false).await
    }
}

impl GatewayPermits {
    /// Request the journal projection alongside the grant. Callers must
    /// validate the returned binding against the tenant and original read.
    ///
    /// # Errors
    /// Rejects unavailable admission, invalid projections and legacy grants.
    pub async fn authorize_bound<B: DeserializeOwned>(
        &self,
        request: &PermitRequest<'_>,
    ) -> Result<Option<(DeliveryPermit, B)>> {
        let reply: Option<BoundPermit<B>> =
            self.request(request, true).await?;
        Ok(reply.map(|reply| (reply.permit, reply.binding)))
    }

    async fn request<T: DeserializeOwned>(
        &self,
        request: &PermitRequest<'_>,
        project: bool,
    ) -> Result<Option<T>> {
        // An S3 copy can notify us before Gateway commits its audit record.
        // Retry only explicit conflicts with the same attempt, never an
        // ambiguous failure after a possibly successful journal write.
        // An interrupted promotion or reader holds a 120-second lease.
        let mut delays = [
            100, 250, 500, 1000, 2000, 4000, 8000, 16000, 32000, 32000, 32000,
        ]
        .into_iter();
        let mut response = loop {
            let mut post = self
                .client
                .post(self.endpoint.clone())
                .bearer_auth(self.secret.expose_secret())
                .json(request);
            if project {
                post = post.header("x-galadril-ingestion-contract", "2");
            }
            let response = post.send().await.map_err(|_| {
                anyhow::anyhow!("Ingestion admission unavailable")
            })?;
            match response.status() {
                StatusCode::NO_CONTENT => return Ok(None),
                StatusCode::OK => break response,
                StatusCode::CONFLICT => {
                    drop(response);
                    let delay =
                        delays.next().context("Ingestion admission busy")?;
                    tokio::time::sleep(Duration::from_millis(delay)).await;
                },
                _ => bail!("Ingestion admission unavailable"),
            }
        };
        let mut data = Zeroizing::new(Vec::new());
        while let Some(chunk) = response
            .chunk()
            .await
            .context("Incomplete ingestion permit")?
        {
            ensure!(
                data.len() + chunk.len() <= 8192,
                "Oversized ingestion permit"
            );
            data.extend_from_slice(&chunk);
        }
        Ok(Some(serde_json::from_slice(&data).map_err(|_| {
            anyhow::anyhow!("Invalid ingestion permit")
        })?))
    }
}

#[cfg(test)]
mod tests {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    use super::*;
    use crate::domain::permits::PermitPhase;

    #[test]
    fn requires_a_complete_identity_and_approved_url() -> Result<()> {
        for size in [0, 31, 33, 4096] {
            assert!(workload_secret(vec![0xab; size].as_slice()).is_err());
        }
        let secret = workload_secret([0xab; 32].as_slice())?;
        assert_eq!(secret.expose_secret(), "ab".repeat(32));
        for host in ["gateway", "127.0.0.1"] {
            let url = format!("http://{host}:8081");
            let endpoint = permit_url(&url)?;
            assert_eq!(endpoint.path(), "/internal/ingestion/permit");
            for suffix in ["/", "@foreign", "?redirect=evil", "#fragment"] {
                assert!(permit_url(&format!("{url}{suffix}")).is_err());
            }
        }
        Ok(())
    }

    #[test]
    fn bound_client_cannot_accept_a_legacy_or_partial_grant() {
        let permit = serde_json::json!({
            "pipeline_id":"pipeline",
            "revision_id":"r7",
            "source_id":"input",
            "gol_admission":"renewed"
        });
        for value in [
            permit.clone(),
            serde_json::json!({"permit": permit}),
            serde_json::json!({"permit": permit, "binding": null}),
        ] {
            assert!(
                serde_json::from_value::<BoundPermit<String>>(value).is_err()
            );
        }
    }

    #[tokio::test]
    async fn private_channel_preserves_evidence_and_never_treats_an_outage_as_denial()
    -> Result<()> {
        for (status, body, projected) in [
            (
                "200 OK",
                r#"{"pipeline_id":"pipeline","revision_id":"r7","source_id":"input","gol_admission":"renewed"}"#,
                false,
            ),
            (
                "200 OK",
                r#"{"permit":{"pipeline_id":"pipeline","revision_id":"r7","source_id":"input","gol_admission":"renewed"},"binding":"projection"}"#,
                true,
            ),
            ("204 No Content", "", false),
            ("204 No Content", "", true),
            ("409 Conflict", "", false),
            ("503 Service Unavailable", "", false),
            ("200 OK", "{}", false),
            ("200 OK", "{}", true),
        ] {
            let socket = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
            let endpoint = Url::parse(&format!(
                "http://{}/internal/ingestion/permit",
                socket.local_addr()?
            ))?;
            let service = GatewayPermits {
                endpoint,
                client: Client::builder()
                    .no_proxy()
                    .timeout(Duration::from_secs(3))
                    .build()?,
                secret: SecretString::from("fixture"),
            };
            let server = tokio::spawn(async move {
                if status == "200 OK" && body != "{}" {
                    let (mut client, _) = socket.accept().await?;
                    let mut data = Vec::new();
                    let mut bytes = [0; 512];
                    while data.last() != Some(&b'}') {
                        let count = client.read(&mut bytes).await?;
                        ensure!(count > 0 && data.len() < 8192);
                        data.extend_from_slice(
                            bytes.get(..count).context("read size")?,
                        );
                    }
                    client.write_all(b"HTTP/1.1 409 Conflict\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").await?;
                }
                let (mut client, _) = tokio::time::timeout(
                    Duration::from_secs(3),
                    socket.accept(),
                )
                .await??;
                let mut data = Vec::new();
                let mut bytes = [0; 512];
                while data.last() != Some(&b'}') {
                    let count = client.read(&mut bytes).await?;
                    ensure!(count > 0 && data.len() < 8192);
                    data.extend_from_slice(
                        bytes.get(..count).context("read size")?,
                    );
                }
                let (headers, payload) = std::str::from_utf8(&data)?
                    .split_once("\r\n\r\n")
                    .context("headers")?;
                assert!(
                    headers.starts_with(
                        "POST /internal/ingestion/permit HTTP/1.1"
                    )
                );
                assert!(headers.lines().any(|line| {
                    line.eq_ignore_ascii_case("authorization: Bearer fixture")
                }));
                assert_eq!(
                    headers.lines().any(|line| {
                        line.eq_ignore_ascii_case(
                            "x-galadril-ingestion-contract: 2",
                        )
                    }),
                    projected
                );
                let evidence: serde_json::Value =
                    serde_json::from_str(payload)?;
                assert_eq!(
                    evidence.get("etag"),
                    Some(&serde_json::json!("\"etag\""))
                );
                assert_eq!(
                    evidence.get("phase"),
                    Some(&serde_json::json!("read"))
                );
                assert_eq!(
                    evidence.get("issuer"),
                    Some(&serde_json::json!("fixture-issuer"))
                );
                assert_eq!(
                    evidence.get("viewers"),
                    Some(&serde_json::json!(["user:bob"]))
                );
                let response = format!(
                    "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                    body.len()
                );
                client.write_all(response.as_bytes()).await?;
                Ok::<_, anyhow::Error>(())
            });
            let request = PermitRequest {
                tenant: "tenant",
                object_key: "tenant/raw/g/item",
                etag: "\"etag\"",
                size: 4,
                media_type: "text/plain",
                owner: "alice",
                issuer: "fixture-issuer",
                viewers: &["user:bob".to_owned()],
                delegation_id: "delegation",
                gol_admission: "initial",
                sha256: &"a".repeat(64),
                attempt_id: uuid::Uuid::new_v4().to_string(),
                phase: PermitPhase::Read,
            };
            let result = if projected {
                service.authorize_bound::<String>(&request).await.map(
                    |reply| {
                        reply.map(|(permit, binding)| {
                            assert_eq!(binding, "projection");
                            permit
                        })
                    },
                )
            } else {
                service.authorize(&request).await
            };
            server.await??;
            match (status, body) {
                ("200 OK", "{}") => assert!(result.is_err()),
                ("200 OK", _) => assert_eq!(
                    result?.context("missing permit")?.gol_admission,
                    "renewed"
                ),
                ("204 No Content", _) => assert!(result?.is_none()),
                _ => assert!(result.is_err()),
            }
        }
        Ok(())
    }
}
