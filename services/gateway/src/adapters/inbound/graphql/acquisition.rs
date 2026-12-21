//! Private acquisition control channel. The signed request binds raw bytes to
//! a worker, replica and single-use nonce. Responses bind to that exact proof.
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use axum::Extension;
use axum::body::Bytes;
use axum::http::{HeaderMap, StatusCode, Uri, header};
use axum::response::{IntoResponse, Response};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use ring::hmac;
use sha2::{Digest as _, Sha256};

use super::server::GatewayServices;
use crate::application::usecases::source_worker::{Acquisition, Receipt};

pub(super) const POLL: &str = "/internal/acquisition/poll";
pub(super) const FINISH: &str = "/internal/acquisition/finish";
const VERSION: &str = "galadril.acquisition.v1";
const WORKER: &str = "x-acquisition-worker";
const REPLICA: &str = "x-acquisition-replica";
const NONCE: &str = "x-acquisition-nonce";
const TIME: &str = "x-acquisition-time";
const DETAILS: &str = "x-acquisition-receipt";
const PROOF: &str = "x-acquisition-proof";

fn field<'a>(headers: &'a HeaderMap, name: &'static str) -> Option<&'a str> {
    let mut values = headers.get_all(name).iter();
    let value = values.next()?.to_str().ok()?;
    values.next().is_none().then_some(value)
}

fn slug(value: &str) -> bool {
    value.len() <= 63 &&
        value.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        value.bytes().all(|c| {
            c.is_ascii_lowercase() ||
                c.is_ascii_digit() ||
                matches!(c, b'_' | b'-')
        })
}

fn decode(value: &str) -> Option<[u8; 32]> {
    if value.len() != 64 ||
        value
            .bytes()
            .any(|c| !matches!(c, b'0'..=b'9' | b'a'..=b'f'))
    {
        return None;
    }
    let mut bytes = [0; 32];
    for (out, pair) in
        bytes.iter_mut().zip(value.as_bytes().as_chunks::<2>().0)
    {
        *out = u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok()?;
    }
    Some(bytes)
}

struct Request<'a> {
    worker: &'a str,
    replica: &'a str,
    nonce: &'a str,
    timestamp: u64,
    details: &'a str,
    proof: &'a str,
    key: hmac::Key,
}

impl<'a> Request<'a> {
    fn verify(
        headers: &'a HeaderMap,
        path: &str,
        body: &[u8],
        secret: &[u8; 32],
        now: u64,
    ) -> Option<Self> {
        if headers.keys().any(|name| {
            name.as_str().starts_with("x-acquisition-") &&
                !matches!(
                    name.as_str(),
                    WORKER | REPLICA | NONCE | TIME | DETAILS | PROOF
                )
        }) || headers.contains_key(header::CONTENT_ENCODING)
        {
            return None;
        }
        let worker = field(headers, WORKER)?;
        let replica = field(headers, REPLICA)?;
        let nonce = field(headers, NONCE)?;
        let details = field(headers, DETAILS)?;
        let time = field(headers, TIME)?;
        let timestamp = time.parse::<u64>().ok()?;
        let proof = field(headers, PROOF)?;
        if !slug(worker) ||
            !slug(replica) ||
            decode(nonce).is_none() ||
            timestamp.abs_diff(now) > 30 ||
            timestamp.to_string() != time ||
            details.len() > 1024 ||
            details.is_empty()
        {
            return None;
        }
        let hash = Sha256::digest(body);
        let canonical = format!(
            "{VERSION}\nPOST\n{path}\n{worker}\n{replica}\n{time}\n{nonce}\n{details}\n{hash:x}"
        );
        let key = hmac::Key::new(hmac::HMAC_SHA256, secret);
        hmac::verify(&key, canonical.as_bytes(), &decode(proof)?).ok()?;
        Some(Self {
            worker,
            replica,
            nonce,
            timestamp,
            details,
            proof,
            key,
        })
    }

