//! Releases causal summaries under their signed, revocable GOL provenance.

use std::sync::Arc;

use anyhow::{Result, ensure};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};

use crate::application::ports::causal_store::CausalStore;
use crate::application::ports::conversation_store::EvidenceSource;
use crate::application::usecases::authorization::{
    Authorization, Permission, QueryContext,
};

#[derive(Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct RootEstimate {
    effect_size: f64,
    confidence_score: f64,
    time_lag_seconds: f64,
    p_value: Option<f64>,
    q_value: Option<f64>,
    stability: f64,
    supports_counterfactual: bool,
}

#[derive(Default, Deserialize, Serialize)]
#[serde(default)]
pub struct CausalSummary {
    causal_links: usize,
    validated_effects: usize,
    observation_count: usize,
    counterfactual_ready: bool,
    root_estimates: Vec<RootEstimate>,
}

#[derive(Deserialize)]
struct CausalColumns {
    causal_links: String,
    validated_effects: String,
    observation_count: String,
    counterfactual_ready: bool,
    effect_sizes: Vec<f64>,
    confidence_scores: Vec<f64>,
    lag_seconds: Vec<f64>,
    p_values: Vec<Option<f64>>,
    q_values: Vec<Option<f64>>,
    stabilities: Vec<f64>,
    counterfactual_flags: Vec<bool>,
}

impl CausalColumns {
    fn into_summary(self) -> Result<CausalSummary> {
        let length = self.effect_sizes.len();
        ensure!(
            length <= 256 &&
                [
                    self.confidence_scores.len(),
                    self.lag_seconds.len(),
                    self.p_values.len(),
                    self.q_values.len(),
                    self.stabilities.len(),
                    self.counterfactual_flags.len(),
                ]
                .iter()
                .all(|size| *size == length),
            "Invalid causal estimate columns"
        );
        let causal_links = self.causal_links.parse()?;
        let validated_effects = self.validated_effects.parse()?;
        let observation_count = self.observation_count.parse()?;

        let effects =
            self.effect_sizes.into_iter().zip(self.confidence_scores);
        let timing = self.lag_seconds.into_iter().zip(self.stabilities);
        let significance = self.p_values.into_iter().zip(self.q_values);
        let root_estimates = effects
            .zip(timing)
            .zip(significance.zip(self.counterfactual_flags))
            .map(
                |(
                    (
                        (effect_size, confidence_score),
                        (time_lag_seconds, stability),
                    ),
                    ((p_value, q_value), supports_counterfactual),
                )| RootEstimate {
                    effect_size,
                    confidence_score,
                    time_lag_seconds,
                    p_value,
                    q_value,
                    stability,
                    supports_counterfactual,
                },
            )
            .collect();
        Ok(CausalSummary {
            causal_links,
            validated_effects,
            observation_count,
            counterfactual_ready: self.counterfactual_ready,
            root_estimates,
        })
    }
}

pub(super) const RELEASE_FIELDS: &[&str] = &[
    "cache_key",
    "target",
    "status",
    "causal_links",
    "validated_effects",
    "observation_count",
    "counterfactual_ready",
    "effect_sizes",
    "confidence_scores",
    "lag_seconds",
    "p_values",
    "q_values",
    "stabilities",
    "counterfactual_flags",
];

#[derive(Deserialize)]
pub(super) struct CausalEnvelope {
    pub gol_id: String,
    pub gol_receipt: String,
    pub gol_symbol_key: String,
    pub gol_value: Value,
}

pub(super) const EVIDENCE_TYPE: &str = "causal_run";

#[async_trait::async_trait]
pub(super) trait CausalRelease: Send + Sync {
    /// Validate a stored input whose read obligations are already in the
    /// consuming receipt. This check alone does not grant release.
    fn authenticate_input(
        &self,
        tenant: &str,
        envelope: &CausalEnvelope,
    ) -> Result<()>;

    async fn authorize(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        envelope: &CausalEnvelope,
        fields: &[&str],
    ) -> Result<()>;
}

#[async_trait::async_trait]
impl CausalRelease for super::gol::GolService {
    fn authenticate_input(
        &self,
        tenant: &str,
        envelope: &CausalEnvelope,
    ) -> Result<()> {
        self.verify_record_input(
            tenant,
            (
                &envelope.gol_id,
                &envelope.gol_symbol_key,
                &envelope.gol_receipt,
            ),
            &envelope.gol_value,
        )
    }

