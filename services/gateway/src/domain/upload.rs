//! Immutable declarations and admission state for quarantined objects.

use std::collections::BTreeMap;

use anyhow::{Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use uuid::Uuid;

pub const MAX_UPLOAD_BYTES: i64 = 32 * 1024 * 1024;

/// Content and destination declared before any direct PUT capability is
/// issued.
#[derive(Clone, Debug, Serialize, Deserialize, Eq, PartialEq)]
#[serde(deny_unknown_fields, rename_all = "camelCase")]
pub struct Declaration {
    pub name: String,
    pub mime: String,
    pub size: i64,
    pub checksum: String,
    pub idempotency_key: String,
    pub pipeline_id: Option<String>,
    pub revision_id: Option<String>,
    pub source_id: Option<String>,
    #[serde(default)]
    pub metadata: BTreeMap<String, String>,
}

impl Declaration {
    /// Reject ambiguous hashes, oversize reservations, and incomplete routes.
    ///
    /// # Errors
    ///
    /// Returns an error if the requested file has no bounded identity.
    pub fn validate(&self) -> Result<()> {
        ensure!(
            (1..=MAX_UPLOAD_BYTES).contains(&self.size),
            "Invalid upload size"
        );
        ensure!(
            self.checksum.len() == 44 &&
                STANDARD
                    .decode(&self.checksum)
                    .is_ok_and(|bytes| bytes.len() == 32),
            "Invalid upload checksum"
        );
        ensure!(
            self.idempotency_key.len() == 36 &&
                Uuid::parse_str(&self.idempotency_key).is_ok_and(|id| id
                    .to_string() ==
                    self.idempotency_key &&
                    !id.is_nil()),
            "Invalid idempotency key"
        );
        ensure!(
            self.mime.len() <= 128 &&
                self.mime.split_once('/').is_some_and(|(kind, subtype)| {
                    !kind.is_empty() &&
                        !subtype.is_empty() &&
                        !subtype.contains('/')
                }) &&
                self.mime.bytes().all(|c| c.is_ascii_lowercase() ||
                    c.is_ascii_digit() ||
                    b"/.+-_".contains(&c)),
            "Invalid upload MIME type"
        );
        let pins = [&self.pipeline_id, &self.revision_id, &self.source_id];
        ensure!(
            pins.iter().all(|v| v.is_none()) ||
                pins.iter().all(|v| v.as_deref().is_some_and(|s| !s
                    .trim()
                    .is_empty() &&
                    s.len() <= 256 &&
                    !s.chars().any(char::is_control))),
            "Invalid ingestion route"
        );
        ensure!(
            self.metadata.len() <= 32 &&
                self.metadata.iter().all(|(k, v)| !k.is_empty() &&
                    k.len() <= 128 &&
                    k.bytes()
                        .all(|c| c.is_ascii_alphanumeric() ||
                            b"._-".contains(&c)) &&
                    !v.trim().is_empty() &&
                    v.len() <= 1024 &&
                    !v.chars().any(char::is_control)),
            "Invalid ingestion metadata"
        );
        Ok(())
    }

    /// Converts the same SHA-256 to the lowercase hexadecimal Intake encoding.
    ///
    /// # Errors
    ///
    /// Rejects invalid base64 and digests that are not 32 bytes.
    pub fn digest_hex(&self) -> Result<String> {
        checksum_hex(&self.checksum)
    }

    #[cfg(test)]
    pub(crate) fn fixture(name: &str) -> Self {
        Self {
            name: name.into(),
            mime: "text/plain".into(),
            size: 5,
            checksum: STANDARD.encode(Sha256::digest(b"hello")),
            idempotency_key: Uuid::new_v4().to_string(),
            pipeline_id: None,
            revision_id: None,
            source_id: None,
            metadata: BTreeMap::new(),
        }
    }
}

/// Snapshot of the effective published destination and policy identity.
#[derive(Clone, Debug, Serialize, Deserialize, Eq, PartialEq)]
pub struct Route {
    pub ontology_id: String,
    pub symbol_key: String,
    pub generation: String,
    pub source_revision: String,
    /// Producer identity, never inferred from a downstream processing step.
    pub capability_id: Option<String>,
    pub capability_version: Option<String>,
    pub pipeline_id: String,
    pub revision_id: String,
    pub source_id: String,
    /// First consuming block bound at publication.
    #[serde(default)]
    pub block_id: String,
    pub fingerprint: String,
    pub attach_only: bool,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, Eq, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Reserved,
    Verifying,
    Promoting,
    Admitted,
    Publishing,
    Published,
    Rejected,
    Cancelled,
}

/// A single-owner ticket; a destination copy alone never authorizes ingestion.
#[derive(Clone, Serialize, Deserialize)]
pub struct Session {
    pub tenant: String,
    pub owner: String,
    pub group: String,
    pub context_hash: Vec<u8>,
    pub staging: String,
    pub object: String,
    pub file: Declaration,
    pub route: Route,
    pub generation: i64,
    pub state: State,
    pub lease_until: i64,
    pub attempt: String,
    pub expires: i64,
    pub delegation: String,
    pub staging_etag: String,
    pub object_etag: String,
    pub admission_hash: Vec<u8>,
    /// Fingerprint of the separate, workload-only locator issued on read.
    #[serde(default)]
    pub delivery_hash: Vec<u8>,
    pub issuer: String,
    pub extension: bool,
    pub reason: Option<String>,
}

impl Session {
    /// The effect target is independently pinned by the live resolver. The
    /// storage declarations must come from the same source publication.
    pub(crate) fn accepts_attachment(&self, attachment: &Self) -> bool {
        let source = &self.route;
        let secondary = &attachment.route;
        matches!(self.state, State::Publishing | State::Published) &&
            attachment.state == State::Admitted &&
            !source.attach_only &&
            secondary.attach_only &&
            self.object != attachment.object &&
            self.tenant == attachment.tenant &&
            self.owner == attachment.owner &&
            self.group == attachment.group &&
            self.issuer == attachment.issuer &&
            self.context_hash == attachment.context_hash &&
            self.extension == attachment.extension &&
            source.pipeline_id == secondary.pipeline_id &&
            source.revision_id == secondary.revision_id &&
            source.source_id == secondary.source_id &&
            source.block_id == secondary.block_id &&
            source.ontology_id == secondary.ontology_id &&
            source.generation == secondary.generation &&
            source.source_revision == secondary.source_revision &&
            source.capability_id == secondary.capability_id &&
            source.capability_version == secondary.capability_version
    }

    /// Verifies that retries do not silently change a published contract.
    pub fn same_request(&self, other: &Self) -> bool {
        self.tenant == other.tenant &&
            self.owner == other.owner &&
            self.group == other.group &&
            self.context_hash == other.context_hash &&
            self.issuer == other.issuer &&
            self.extension == other.extension &&
            self.file == other.file &&
            self.route == other.route
    }

    /// Fence completion and claim only the effects of a timed-out copy.
    ///
    /// # Errors
    ///
    /// Never reclaims an active lease, a live upload or an admitted object.
    pub fn close_expired(&mut self, now: i64) -> Result<()> {
        ensure!(
            self.expires <= now &&
                self.lease_until <= now &&
                (self.state == State::Promoting || self.pending_cleanup()),
            "Ineligible promotion cleanup"
        );
        self.state = State::Rejected;
        self.reason = Some("expired_pending".into());
        self.lease_until = now.saturating_add(120_000);
        Ok(())
    }

    /// Cancellation must never supersede a cleanup fence or a delivery
    /// outcome.
    pub fn cancellable(&self) -> bool {
        matches!(
            self.state,
            State::Reserved | State::Verifying | State::Cancelled
        ) || (self.state == State::Rejected &&
            self.reason.as_deref() == Some("inspection_failed"))
    }

    /// Reject a deterministic record error before the first publication.
    ///
    /// # Errors
    /// Requires the active read reservation for the exact delivery attempt.
    pub fn reject_records(&mut self, attempt: &str, now: i64) -> Result<()> {
        ensure!(
            self.state == State::Admitted &&
                !attempt.is_empty() &&
                self.attempt == attempt &&
                self.lease_until > now,
            "Stale ingestion reader"
        );
        self.state = State::Rejected;
        self.reason = Some("invalid_records".into());
        self.lease_until = 0;
        Ok(())
    }

    pub fn pending_cleanup(&self) -> bool {
        self.state == State::Rejected &&
            self.reason.as_deref() == Some("expired_pending")
    }

    pub fn permits(&self, attempt: &str, now: i64) -> bool {
        matches!(self.state, State::Admitted | State::Publishing) &&
            (self.attempt.is_empty() ||
                self.attempt == attempt ||
                self.lease_until <= now)
    }

    /// Bind one read attempt before returning a live worker capability.
    ///
    /// # Errors
    ///
    /// Rejects competing reads while the previous delivery is in flight.
    pub fn reserve_reader(&mut self, attempt: &str, now: i64) -> Result<()> {
        ensure!(
            !attempt.is_empty() && self.permits(attempt, now),
            "Upload read unavailable"
        );
        self.state = State::Admitted;
        self.attempt = attempt.to_owned();
        self.lease_until = now.saturating_add(120_000);
        Ok(())
    }

    /// Acquires or renews one exclusive publishing lease.
    ///
    /// # Errors
    ///
    /// Rejects competing consumers and non-admitted files.
    pub fn claim(&mut self, attempt: &str, now: i64) -> Result<()> {
        ensure!(
            self.permits(attempt, now) &&
                !attempt.is_empty() &&
                self.attempt == attempt &&
                self.lease_until > now,
            "Upload publication unavailable"
        );
        self.state = State::Publishing;
        self.attempt = attempt.to_owned();
        self.lease_until = now.saturating_add(60_000);
        Ok(())
    }

    /// Acknowledges completion only for the current publisher.
    ///
    /// # Errors
    ///
    /// A stale or unrelated lease cannot acknowledge a delivery.
    pub fn finish(&mut self, attempt: &str, now: i64) -> Result<()> {
        ensure!(
            self.state == State::Publishing &&
                self.attempt == attempt &&
                self.lease_until > now,
            "Stale publication lease"
        );
        self.state = State::Published;
        Ok(())
    }

    pub fn matches_admission(&self, token: &str) -> bool {
        self.admission_hash.as_slice() == &Sha256::digest(token)[..]
    }

    #[cfg(test)]
    pub(crate) fn fixture() -> Self {
        Self {
            tenant: "tenant".into(),
            owner: "owner".into(),
            group: "group".into(),
            context_hash: Vec::new(),
            staging: String::new(),
            object: String::new(),
            file: Declaration::fixture("input.txt"),
            route: Route {
                ontology_id: "ontology".into(),
                symbol_key: "symbol".into(),
                generation: "generation".into(),
                source_revision: "revision".into(),
                capability_id: None,
                capability_version: None,
                pipeline_id: "pipe".into(),
                revision_id: "revision".into(),
                source_id: "source".into(),
                block_id: "block".into(),
                fingerprint: "fingerprint".into(),
                attach_only: false,
            },
            generation: 0,
            state: State::Reserved,
            lease_until: 0,
            attempt: String::new(),
            expires: i64::MAX,
            delegation: String::new(),
            staging_etag: String::new(),
            object_etag: String::new(),
            admission_hash: Vec::new(),
            delivery_hash: Vec::new(),
            issuer: String::new(),
            extension: false,
            reason: None,
        }
    }
}

/// Normalizes the storage SHA-256 to the lowercase ingestion encoding.
///
/// # Errors
///
/// Multipart suffixes and all values other than a single SHA-256 are rejected.
pub(crate) fn checksum_hex(value: &str) -> Result<String> {
    use std::fmt::Write as _;
    ensure!(value.len() == 44, "Invalid checksum");
    let bytes = STANDARD.decode(value)?;
    ensure!(bytes.len() == 32, "Invalid checksum");
    let mut hex = String::with_capacity(64);
    for b in bytes {
        write!(hex, "{b:02x}")?;
    }
    Ok(hex)
}

#[cfg(test)]
mod tests {
    use anyhow::Result;

    use super::*;

    #[test]
    fn only_secondary_objects_from_the_trigger_publication_can_be_attached() {
        let mut trigger = Session::fixture();
        trigger.state = State::Published;
        let mut file = trigger.clone();
        file.state = State::Admitted;
        file.route.attach_only = true;
        file.object = "another".into();
        assert!(trigger.accepts_attachment(&file));
        for change in 0..9 {
            let mut other = file.clone();
            match change {
                0 => other.route.attach_only = false,
                1 => other.route.revision_id.push('x'),
                2 => other.route.source_id.push('x'),
                3 => other.route.block_id.push('x'),
                4 => other.route.generation.push('x'),
                5 => other.context_hash.push(1),
                6 => other.route.pipeline_id.push('x'),
                7 => other.owner.push('x'),
                _ => other.issuer.push('x'),
            }
            assert!(!trigger.accepts_attachment(&other));
        }
    }

    /// Exhaust all length-five schedules of two delivery attempts and
    /// lease expiry. A stale reader can never settle another owner's
    /// publication. Terminal outcomes are absorbing and failure is atomic.
    #[test]
    fn interleaved_delivery_preserves_the_exclusive_owner() {
        let mut template = Session::fixture();
        template.state = State::Admitted;
        for mut path in 0..9_u32.pow(5) {
            let mut session = template.clone();
            let mut now = 0;
            let mut publisher = None;
            let mut outcome = None;
            for _ in 0..5 {
                let action = path % 9;
                path /= 9;
                if action == 8 {
                    now += 120_000;
                    publisher = None;
                    continue;
                }
                let actor = if action < 4 { "a" } else { "b" };
                let before = (
                    session.state,
                    session.attempt.clone(),
                    session.lease_until,
                    session.reason.clone(),
                );
                let transition = match action % 4 {
                    0 => session.reserve_reader(actor, now),
                    1 => session.claim(actor, now),
                    2 => session.finish(actor, now),
                    _ => session.reject_records(actor, now),
                };
                if transition.is_err() {
                    assert_eq!(
                        (
                            session.state,
                            &session.attempt,
                            session.lease_until,
                            &session.reason
                        ),
                        (before.0, &before.1, before.2, &before.3)
                    );
                    continue;
                }
                assert!(outcome.is_none());
                match action % 4 {
                    0 => publisher = None,
                    1 => publisher = Some(actor),
                    2 => {
                        assert_eq!(publisher, Some(actor));
                        outcome = Some(State::Published);
                    },
                    _ => {
                        assert!(publisher.is_none());
                        outcome = Some(State::Rejected);
                    },
                }
                if let Some(state) = outcome {
                    assert_eq!(session.state, state);
                    assert!(!session.cancellable());
                }
            }
        }
    }

    #[test]
    fn declarations_are_bounded_and_never_partially_pinned() -> Result<()> {
        let mut declaration = Declaration::fixture("input.txt");
        declaration.validate()?;
        for size in [-1, 0, MAX_UPLOAD_BYTES + 1, i64::MAX] {
            declaration.size = size;
            assert!(declaration.validate().is_err());
        }
        declaration.size = MAX_UPLOAD_BYTES;
        for mask in 0..8 {
            declaration.pipeline_id =
                (mask & 1 != 0).then(|| "pipeline".into());
            declaration.revision_id =
                (mask & 2 != 0).then(|| "revision".into());
            declaration.source_id = (mask & 4 != 0).then(|| "source".into());
            assert_eq!(declaration.validate().is_ok(), matches!(mask, 0 | 7));
        }
        for mime in [
            "",
            "/json",
            "application/",
            "a/b/c",
            " text/plain",
            "application/json;charset=utf-8",
        ] {
            declaration.mime = mime.into();
            assert!(declaration.validate().is_err());
        }
        declaration.mime = format!("a/{}", "b".repeat(126));
        declaration.metadata.insert("k".repeat(128), "value".into());
        declaration.validate()?;
        declaration.mime.push('c');
        assert!(declaration.validate().is_err());
        declaration.mime = "text/plain".into();
        declaration.metadata.insert("k".repeat(129), "value".into());
        assert!(declaration.validate().is_err());
        declaration.metadata.clear();
        for digest in [
            "",
            "AA==",
            "bad",
            "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        ] {
            declaration.checksum = digest.into();
            assert!(declaration.validate().is_err());
        }
        Ok(())
    }

    #[test]
    fn only_a_live_reader_can_report_invalid_records() -> Result<()> {
        let mut s = Session::fixture();
        s.state = State::Admitted;
        assert!(s.reject_records("one", 0).is_err());
        s.reserve_reader("one", 1)?;
        assert!(s.reject_records("other", 2).is_err());
        assert!(s.reject_records("one", 120_001).is_err());
        let mut active = s.clone();
        active.claim("one", 2)?;
        assert!(active.reject_records("one", 3).is_err());
        s.reject_records("one", 2)?;
        assert_eq!(s.reason.as_deref(), Some("invalid_records"));
        assert!(!s.permits("one", 3));
        assert!(!s.cancellable());
        s.state = State::Promoting;
        s.expires = 3;
        s.close_expired(120_002)?;
        assert!(!s.cancellable());
        Ok(())
    }

    #[test]
    fn only_audited_admissions_can_issue_a_publish_lease() -> Result<()> {
        for phase in [
            State::Reserved,
            State::Verifying,
            State::Promoting,
            State::Rejected,
            State::Cancelled,
            State::Published,
        ] {
            let mut session = Session::fixture();
            session.state = phase;
            assert!(!session.permits("one", 0));
        }
        let mut session = Session::fixture();
        session.state = State::Admitted;
        assert!(session.permits("one", 0));
        assert!(session.claim("one", 1).is_err());
        session.reserve_reader("one", 1)?;
        assert!(!session.permits("other", 2));
        session.claim("one", 1)?;
        assert!(session.permits("one", 2));
        assert!(!session.permits("other", 2));
        session.finish("one", 3)?;
        assert!(!session.permits("one", i64::MAX));
        Ok(())
    }
}
