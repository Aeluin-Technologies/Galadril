//! Exchange durable Kafka locators for process-local GOL workers.

use std::borrow::Cow;
use std::collections::HashMap;
use std::sync::Arc;
use std::time::Instant;

use anyhow::{Context, ensure};
use chrono::Timelike as _;

use super::{
    GolService, QueryContext, RuntimeError, RuntimeRequest, UploadJournal,
};
use crate::application::ports::upload_journal::{Delivery, DeliveryLocator};
use crate::application::ports::upload_policy::{
    DestinationUnavailable, UploadPolicy, context_hash,
};
use crate::application::usecases::identity::IdentityUnavailable;
use crate::domain::upload::{Session, State};

pub(super) enum Resolution {
    Ordinary,
    Retired,
    Restored(String),
}

/// Only the entry block can redeem a journal locator. Downstream blocks
/// continue to require their own signed lineage.
pub(super) fn locator(
    request: &RuntimeRequest,
) -> Option<DeliveryLocator<'_>> {
    Some(DeliveryLocator {
        tenant: &request.tenant_id,
        object: request.source_object_id.strip_prefix("raw:")?,
        pipeline: &request.pipeline_id,
        revision: &request.pipeline_revision_id,
        block: &request.block_id,
        target: request.metadata_target.as_deref()?,
        admission: &request.admission,
    })
}

/// Only immutable context may cross a durable handoff. Interactive proof
/// expires with its request and time policy applies to the present attempt.
fn background_context(
    session: &Session,
    mut facts: QueryContext,
) -> Result<QueryContext, RuntimeError> {
    if context_hash(&facts).map_err(|_| RuntimeError::Unavailable)? !=
        session.context_hash
    {
        return Err(RuntimeError::Denied);
    }
    facts.mfa_verified = false;
    facts.hour_utc = i64::from(chrono::Utc::now().hour());
    Ok(facts)
}

impl super::Worker {
    /// Compare a reverified journal context with the admitted facts. Only
    /// the server clock may move. Never accept renewed interactive proof.
    pub(super) fn matches_background(&self, current: &QueryContext) -> bool {
        !current.mfa_verified &&
            (0..24).contains(&self.facts.hour_utc) &&
            (0..24).contains(&current.hour_utc) &&
            self.facts_at(current.hour_utc).as_ref() == current
    }

    /// Keep the calculation and its expiry intact across a UTC boundary.
    /// This does not grant access. Live policy checks still decide the effect.
    pub(super) fn current_facts(&self) -> Cow<'_, QueryContext> {
        self.facts_at(i64::from(chrono::Utc::now().hour()))
    }

    pub(super) fn facts_at(&self, hour_utc: i64) -> Cow<'_, QueryContext> {
        if self.facts.hour_utc == hour_utc {
            Cow::Borrowed(&self.facts)
        } else {
            Cow::Owned(QueryContext {
                hour_utc,
                ..self.facts.clone()
            })
        }
    }
}

impl GolService {
    /// Attaches the tenant-scoped upload journal used by the private runtime.
    pub(crate) fn with_ingress_journal(
        mut self,
        journal: Arc<dyn UploadJournal>,
    ) -> Self {
        self.workers.journal = Some(journal);
        self
    }

    /// Bind each observed revision and checksum back to the exact audited
    /// promotion.
    pub(super) async fn verify_journal_source(
        &self,
        tenant: &str,
        object: &str,
        revision: &str,
        metadata: &HashMap<String, String>,
    ) -> anyhow::Result<(Session, QueryContext)> {
        let (session, facts) = self
            .workers
            .journal
            .as_ref()
            .context(RuntimeError::Unavailable)?
            .by_object(tenant, object)
            .await
            .map_err(|_| RuntimeError::Unavailable)?
            .context(RuntimeError::Denied)?;
        ensure!(
            matches!(
                session.state,
                State::Admitted | State::Publishing | State::Published
            ) && session.tenant == tenant &&
                session.object == object &&
                !revision.is_empty() &&
                session.object_etag == revision &&
                metadata.get("owner") == Some(&session.owner) &&
                metadata.get("ingestion-sha256") ==
                    Some(&session.file.digest_hex()?) &&
                metadata
                    .get("authz-gol-admission")
                    .is_some_and(|marker| session.matches_admission(marker)),
            RuntimeError::Denied
        );
        let facts = background_context(&session, facts)?;
        Ok((session, facts))
    }

    pub(super) async fn restore_delivery(
        &self,
        request: &RuntimeRequest,
    ) -> Result<Resolution, RuntimeError> {
        let Some(journal) = &self.workers.journal else {
            return Ok(Resolution::Ordinary);
        };
        let Some(locator) = locator(request) else {
            return Ok(Resolution::Ordinary);
        };
        if self
            .admissions
            .resolve(
                &request.admission,
                &request.tenant_id,
                &request.source_object_id,
                Instant::now(),
            )
            .map_err(|_| RuntimeError::Unavailable)?
            .is_some()
        {
            return Ok(Resolution::Ordinary);
        }

        let (session, facts) = match journal
            .delivery(locator)
            .await
            .map_err(|_| RuntimeError::Unavailable)?
        {
            Delivery::Denied => return Err(RuntimeError::Denied),
            Delivery::Pending(_) => return Err(RuntimeError::Unavailable),
            Delivery::Retired => return Ok(Resolution::Retired),
            Delivery::Current(ticket) => *ticket,
        };
        let facts = background_context(&session, facts)?;
        if !self.current_delivery(&session, &facts).await? {
            return Ok(Resolution::Retired);
        }
        self.admit_delivery(&session, &facts)
            .await
            .map(Resolution::Restored)
            .map_err(|_| RuntimeError::Unavailable)
    }

    pub(super) async fn current_delivery(
        &self,
        session: &Session,
        facts: &QueryContext,
    ) -> Result<bool, RuntimeError> {
        if !matches!(session.state, State::Publishing | State::Published) ||
            session.route.attach_only
        {
            return Ok(false);
        }
        match self
            .resolve(
                &session.tenant,
                &session.owner,
                facts,
                &session.group,
                &session.file,
                &session.object,
            )
            .await
        {
            Ok(route) if route == session.route => {},
            Ok(_) => return Ok(false),
            Err(error)
                if error.is::<DestinationUnavailable>() ||
                    error.is::<IdentityUnavailable>() =>
            {
                return Ok(false);
            },
            Err(_) => return Err(RuntimeError::Unavailable),
        }
        self.dispatch_access(session, facts, false)
            .await
            .map_err(|_| RuntimeError::Unavailable)
    }
}