    async fn authorize(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        envelope: &CausalEnvelope,
        fields: &[&str],
    ) -> Result<()> {
        self.verify_record_release(
            (tenant, user),
            context,
            (
                &envelope.gol_id,
                &envelope.gol_symbol_key,
                &envelope.gol_receipt,
            ),
            &envelope.gol_value,
            fields,
        )
        .await
    }
}

/// Binds evidence replay to the stored run and the exact signed receipt.
#[derive(Clone, Copy)]
struct CausalReplayKey<'a> {
    cache_key: &'a str,
    receipt_hash: &'a str,
}

impl<'a> CausalReplayKey<'a> {
    fn parse(evidence_id: &'a str) -> Option<Self> {
        let (cache_key, receipt_hash) = evidence_id.split_once(':')?;
        (receipt_hash.len() == 64 &&
            receipt_hash
                .bytes()
                .all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f')))
        .then_some(Self {
            cache_key,
            receipt_hash,
        })
    }
}

#[derive(Serialize)]
pub struct AuthorizedAnalysis {
    pub cache_key: String,
    pub summary: CausalSummary,
    #[serde(skip)]
    receipt_hash: String,
}

impl AuthorizedAnalysis {
    pub(super) fn evidence_id(&self) -> String {
        format!("{}:{}", self.cache_key, self.receipt_hash)
    }
}

enum Read<'a> {
    Summary(Option<CausalReplayKey<'a>>),
    Study(Option<&'a str>, Option<&'a str>),
}

pub struct CausalService {
    store: Arc<dyn CausalStore>,
    auth: Arc<dyn Authorization>,
    release: Arc<dyn CausalRelease>,
}

impl CausalService {
    fn with_release(
        store: Arc<dyn CausalStore>,
        auth: Arc<dyn Authorization>,
        release: Arc<dyn CausalRelease>,
    ) -> Self {
        Self {
            store,
            auth,
            release,
        }
    }

    pub(crate) fn new(
        store: Arc<dyn CausalStore>,
        auth: Arc<dyn Authorization>,
        gol: Arc<super::gol::GolService>,
    ) -> Self {
        Self::with_release(store, auth, gol)
    }

    pub async fn latest(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        entity_id: &str,
    ) -> Result<Option<AuthorizedAnalysis>> {
        Ok(self
            .signed_analysis(tenant_id, user_id, context, entity_id)
            .await?
            .map(|(analysis, _)| analysis))
    }

    /// Keep the approved envelope inside the application to bind the active
    /// GOL metadata to the same receipt as the analytical summary.
    pub(super) async fn signed_analysis(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        entity_id: &str,
    ) -> Result<Option<(AuthorizedAnalysis, CausalEnvelope)>> {
        self.read(tenant_id, user_id, context, entity_id, None)
            .await
    }

    /// An answer can be replayed while its exact computation remains visible.
    pub(super) async fn replayable(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        entity_id: &str,
        evidence_id: &str,
    ) -> Result<bool> {
        let Some(key) = CausalReplayKey::parse(evidence_id) else {
            return Ok(false);
        };
        Ok(self
            .read(tenant_id, user_id, context, entity_id, Some(key))
            .await?
            .is_some())
    }

    /// Recheck the investigation and its inputs separately from chatbot
    /// summaries.
    pub(super) async fn signed_study(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        entity_id: &str,
        run: Option<&str>,
    ) -> Result<Option<(String, CausalEnvelope)>> {
        Ok(self
            .admit(
                tenant_id,
                user_id,
                context,
                entity_id,
                Read::Study(run, None),
            )
            .await?
            .map(|(key, _, envelope)| (key, envelope)))
    }

    /// Re-authorize the exact receipt retained by a decision. A replacement
    /// must fail before attempting to expand any of its dependencies.
    pub(super) async fn study_visible(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        entity: &str,
        run: &str,
        receipt_hash: &str,
    ) -> Result<bool> {
        Ok(self
            .admit(
                tenant,
                user,
                context,
                entity,
                Read::Study(Some(run), Some(receipt_hash)),
            )
            .await?
            .is_some())
    }