    fn response(&self, bytes: Vec<u8>) -> Response {
        use std::fmt::Write as _;

        let hash = Sha256::digest(&bytes);
        let message = format!("{VERSION}\n200\n{}\n{hash:x}", self.proof);
        let signature = hmac::sign(&self.key, message.as_bytes());
        let mut tag = String::with_capacity(64);
        for byte in signature.as_ref() {
            if write!(tag, "{byte:02x}").is_err() {
                return StatusCode::INTERNAL_SERVER_ERROR.into_response();
            }
        }
        (
            [
                (header::CACHE_CONTROL.as_str(), "private, no-store"),
                (PROOF, tag.as_str()),
            ],
            bytes,
        )
            .into_response()
    }

    fn receipt(&self, body: &[u8]) -> Option<Receipt> {
        let json = URL_SAFE_NO_PAD.decode(self.details).ok()?;
        // Serde structs also accept positional arrays. Require an object
        // with explicit nullable identity, then parse the original bytes
        // with the typed visitor so duplicate keys cannot collapse.
        serde_json::from_slice::<serde_json::Value>(&json)
            .ok()?
            .get("identity")?;
        let receipt: Receipt = serde_json::from_slice(&json).ok()?;
        if !slug(&receipt.id) ||
            receipt.version == 0 ||
            decode(&receipt.token).is_none() ||
            !matches!(
                receipt.outcome.as_str(),
                "success" | "retry" | "rejected" | "error" | "absent"
            )
        {
            return None;
        }
        match &receipt.identity {
            None if body.is_empty() => Some(receipt),
            Some(value)
                if !body.is_empty() &&
                    receipt.outcome == "success" &&
                    decode(value).is_some() =>
            {
                Some(receipt)
            },
            _ => None,
        }
    }
}

async fn authenticate<'a>(
    acquisition: &Acquisition,
    uri: &Uri,
    path: &str,
    headers: &'a HeaderMap,
    body: &[u8],
) -> Option<Request<'a>> {
    if uri.path() != path || uri.query().is_some() {
        return None;
    }
    let clock = || SystemTime::now().duration_since(UNIX_EPOCH).ok();
    let secret = acquisition.key(field(headers, WORKER)?)?;
    let request =
        Request::verify(headers, path, body, secret, clock()?.as_secs())?;
    acquisition
        .reserve_nonce(request.worker, request.nonce)
        .await
        .ok()?;
    (request.timestamp.abs_diff(clock()?.as_secs()) <= 30).then_some(request)
}

pub(super) async fn poll(
    Extension(services): Extension<Arc<GatewayServices>>,
    uri: Uri,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let acquisition = &services.acquisition;
    let Some(request) =
        authenticate(acquisition, &uri, POLL, &headers, &body).await
    else {
        return StatusCode::UNAUTHORIZED.into_response();
    };
    if request.details != "-" || !body.is_empty() {
        return StatusCode::BAD_REQUEST.into_response();
    }
    let Ok(jobs) = acquisition.poll(request.worker, request.replica).await
    else {
        return StatusCode::SERVICE_UNAVAILABLE.into_response();
    };
    match serde_json::to_vec(&jobs) {
        Ok(bytes) if bytes.len() <= 65_536 => request.response(bytes),
        _ => StatusCode::INTERNAL_SERVER_ERROR.into_response(),
    }
}

pub(super) async fn finish(
    Extension(services): Extension<Arc<GatewayServices>>,
    uri: Uri,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let acquisition = &services.acquisition;
    let Some(request) =
        authenticate(acquisition, &uri, FINISH, &headers, &body).await
    else {
        return StatusCode::UNAUTHORIZED.into_response();
    };
    let Some(receipt) = request.receipt(&body) else {
        return StatusCode::BAD_REQUEST.into_response();
    };
    match acquisition
        .finish(request.worker, request.replica, receipt, body.to_vec())
        .await
    {
        Ok(()) => request.response(Vec::new()),
        Err(_) => StatusCode::SERVICE_UNAVAILABLE.into_response(),
    }
}

#[cfg(test)]
mod tests {
    use anyhow::Result;

    use super::*;

