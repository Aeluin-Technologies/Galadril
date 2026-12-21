//! Decode notifications before the binding exposes individual slots.

use anyhow::{Context, Result, anyhow};
use chrono::Utc;
use galadril_registry::adapters::lakefs::is_scope_marker;
use serde::Deserialize;

use crate::domain::models::FileEvent;

/// MinIO/S3 notification.
///
/// [Reference](https://min.io/docs/minio/linux/administration/monitoring/bucket-notifications.html)
#[derive(Debug, Deserialize)]
#[serde(rename_all = "PascalCase")]
struct S3EventNotification {
    /// Array of cloud events.
    records: Vec<S3EventRecord>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct S3EventRecord {
    /// Event verb.
    event_name: String,
    /// Object-store event timestamp retained across Kafka replay.
    #[serde(default)]
    event_time: Option<chrono::DateTime<Utc>>,
    /// Nested target entity.
    s3: S3Entity,
}

#[derive(Debug, Deserialize)]
struct S3Entity {
    bucket: S3Bucket,
    object: S3Object,
}

#[derive(Debug, Deserialize)]
struct S3Bucket {
    name: String,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct S3Object {
    /// Storage key path.
    key: String,
    #[serde(default)]
    size: Option<i64>,
    #[serde(default)]
    e_tag: String,
    #[serde(default)]
    content_type: String,
}

/// Decode and filter one notification, retaining per-object path errors.
///
/// # Errors
///
/// Malformed envelopes fail before any candidate is returned. Each invalid
/// object path occupies its own slot so later siblings are still attempted.
pub fn decode_notification(
    payload: &[u8],
) -> Result<impl Iterator<Item = Result<FileEvent>> + use<>> {
    let notification: S3EventNotification = serde_json::from_slice(payload)
        .context("Failed to deserialize S3 event notification")?;
    Ok(notification.records.into_iter().filter_map(|record| {
        if !record.event_name.starts_with("s3:ObjectCreated") {
            return None;
        }

        let bucket = record.s3.bucket.name;
        let key = urlencoding::decode(&record.s3.object.key)
            .map(|decoded| decoded.into_owned())
            .unwrap_or_else(|_| record.s3.object.key.clone());

        // The shared bucket also emits control-plane writes that cannot
        // carry an ingestion delegation.
        if is_scope_marker(&key) ||
            key.split('/').any(|part| part == "_lakefs")
        {
            tracing::debug!(
                event.name = "storage.internal_notification.skipped"
            );
            return None;
        }

        let path_buf = std::path::Path::new(&key);
        if path_buf.components().any(|c| {
            matches!(
                c,
                std::path::Component::ParentDir |
                    std::path::Component::RootDir
            )
        }) {
            return Some(Err(anyhow!("Invalid storage notification path")));
        }

        tracing::info!(
            event.name = "storage.object.detected",
            "new object detected from notification"
        );
        Some(Ok(FileEvent {
            bucket,
            key,
            size: record.s3.object.size.unwrap_or(0),
            e_tag: record.s3.object.e_tag,
            content_type: record.s3.object.content_type,
            event_name: record.event_name,
            received_at: record.event_time.unwrap_or_else(Utc::now),
        }))
    }))
}

#[cfg(test)]
mod notification_tests {
    use anyhow::Result;
    use serde_json::json;

    use super::decode_notification;

    #[test]
    fn replay_keeps_creation_time_and_only_skips_exact_markers() -> Result<()>
    {
        let record = |verb: &str, key: &str| {
            json!({
                "eventName": verb, "eventTime": "2026-08-18T12:34:56Z",
                "s3": {"bucket": {"name": "lake"}, "object": {
                    "key": key, "eTag": "abc", "contentType": "text/csv"
                }}
            })
        };
        let put = "s3:ObjectCreated:Put";
        let payload = json!({"Records": [
            record("s3:ObjectRemoved:Delete", "uploads%2Fdata.csv"),
            record(put, ".platform-models%2F_registry%2Ftenant.json"),
            record(put, "tenant%2F_registry%2Ftenant.json"),
            record(put, "uploads%2Fdata.csv"),
            record(put, ".other/_registry/tenant.json"),
            record(put, ".platform-models/_registry/tenant.json.bak"),
            record(put, "tenant/raw/_registry/tenant.json"),
        ]});
        let mut events = decode_notification(&serde_json::to_vec(&payload)?)?;
        for key in [
            "uploads/data.csv",
            ".other/_registry/tenant.json",
            ".platform-models/_registry/tenant.json.bak",
            "tenant/raw/_registry/tenant.json",
        ] {
            let Some(Ok(event)) = events.next() else {
                anyhow::bail!("missing creation")
            };
            assert_eq!(event.event_name, put);
            assert_eq!(event.key, key);
            assert_eq!(event.bucket, "lake");
            assert_eq!(event.e_tag, "abc");
            assert_eq!(event.content_type, "text/csv");
            assert_eq!(
                event.received_at.to_rfc3339(),
                "2026-08-18T12:34:56+00:00"
            );
        }
        assert!(events.next().is_none());
        Ok(())
    }

    #[test]
    fn validates_whole_envelope_and_keeps_failed_siblings() -> Result<()> {
        let record = |key: &str| {
            json!({
                "eventName": "s3:ObjectCreated:Copy",
                "s3": {"bucket": {"name": "lake"}, "object": {"key": key}}
            })
        };
        let invalid = json!({"Records": [record("a/raw/b"), {}]});
        assert!(decode_notification(&serde_json::to_vec(&invalid)?).is_err());
        let payload = json!({"Records": [
            record("a/_lakefs/staged"),
            record("a/%2E%2E/b"),
            record("a/raw/a+b%2520"),
        ]});
        let mut events = decode_notification(&serde_json::to_vec(&payload)?)?;
        assert!(matches!(events.next(), Some(Err(_))));
        let Some(Ok(event)) = events.next() else {
            anyhow::bail!("missing valid sibling")
        };
        assert_eq!(event.key, "a/raw/a+b%20");
        assert!(events.next().is_none());
        Ok(())
    }
}