    /// Recheck a flat input pin without recursively releasing its ancestors.
    /// The caller checks every retained source, symbol and field separately.
    pub(super) async fn check_study_input(
        &self,
        tenant: &str,
        user: &str,
        context: &QueryContext,
        entity: &str,
        pin: &str,
    ) -> Result<bool> {
        let Some(key) = CausalReplayKey::parse(pin) else {
            return Ok(false);
        };
        let Some((_, _, envelope)) = self
            .lookup(
                tenant,
                user,
                &entity_context(context, entity),
                entity,
                Some(key.cache_key),
                Some(key.receipt_hash),
            )
            .await?
        else {
            return Ok(false);
        };
        self.release.authenticate_input(tenant, &envelope)?;
        Ok(true)
    }

    async fn admit(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        entity_id: &str,
        read: Read<'_>,
    ) -> Result<Option<(String, String, CausalEnvelope)>> {
        let (cache_key, expected_hash, fields) = match read {
            Read::Summary(key) => (
                key.map(|k| k.cache_key),
                key.map(|k| k.receipt_hash),
                RELEASE_FIELDS,
            ),
            Read::Study(key, hash) => (
                key,
                hash,
                ["cache_key", "status", "target", "investigation"].as_slice(),
            ),
        };
        let context = entity_context(context, entity_id);
        let Some((key, digest, envelope)) = self
            .lookup(
                tenant_id,
                user_id,
                &context,
                entity_id,
                cache_key,
                expected_hash,
            )
            .await?
        else {
            return Ok(None);
        };
        if self
            .release
            .authorize(tenant_id, user_id, &context, &envelope, fields)
            .await
            .is_err()
        {
            tracing::warn!(
                event.name = "gol.causal.release_denied",
                reason = "authorization"
            );
            return Ok(None);
        }
        Ok(Some((key, digest, envelope)))
    }

    async fn lookup(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        entity_id: &str,
        cache_key: Option<&str>,
        expected_hash: Option<&str>,
    ) -> Result<Option<(String, String, CausalEnvelope)>> {
        if !self
            .auth
            .is_authorized(
                user_id,
                tenant_id,
                Permission::View,
                "entity_state",
                entity_id,
                Some(context),
            )
            .await?
        {
            return Ok(None);
        }
        let Some(run) = self
            .store
            .for_entity(tenant_id, entity_id, cache_key)
            .await?
        else {
            return Ok(None);
        };
        let Ok(envelope) =
            serde_json::from_value::<CausalEnvelope>(run.summary)
        else {
            tracing::warn!(
                event.name = "gol.causal.release_denied",
                reason = "missing_provenance"
            );
            return Ok(None);
        };
        let receipt_hash =
            format!("{:x}", Sha256::digest(envelope.gol_receipt.as_bytes()));
        let value = &envelope.gol_value;
        let target_entity = value
            .get("target")
            .and_then(Value::as_str)
            .and_then(|target| target.strip_prefix("entity:"));
        if value.get("cache_key").and_then(Value::as_str) !=
            Some(run.cache_key.as_str()) ||
            target_entity != Some(entity_id) ||
            value.get("status").and_then(Value::as_str) != Some("success") ||
            cache_key.is_some_and(|key| key != run.cache_key) ||
            expected_hash.is_some_and(|hash| hash != receipt_hash)
        {
            tracing::warn!(
                event.name = "gol.causal.release_denied",
                reason = "scope_mismatch"
            );
            return Ok(None);
        }

        Ok(Some((run.cache_key, receipt_hash, envelope)))
    }

    async fn read(
        &self,
        tenant_id: &str,
        user_id: &str,
        context: &QueryContext,
        entity_id: &str,
        expected: Option<CausalReplayKey<'_>>,
    ) -> Result<Option<(AuthorizedAnalysis, CausalEnvelope)>> {
        let Some((cache_key, receipt_hash, envelope)) = self
            .admit(
                tenant_id,
                user_id,
                context,
                entity_id,
                Read::Summary(expected),
            )
            .await?
        else {
            return Ok(None);
        };
        let summary =
            CausalColumns::deserialize(&envelope.gol_value)?.into_summary()?;
        Ok(Some((
            AuthorizedAnalysis {
                cache_key,
                receipt_hash,
                summary,
            },
            envelope,
        )))
    }
}

fn entity_context(context: &QueryContext, entity: &str) -> QueryContext {
    QueryContext {
        entity_id: Some(entity.to_owned()),
        modality: None,
        state_type: None,
        ..context.clone()
    }
}

pub(super) async fn causal_evidence_visible(
    service: Option<&CausalService>,
    (tenant, user): (&str, &str),
    context: &QueryContext,
    source: &EvidenceSource,
) -> Result<bool> {
    let (Some(service), Some(entity)) = (service, source.entity_id.as_deref())
    else {
        return Ok(false);
    };
    service
        .replayable(tenant, user, context, entity, &source.resource_id)
        .await
}

#[cfg(test)]
mod tests {
    use std::sync::Arc;