    fn fixture() -> Result<HeaderMap> {
        let mut headers = HeaderMap::new();
        for (name, value) in [
            (WORKER, "worker"),
            (REPLICA, "replica"),
            (TIME, "1700000000"),
            (NONCE, &"0".repeat(64)),
            (DETAILS, "-"),
            (
                PROOF,
                "3a941bcb11cf68f227fbd733c3b074183e1e2c649ed10214f59d2a90f7115c0a",
            ),
        ] {
            headers.insert(name, value.parse()?);
        }
        Ok(headers)
    }

    #[test]
    fn java_finish_fixture_binds_raw_observation_and_receipt() -> Result<()> {
        let token = "0123456789abcdef".repeat(4);
        let key = decode(&token)
            .ok_or_else(|| anyhow::anyhow!("invalid test key"))?;
        let details = format!(
            r#"{{"id":"source","version":1,"token":"{token}","outcome":"success","identity":"{token}"}}"#
        );
        let mut headers = fixture()?;
        headers.insert(DETAILS, URL_SAFE_NO_PAD.encode(&details).parse()?);
        headers.insert(
            PROOF,
            "a27bdf45be2d38cc28e6076f729147ef403494bd2368a8c5a47b2ed1ea11bb09"
                .parse()?,
        );
        let body = [1, 2];
        let request =
            Request::verify(&headers, FINISH, &body, &key, 1_700_000_000)
                .ok_or_else(|| anyhow::anyhow!("valid finish refused"))?;
        assert!(request.receipt(&body).is_some());
        assert!(request.receipt(b"").is_none());
        assert!(
            Request::verify(&headers, FINISH, &[2, 1], &key, 1_700_000_000)
                .is_none()
        );
        for malformed in [
            details.replace("success", "error"),
            details.replace("success", "unknown"),
            details.replace("\"id\":", "\"id\":\"other\",\"id\":"),
            details.replace("\"id\":", "\"extra\":1,\"id\":"),
            details.replace(&format!(",\"identity\":\"{token}\""), ""),
            format!(r#"["source",1,"{token}","success","{token}"]"#),
        ] {
            let encoded = URL_SAFE_NO_PAD.encode(malformed);
            let invalid = Request {
                details: &encoded,
                key: hmac::Key::new(hmac::HMAC_SHA256, &key),
                ..request
            };
            assert!(invalid.receipt(&body).is_none());
            assert!(invalid.receipt(b"").is_none());
        }
        Ok(())
    }

    #[test]
    fn java_poll_fixture_binds_every_field_and_response() -> Result<()> {
        let headers = fixture()?;
        let key = decode(&"0123456789abcdef".repeat(4))
            .ok_or_else(|| anyhow::anyhow!("invalid test key"))?;
        let check = |h: &HeaderMap, path: &str, body: &[u8]| {
            Request::verify(h, path, body, &key, 1_700_000_000)
                .map(|r| r.response(b"[]".to_vec()))
        };
        let response = check(&headers, POLL, b"")
            .ok_or_else(|| anyhow::anyhow!("valid poll refused"))?;
        assert_eq!(
            response.headers().get(PROOF).and_then(|v| v.to_str().ok()),
            Some(
                "f95539a270c4116f1597ea2b40cf1ba95e62c3fef9c775e6e31ea166414fa768"
            )
        );
        assert!(check(&headers, FINISH, b"").is_none());
        assert!(check(&headers, POLL, b"x").is_none());
        for name in [WORKER, REPLICA, TIME, NONCE, DETAILS, PROOF] {
            let mut altered = headers.clone();
            altered.append(name, "x".parse()?);
            assert!(check(&altered, POLL, b"").is_none());
            altered.remove(name);
            assert!(check(&altered, POLL, b"").is_none());
            altered.insert(name, "other".parse()?);
            assert!(check(&altered, POLL, b"").is_none());
        }
        let mut extra = headers.clone();
        extra.insert("x-acquisition-other", "x".parse()?);
        assert!(check(&extra, POLL, b"").is_none());
        for now in [1_699_999_969, 1_700_000_031] {
            assert!(Request::verify(&headers, POLL, b"", &key, now).is_none());
        }
        Ok(())
    }
}
