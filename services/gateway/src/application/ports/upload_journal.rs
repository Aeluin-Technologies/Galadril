//! Durable compare-and-set boundary for revision-pinned uploads.

use anyhow::Result;
use sha2::{Digest, Sha256};

use crate::application::ports::upload_policy::context_hash;
use crate::application::usecases::authorization::QueryContext;
use crate::domain::upload::{Session, State};

/// Exact entry-block scope presented with a durable Kafka locator.
#[derive(Clone, Copy)]
pub struct DeliveryLocator<'a> {
    pub tenant: &'a str,
    pub object: &'a str,
    pub pipeline: &'a str,
    pub revision: &'a str,
    pub block: &'a str,
    pub target: &'a str,
    pub admission: &'a str,
}

impl DeliveryLocator<'_> {
    /// Validate the stored capability and all immutable entry coordinates
    /// before exposing either a ticket or its retirement.
    pub fn matches(self, session: &Session) -> bool {
        self.admission.len() == 32 &&
            matches!(
                session.state,
                State::Admitted | State::Publishing | State::Published
            ) &&
            !session.route.attach_only &&
            !session.object_etag.is_empty() &&
            self.tenant == session.tenant &&
            self.object == session.object &&
            self.pipeline == session.route.pipeline_id &&
            self.revision == session.route.revision_id &&
            self.block == session.route.block_id &&
            self.target == session.route.symbol_key &&
            session.delivery_hash.as_slice() ==
                &Sha256::digest(self.admission.as_bytes())[..]
    }
}

/// Durable delivery evidence. Only a proven, retired locator may be settled
/// without processing. Authority outages propagate as errors.
pub enum Delivery {
    Denied,
    /// An authenticated replay between publishing attempts still needs a
    /// live source generation. This does not grant access to raw bytes.
    Pending(Box<Session>),
    Retired,
    Current(Box<(Session, QueryContext)>),
}

#[async_trait::async_trait]
pub trait UploadJournal: Send + Sync {
    /// Reserves quota once and returns the original session for exact retries.
    async fn reserve(
        &self,
        proposed: &Session,
        context: &QueryContext,
    ) -> Result<Session>;
    /// Look up a ticket by its opaque staging key in the tenant transaction.
    async fn find(&self, tenant: &str, key: &str) -> Result<Option<Session>>;
    /// Resolves the exact immutable object of an Intake notification.
    async fn by_object(
        &self,
        tenant: &str,
        object: &str,
    ) -> Result<Option<(Session, QueryContext)>>;
    /// Authenticate a delivery independently of ordinary raw read access.
    /// A replay between publishing attempts must wait for a new lease.
    async fn delivery(
        &self,
        locator: DeliveryLocator<'_>,
    ) -> Result<Delivery> {
        let Some((session, facts)) =
            self.by_object(locator.tenant, locator.object).await?
        else {
            return Ok(Delivery::Denied);
        };
        if !locator.matches(&session) ||
            context_hash(&facts)? != session.context_hash
        {
            return Ok(Delivery::Denied);
        }
        if session.state == State::Admitted {
            return Ok(Delivery::Pending(Box::new(session)));
        }
        Ok(Delivery::Current(Box::new((session, facts))))
    }

    /// Only fully admitted bytes may be returned by unrelated raw readers.
    async fn is_admitted(&self, tenant: &str, key: &str) -> Result<bool> {
        Ok(self.by_object(tenant, key).await?.is_some_and(|(s, _)| {
            matches!(
                s.state,
                State::Admitted | State::Publishing | State::Published
            )
        }))
    }
    /// Close an expired promotion durably before reclaiming remote effects.
    /// If this worker dies another replica can retry after the cleanup lease.
    async fn claim_expired(&self, now: i64) -> Result<Option<Session>>;

    /// A failed compare-and-set never permits the caller to publish.
    async fn save(&self, session: &mut Session) -> Result<()>;
}

#[cfg(test)]
pub(crate) mod fixture {
    use std::collections::BTreeMap;
    use std::sync::Mutex;

    use anyhow::{Context, Result, ensure};

    use super::{QueryContext, Session, UploadJournal};
    use crate::application::ports::upload_policy::UploadPolicy;
    use crate::domain::upload::{Declaration, Route};

    #[derive(Default)]
    pub(crate) struct Journal(
        Mutex<BTreeMap<String, (Session, QueryContext)>>,
    );
    #[async_trait::async_trait]
    impl UploadJournal for Journal {
        async fn reserve(
            &self,
            proposed: &Session,
            context: &QueryContext,
        ) -> Result<Session> {
            let mut rows = self.0.lock().ok().context("test lock")?;
            if let Some((s, _)) = rows.values().find(|(s, _)| {
                s.tenant == proposed.tenant &&
                    s.owner == proposed.owner &&
                    s.file.idempotency_key == proposed.file.idempotency_key
            }) {
                ensure!(s.same_request(proposed), "Conflict");
                return Ok(s.clone());
            }
            rows.insert(
                proposed.staging.clone(),
                (proposed.clone(), context.clone()),
            );
            Ok(proposed.clone())
        }

        async fn find(
            &self,
            tenant: &str,
            key: &str,
        ) -> Result<Option<Session>> {
            Ok(self
                .0
                .lock()
                .ok()
                .context("test lock")?
                .get(key)
                .filter(|(s, _)| s.tenant == tenant)
                .map(|(s, _)| s.clone()))
        }

        async fn by_object(
            &self,
            tenant: &str,
            object: &str,
        ) -> Result<Option<(Session, QueryContext)>> {
            Ok(self
                .0
                .lock()
                .ok()
                .context("test lock")?
                .values()
                .find(|(s, _)| s.tenant == tenant && s.object == object)
                .cloned())
        }

        async fn claim_expired(&self, _: i64) -> Result<Option<Session>> {
            Ok(None)
        }

        async fn save(&self, s: &mut Session) -> Result<()> {
            let mut rows = self.0.lock().ok().context("test lock")?;
            let (current, _) = rows.get_mut(&s.staging).context("missing")?;
            ensure!(current.generation == s.generation);
            s.generation += 1;
            current.clone_from(s);
            Ok(())
        }
    }

    pub(crate) struct Policy;
    #[async_trait::async_trait]
    impl UploadPolicy for Policy {
        async fn resolve(
            &self,
            _: &str,
            _: &str,
            _: &QueryContext,
            _: &str,
            _: &Declaration,
            _: &str,
        ) -> Result<Route> {
            Ok(Route {
                ontology_id: "ontology".into(),
                symbol_key: "symbol".into(),
                generation: "generation".into(),
                source_revision: "revision".into(),
                capability_id: Some("fixture.observe".into()),
                capability_version: Some("1".into()),
                pipeline_id: "pipeline".into(),
                revision_id: "revision".into(),
                source_id: "source".into(),
                block_id: "block".into(),
                fingerprint: "fingerprint".into(),
                attach_only: false,
            })
        }

        async fn document(
            &self,
            _: &str,
            _: &str,
            _: &QueryContext,
            _: crate::application::ports::upload_policy::DocumentClaim<'_>,
        ) -> Result<String> {
            Ok("contract".into())
        }

        async fn read_pin(
            &self,
            _: &str,
            _: &str,
            _: &QueryContext,
            _: &str,
        ) -> Result<String> {
            Ok("contract".into())
        }

        async fn read(
            &self,
            _: &str,
            _: &str,
            _: &QueryContext,
            _: crate::application::ports::upload_policy::DocumentClaim<'_>,
        ) -> Result<String> {
            Ok("contract".into())
        }
    }
}