    use anyhow::Result;

    use super::*;
    use crate::application::ports::causal_store::CausalRun;

    struct Runs;

    struct Release;

    #[async_trait::async_trait]
    impl CausalRelease for Release {
        fn authenticate_input(
            &self,
            tenant: &str,
            envelope: &CausalEnvelope,
        ) -> Result<()> {
            ensure!(
                tenant == "tenant_a" && envelope.gol_receipt == "evt_private"
            );
            Ok(())
        }

        async fn authorize(
            &self,
            _: &str,
            user: &str,
            _: &QueryContext,
            _: &CausalEnvelope,
            fields: &[&str],
        ) -> Result<()> {
            ensure!(
                (user == "owner" && fields == RELEASE_FIELDS) ||
                    (user == "study_reader" &&
                        fields ==
                            [
                                "cache_key",
                                "status",
                                "target",
                                "investigation"
                            ]),
                "Required input revoked"
            );
            Ok(())
        }
    }

    #[async_trait::async_trait]
    impl CausalStore for Runs {
        async fn for_entity(
            &self,
            tenant: &str,
            _: &str,
            _: Option<&str>,
        ) -> Result<Option<CausalRun>> {
            if tenant != "tenant_a" {
                return Ok(None);
            }
            Ok(Some(CausalRun {
                cache_key: "run_a".into(),
                summary: serde_json::from_slice(
                    br#"{
                        "gol_receipt": "evt_private",
                        "gol_symbol_key": "test::CausalRun",
                        "gol_id": "private_neighbor",
                        "gol_value": {
                            "cache_key": "run_a",
                            "target": "entity:entity_a",
                            "status": "success",
                            "causal_links": "2",
                            "validated_effects": "2",
                            "observation_count": "30",
                            "counterfactual_ready": true,
                            "effect_sizes": [51.248178375505404, -36.573994842753436],
                            "confidence_scores": [0.9311137037688033, 0.5],
                            "lag_seconds": [52.314008204106244, 1.0],
                            "p_values": [2.0030397744267762e-253, null],
                            "q_values": [null, 0.05],
                            "stabilities": [0.9745365320034685, 0.75],
                            "counterfactual_flags": [true, false],
                            "investigation": "private_study"
                        }
                    }"#,
                )?,
            }))
        }
    }

    struct Access;

    #[async_trait::async_trait]
    impl Authorization for Access {
        async fn upsert_relationship(
            &self,
            _: &str,
            _: &str,
            _: &str,
            _: &str,
            _: &str,
        ) -> Result<()> {
            Ok(())
        }

        async fn delete_relationship(
            &self,
            _: &str,
            _: &str,
            _: &str,
            _: &str,
            _: &str,
        ) -> Result<()> {
            Ok(())
        }

        async fn invalidate_tenant_cache(&self, _: &str) {}

        async fn is_authorized(
            &self,
            user: &str,
            _: &str,
            _: Permission,
            kind: &str,
            _: &str,
            context: Option<&QueryContext>,
        ) -> Result<bool> {
            Ok(matches!(user, "owner" | "root_reader" | "study_reader") &&
                kind == "entity_state" &&
                context.is_some_and(|context| {
                    context.entity_id.as_deref() == Some("entity_a")
                }))
        }
    }

    #[test]
    fn causal_projection_rejects_misaligned_or_oversized_columns() {
        let columns = |length| CausalColumns {
            causal_links: "2".into(),
            validated_effects: "2".into(),
            observation_count: "30".into(),
            counterfactual_ready: true,
            effect_sizes: vec![1.0; length],
            confidence_scores: vec![0.9; length],
            lag_seconds: vec![2.0; length],
            p_values: vec![None; length],
            q_values: vec![Some(0.05); length],
            stabilities: vec![1.0; length],
            counterfactual_flags: vec![true; length],
        };
        assert!(columns(256).into_summary().is_ok());
        assert!(columns(257).into_summary().is_err());

        let mut misaligned = columns(2);
        misaligned.q_values.truncate(1);
        assert!(misaligned.into_summary().is_err());
    }

    #[tokio::test]
    async fn root_estimates_preserve_persisted_floating_point_statistics()
    -> Result<()> {
        let service = CausalService::with_release(
            Arc::new(Runs),
            Arc::new(Access),
            Arc::new(Release),
        );
        let run = service
            .latest("tenant_a", "owner", &QueryContext::default(), "entity_a")
            .await?;
        let encoded = serde_json::to_vec(&run)?;
        let replayed: serde_json::Value = serde_json::from_slice(&encoded)?;
        let estimates = replayed
            .get("summary")
            .and_then(|summary| summary.get("root_estimates"));
        assert_eq!(
            estimates,
            Some(&serde_json::json!([{
                "effect_size": 51.248178375505404_f64,
                "confidence_score": 0.9311137037688033_f64,
                "time_lag_seconds": 52.314008204106244_f64,
                "p_value": 2.0030397744267762e-253_f64,
                "q_value": null,
                "stability": 0.9745365320034685_f64,
                "supports_counterfactual": true
            }, {
                "effect_size": -36.573994842753436_f64,
                "confidence_score": 0.5_f64,
                "time_lag_seconds": 1.0_f64,
                "p_value": null,
                "q_value": 0.05_f64,
                "stability": 0.75_f64,
                "supports_counterfactual": false
            }]))
        );
        Ok(())
    }

    #[tokio::test]
    async fn study_release_rechecks_inputs_and_rejects_mismatched_store_results()
    -> Result<()> {
        let service = CausalService::with_release(
            Arc::new(Runs),
            Arc::new(Access),
            Arc::new(Release),
        );
        let context = QueryContext::default();
        for (tenant, user, pin, allowed) in [
            ("tenant_a", "study_reader", None, true),
            ("tenant_a", "study_reader", Some("run_a"), true),
            ("tenant_a", "study_reader", Some("run_b"), false),
            ("tenant_a", "owner", None, false),
            ("tenant_a", "root_reader", None, false),
            ("tenant_a", "outsider", None, false),
            ("tenant_b", "study_reader", None, false),
        ] {
            assert_eq!(
                service
                    .signed_study(tenant, user, &context, "entity_a", pin)
                    .await?
                    .is_some(),
                allowed
            );
        }
        let chat = service
            .latest("tenant_a", "owner", &context, "entity_a")
            .await?;
        assert!(!serde_json::to_string(&chat)?.contains("private_study"));
        Ok(())
    }

    #[tokio::test]
    async fn study_input_rechecks_reader_and_receipt_without_recursive_release()
    -> Result<()> {
        use std::sync::atomic::{AtomicUsize, Ordering};

        struct InputCheck(AtomicUsize);
        #[async_trait::async_trait]
        impl CausalRelease for InputCheck {
            fn authenticate_input(
                &self,
                _: &str,
                _: &CausalEnvelope,
            ) -> Result<()> {
                ensure!(
                    self.0.fetch_add(1, Ordering::SeqCst) == 0,
                    "Invalidated receipt"
                );
                Ok(())
            }

            async fn authorize(
                &self,
                _: &str,
                _: &str,
                _: &QueryContext,
                _: &CausalEnvelope,
                _: &[&str],
            ) -> Result<()> {
                anyhow::bail!("Unexpected recursive release")
            }
        }

        let verifier = Arc::new(InputCheck(AtomicUsize::new(0)));
        let service = CausalService::with_release(
            Arc::new(Runs),
            Arc::new(Access),
            Arc::<InputCheck>::clone(&verifier),
        );
        let context = QueryContext::default();
        let digest = format!("{:x}", Sha256::digest("evt_private"));
        let pin = format!("run_a:{digest}");
        let wrong_key = format!("run_b:{digest}");
        let wrong_hash = format!("run_a:{}", "0".repeat(64));
        for (tenant, user, entity, revision, allowed) in [
            ("tenant_a", "study_reader", "entity_a", &pin, true),
            ("tenant_a", "outsider", "entity_a", &pin, false),
            ("tenant_b", "study_reader", "entity_a", &pin, false),
            ("tenant_a", "study_reader", "entity_b", &pin, false),
            ("tenant_a", "study_reader", "entity_a", &wrong_key, false),
            ("tenant_a", "study_reader", "entity_a", &wrong_hash, false),
        ] {
            assert_eq!(
                service
                    .check_study_input(
                        tenant, user, &context, entity, revision
                    )
                    .await?,
                allowed
            );
        }
        assert_eq!(verifier.0.load(Ordering::SeqCst), 1);
        assert!(
            service
                .check_study_input(
                    "tenant_a",
                    "study_reader",
                    &context,
                    "entity_a",
                    &pin
                )
                .await
                .is_err()
        );
        assert_eq!(verifier.0.load(Ordering::SeqCst), 2);
        Ok(())
    }

    #[tokio::test]
    async fn study_dependencies_recheck_the_current_reader_and_exact_receipt()
    -> Result<()> {
        let service = CausalService::with_release(
            Arc::new(Runs),
            Arc::new(Access),
            Arc::new(Release),
        );
        let context = QueryContext::default();
        let digest = format!("{:x}", Sha256::digest("evt_private"));
        for (tenant, user, key, hash, allowed) in [
            ("tenant_a", "study_reader", "run_a", digest.as_str(), true),
            ("tenant_a", "study_reader", "run_a", "changed", false),
            ("tenant_a", "study_reader", "run_b", digest.as_str(), false),
            ("tenant_a", "root_reader", "run_a", digest.as_str(), false),
            ("tenant_a", "owner", "run_a", digest.as_str(), false),
            ("tenant_b", "study_reader", "run_a", digest.as_str(), false),
        ] {
            assert_eq!(
                service
                    .study_visible(
                        tenant, user, &context, "entity_a", key, hash
                    )
                    .await?,
                allowed
            );
        }
        Ok(())
    }

    #[test]
    fn replay_key_requires_a_complete_canonical_receipt_hash() {
        let digest = "a".repeat(64);
        assert!(CausalReplayKey::parse(&format!("run_a:{digest}")).is_some());
        for invalid in [
            "run_a".to_owned(),
            "run_a:abc".to_owned(),
            format!("run_a:{}", "A".repeat(64)),
            format!("run_a:{digest}:extra"),
        ] {
            assert!(CausalReplayKey::parse(&invalid).is_none());
        }
    }

    #[tokio::test]
    async fn root_grants_do_not_release_analysis_without_its_inputs()
    -> Result<()> {
        let service = CausalService::with_release(
            Arc::new(Runs),
            Arc::new(Access),
            Arc::new(Release),
        );
        let context = QueryContext::default();
        assert!(
            service
                .latest("tenant_a", "root_reader", &context, "entity_a")
                .await?
                .is_none()
        );
        let run = service
            .latest("tenant_a", "owner", &context, "entity_a")
            .await?
            .ok_or_else(|| anyhow::anyhow!("Missing signed analysis"))?;
        let serialized = serde_json::to_value(&run)?;
        assert_eq!(
            serialized
                .get("summary")
                .and_then(|summary| summary.get("causal_links")),
            Some(&serde_json::json!(2))
        );
        assert!(!serialized.to_string().contains("evt_private"));
        assert!(!serialized.to_string().contains("private_neighbor"));
        let evidence = run.evidence_id();
        assert!(
            service
                .replayable(
                    "tenant_a", "owner", &context, "entity_a", &evidence
                )
                .await?
        );
        let (_, receipt_hash) = evidence
            .split_once(':')
            .ok_or_else(|| anyhow::anyhow!("Missing evidence receipt hash"))?;
        assert!(
            !service
                .replayable(
                    "tenant_a",
                    "owner",
                    &context,
                    "entity_a",
                    &format!("other_run:{receipt_hash}"),
                )
                .await?
        );
        assert!(
            !service
                .replayable(
                    "tenant_a",
                    "owner",
                    &context,
                    "entity_a",
                    "run_a:old"
                )
                .await?
        );
        assert!(
            !service
                .replayable(
                    "tenant_a",
                    "root_reader",
                    &context,
                    "entity_a",
                    &evidence
                )
                .await?
        );
        assert!(
            service
                .latest("tenant_b", "owner", &context, "entity_a")
                .await?
                .is_none()
        );
        Ok(())
    }
}
