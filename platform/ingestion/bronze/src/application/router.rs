//! Tenant-scoped published pipeline routing and bounded compiled-rule caching.

use std::sync::Arc;
use std::time::Duration;

use anyhow::{Context, Result, anyhow, bail, ensure};
use moka::future::Cache;
use regex::{Regex, RegexBuilder};
use tokio::time::timeout;

use crate::application::pipeline::parse_tenant_pipeline;
use crate::domain::permits::DeliveryPermit;
use crate::domain::ports::{
    PipelineCatalog, PipelineIdentity, PublishedAvro, validate_pipeline_tenant,
};

/// Final destination attributes for a matched storage object.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ResolvedRoute {
    /// Immutable tenant pipeline publication selected by this route.
    pub identity: PipelineIdentity,
    /// Stable tenant-configured source identifier.
    pub source_id: String,
    /// Destination queue for validated records.
    pub topic: String,
    /// Avro structure mapping.
    pub schema_path: Option<String>,
    /// Immutable Avro writer installed for a versioned plugin source.
    pub published_schema: Option<PublishedAvro>,
    /// Payload extraction strategy.
    pub parser: String,
    /// Source class used for sensor-aware lineage.
    pub source_kind: String,
    /// Optional physical sensor identifier.
    pub sensor_id: Option<String>,
    /// Optional physical sensor type.
    pub sensor_type: Option<String>,
    /// Optional capture device identifier.
    pub device_id: Option<String>,
}

/// Routing decision from an admitted tenant's complete publication catalogue.
#[derive(Debug)]
pub enum EventRoutes {
    /// One or more published sources match the storage event.
    Matched(Vec<ResolvedRoute>),
    /// The catalogue was available and no published source matches.
    NoMatch,
}

/// Compiled regex mapped to routing parameters.
#[derive(Debug, Clone)]
struct PipelineRule {
    /// Executable matcher.
    regex: Regex,
    /// Associated output state.
    route: ResolvedRoute,
    group_id: Option<String>,
    content_types: Vec<String>,
}

/// Cached tenant state containing all compiled source limits.
#[derive(Debug, Clone)]
struct TenantRules {
    rules: Vec<PipelineRule>,
}

#[derive(Debug, Clone)]
enum TenantCacheState {
    Active(Arc<TenantRules>),
    InvalidConfig(String),
}

/// Directs incoming events to tenant-specific execution chains.
pub struct PipelineRouter {
    storage: Box<dyn PipelineCatalog>,
    cache: Cache<String, TenantCacheState>,
}

impl PipelineRouter {
    /// Mounts the concurrent cache engine.
    pub fn new(storage: Box<dyn PipelineCatalog>, max_capacity: u64) -> Self {
        let cache = Cache::builder()
            .max_capacity(max_capacity)
            .time_to_live(Duration::from_secs(5))
            .build();

        Self { storage, cache }
    }

    /// Resolves test routes without a declared media type.
    ///
    /// # Errors
    ///
    /// Propagates the validation, lookup and ambiguity errors of
    /// [`Self::resolve_event_routes`].
    #[cfg(test)]
    pub async fn resolve_routes(
        &self,
        tenant: &str,
        s3_key: &str,
    ) -> Result<Vec<ResolvedRoute>> {
        match self.resolve_event_routes(tenant, s3_key, "").await? {
            EventRoutes::Matched(routes) => Ok(routes),
            EventRoutes::NoMatch => Ok(Vec::new()),
        }
    }

    /// Returns all matching publications for the trusted storage coordinates
    /// and media type.
    ///
    /// # Errors
    ///
    /// Returns an error if access or configuration validation fails, rules
    /// cannot be loaded, or a pipeline identity has conflicting matches.
    pub async fn resolve_event_routes(
        &self,
        tenant: &str,
        s3_key: &str,
        content_type: &str,
    ) -> Result<EventRoutes> {
        self.select(tenant, s3_key, content_type, None).await
    }

    /// Re-read the unique source for an admitted object without cache reuse.
    ///
    /// # Errors
    ///
    /// Rejects stale pins, ambiguous matches and unavailable publications.
    pub async fn admitted(
        &self,
        tenant: &str,
        key: &str,
        media: &str,
        pin: &DeliveryPermit,
    ) -> Result<ResolvedRoute> {
        let EventRoutes::Matched(mut routes) =
            self.select(tenant, key, media, Some(pin)).await?
        else {
            bail!("Admitted deployment unavailable");
        };
        ensure!(routes.len() == 1, "Ambiguous admitted source");
        routes.pop().context("Missing admitted source")
    }

    async fn select(
        &self,
        tenant: &str,
        s3_key: &str,
        content_type: &str,
        pin: Option<&DeliveryPermit>,
    ) -> Result<EventRoutes> {
        validate_pipeline_tenant(tenant)?;
        let tenant_key = s3_key
            .strip_prefix(tenant)
            .and_then(|key| key.strip_prefix('/'));
        ensure!(
            tenant_key.is_some_and(|key| !key.is_empty()),
            "Object key does not belong to the routing tenant"
        );
        self.storage.authorize_tenant(tenant)?;
        // A catalog TTL is unsuitable for an irreversible delivery. Reload
        // the pinned source so retired capabilities cannot use warm entries.
        let cache_state = if pin.is_some() {
            timeout(
                Duration::from_secs(10),
                self.fetch_tenant_rules(tenant, pin),
            )
            .await??
        } else {
            self
            .cache
            .try_get_with(tenant.to_string(), async {
                timeout(Duration::from_secs(10), self.fetch_tenant_rules(tenant,None))
                    .await
                    .map_err(|_| anyhow!("Timeout reached while loading rules for tenant {tenant}"))?
            })
            .await
            .map_err(|e| anyhow!("Failed to initialize routing state for tenant {tenant}: {e}"))?
        };

        let rules = match cache_state {
            TenantCacheState::Active(rules) => rules,
            TenantCacheState::InvalidConfig(err) => {
                bail!("Tenant configuration is invalid: {err}")
            },
        };

        let mut matches: Vec<&ResolvedRoute> = Vec::new();
        let group = tenant_key
            .and_then(|key| key.strip_prefix("raw/"))
            .and_then(|key| key.split_once('/'))
            .map(|(group, _)| group);
        let media_type =
            content_type.split(';').next().unwrap_or_default().trim();
        let media_type = valid_media_type(media_type).then_some(media_type);

        for rule in &rules.rules {
            if !rule
                .group_id
                .as_deref()
                .is_none_or(|expected| Some(expected) == group) ||
                !rule.regex.is_match(s3_key)
            {
                continue;
            }
            if !rule.content_types.is_empty() {
                let media_type = media_type.ok_or_else(|| {
                    anyhow!(
                        "Finalized object media type is required for routing"
                    )
                })?;
                if !rule
                    .content_types
                    .iter()
                    .any(|expected| expected.eq_ignore_ascii_case(media_type))
                {
                    continue;
                }
            }
            if !matches.contains(&&rule.route) {
                matches.push(&rule.route);
            }
        }

        if matches.is_empty() {
            return Ok(EventRoutes::NoMatch);
        }

        for (index, route) in matches.iter().enumerate() {
            if matches.iter().skip(index + 1).any(|candidate| {
                candidate.identity == route.identity && candidate != route
            }) {
                bail!(
                    "Ambiguous routing constraint within pipeline {}",
                    route.identity.execution_identity()
                );
            }
        }
        let mut resolved: Vec<ResolvedRoute> =
            matches.into_iter().cloned().collect();
        resolved.sort_by(|left, right| {
            (left.identity.pipeline_id(), left.identity.revision_id()).cmp(&(
                right.identity.pipeline_id(),
                right.identity.revision_id(),
            ))
        });
        Ok(EventRoutes::Matched(resolved))
    }

    /// Flushes tenant references triggering a full reload on next access.
    pub async fn invalidate_tenant(&self, tenant: &str) {
        self.cache.remove(tenant).await;
        tracing::info!(
            event.name = "pipeline.cache.invalidated",
            %tenant,
            "tenant pipeline cache invalidated"
        );
    }

    /// Compiles only database-published definitions for the requested tenant.
    async fn fetch_tenant_rules(
        &self,
        tenant: &str,
        pin: Option<&DeliveryPermit>,
    ) -> Result<TenantCacheState> {
        let definitions = if let Some(permit) = pin {
            let identity = PipelineIdentity::new(
                tenant,
                &permit.pipeline_id,
                &permit.revision_id,
            )?;
            vec![self.storage.pinned(&identity).await?]
        } else {
            self.storage.published(tenant).await?
        };
        let mut compiled_rules = Vec::new();
        for published in definitions {
            if published.identity.tenant_id() != tenant {
                bail!("Published pipeline tenant capability mismatch");
            }
            if pin.is_some_and(|p| {
                published.identity.pipeline_id() != p.pipeline_id ||
                    published.identity.revision_id() != p.revision_id
            }) {
                continue;
            }
            if published.definition.len() > 5 * 1024 * 1024 {
                bail!(
                    "Published pipeline exceeds maximum allowed size of 5MB"
                );
            }
            let config = parse_tenant_pipeline(&published.definition)?;
            for source in config.sources {
                if pin.is_some_and(|p| source.id != p.source_id) {
                    continue;
                }
                let published_schema = match (
                    source.source_schema,
                    source.source_schema_document,
                ) {
                    (Some(identity), Some(document)) => Some(
                        PublishedAvro::from_publication(identity, document)?,
                    ),
                    (None, None) => None,
                    _ => bail!("Incomplete published source schema"),
                };
                if source.group_id.as_deref().is_some_and(|value| {
                    value.is_empty() ||
                        value.len() > 64 ||
                        !value.bytes().all(|byte| {
                            byte.is_ascii_alphanumeric() ||
                                byte == b'_' ||
                                byte == b'-'
                        })
                }) || source.content_types.len() > 16 ||
                    source
                        .content_types
                        .iter()
                        .any(|value| !valid_media_type(value))
                {
                    bail!("Invalid source ingestion filters");
                }
                let mut builder = RegexBuilder::new(&source.match_pattern);
                builder.size_limit(10 * 1024 * 1024);
                builder.dfa_size_limit(10 * 1024 * 1024);

                let regex = match builder.build() {
                    Ok(r) => r,
                    Err(e) => {
                        return Ok(TenantCacheState::InvalidConfig(format!(
                            "Invalid or overly complex regex '{}' in source '{}' for tenant {tenant}: {e}",
                            source.match_pattern, source.id
                        )));
                    },
                };

                compiled_rules.push(PipelineRule {
                    regex,
                    group_id: source.group_id,
                    content_types: source.content_types,
                    route: ResolvedRoute {
                        identity: published.identity.clone(),
                        source_id: source.id,
                        topic: source.topic,
                        schema_path: source.schema_path,
                        published_schema,
                        parser: source.parser,
                        source_kind: source.source_kind,
                        sensor_id: source.sensor_id,
                        sensor_type: source.sensor_type,
                        device_id: source.device_id,
                    },
                });
            }
        }

        tracing::info!(
            event.name = "pipeline.rules.loaded",
            %tenant,
            count = compiled_rules.len(),
            "tenant pipeline rules loaded into cache"
        );
        Ok(TenantCacheState::Active(Arc::new(TenantRules {
            rules: compiled_rules,
        })))
    }
}

fn valid_media_type(media_type: &str) -> bool {
    let token = |value: &str| {
        !value.is_empty() &&
            value.bytes().all(|byte| {
                byte.is_ascii_alphanumeric() ||
                    b"!#$%&'*+-.^_`|~".contains(&byte)
            })
    };
    media_type.len() <= 128 &&
        media_type
            .split_once('/')
            .is_some_and(|(kind, subtype)| token(kind) && token(subtype))
}

#[cfg(test)]
mod tests {

    use super::*;
    use crate::domain::ports::{
        PipelineCatalog, PipelineIdentity, PublishedPipeline,
    };

    struct Catalog;

    #[async_trait::async_trait]
    impl PipelineCatalog for Catalog {
        fn authorize_tenant(&self, tenant: &str) -> Result<()> {
            if tenant == "tenant_a" {
                Ok(())
            } else {
                bail!("tenant capability unavailable")
            }
        }

        async fn published(
            &self,
            tenant: &str,
        ) -> Result<Vec<PublishedPipeline>> {
            if tenant == "tenant_a" {
                Ok(vec![PublishedPipeline {
                    identity: PipelineIdentity::new(
                        tenant, "daily", "revision_a",
                    )?,
                    definition: r#"{"sources":[{"id":"images","topic":"raw","match_pattern":"^tenant_a/images/","parser":"image","source_kind":"camera"}]}"#.to_owned(),
                }])
            } else {
                Ok(Vec::new())
            }
        }
    }

    #[tokio::test]
    async fn published_routes_are_isolated_and_invalid_tenants_fail()
    -> Result<()> {
        let router = PipelineRouter::new(Box::new(Catalog), 10);
        assert_eq!(
            router
                .resolve_routes("tenant_a", "tenant_a/images/a.jpg")
                .await?
                .first()
                .context("route is missing")?
                .source_id,
            "images"
        );
        assert!(
            router
                .resolve_routes("tenant_b", "tenant_a/images/a.jpg")
                .await
                .is_err()
        );
        assert!(
            router
                .resolve_routes(
                    "tenant_a/../tenant_b",
                    "tenant_a/images/a.jpg"
                )
                .await
                .is_err()
        );
        Ok(())
    }

    struct FullPage;

    #[async_trait::async_trait]
    impl PipelineCatalog for FullPage {
        fn authorize_tenant(&self, tenant: &str) -> Result<()> {
            validate_pipeline_tenant(tenant)
        }

        async fn published(&self, _: &str) -> Result<Vec<PublishedPipeline>> {
            bail!("Cannot infer from a partial catalogue")
        }

        async fn pinned(
            &self,
            pin: &PipelineIdentity,
        ) -> Result<PublishedPipeline> {
            SharedSourceCatalog.pinned(pin).await
        }
    }

    #[tokio::test]
    async fn only_an_explicit_matching_permit_routes_on_a_full_page()
    -> Result<()> {
        let router = PipelineRouter::new(Box::new(FullPage), 10);
        let key = "tenant_a/images/a.jpg";
        assert!(router.resolve_routes("tenant_a", key).await.is_err());
        let mut pin = DeliveryPermit {
            pipeline_id: "daily".into(),
            revision_id: "revision_a".into(),
            source_id: "images".into(),
            gol_admission: "proof".into(),
        };
        let route =
            router.admitted("tenant_a", key, "image/jpeg", &pin).await?;
        assert_eq!(route.identity.pipeline_id(), "daily");
        pin.source_id = "other".into();
        assert!(
            router
                .admitted("tenant_a", key, "image/jpeg", &pin)
                .await
                .is_err()
        );
        pin.source_id = "images".into();
        pin.revision_id = "revision_b".into();
        assert!(
            router
                .admitted("tenant_a", key, "image/jpeg", &pin)
                .await
                .is_err()
        );
        Ok(())
    }

    struct SharedSourceCatalog;

    #[async_trait::async_trait]
    impl PipelineCatalog for SharedSourceCatalog {
        fn authorize_tenant(&self, _: &str) -> Result<()> {
            Ok(())
        }

        async fn published(
            &self,
            tenant: &str,
        ) -> Result<Vec<PublishedPipeline>> {
            let definition = r#"{"sources":[{"id":"images","topic":"raw","match_pattern":"^tenant_a/images/","parser":"image","source_kind":"camera"}]}"#;
            Ok(vec![
                PublishedPipeline {
                    identity: PipelineIdentity::new(
                        tenant,
                        "daily",
                        "revision_a",
                    )?,
                    definition: definition.to_owned(),
                },
                PublishedPipeline {
                    identity: PipelineIdentity::new(
                        tenant,
                        "archive",
                        "revision_b",
                    )?,
                    definition: definition.to_owned(),
                },
            ])
        }
    }

    #[tokio::test]
    async fn shared_sources_preserve_each_immutable_pipeline() -> Result<()> {
        let router = PipelineRouter::new(Box::new(SharedSourceCatalog), 10);

        let routes = router
            .resolve_routes("tenant_a", "tenant_a/images/a.jpg")
            .await?;
        assert_eq!(routes.len(), 2);
        assert_eq!(
            routes
                .first()
                .context("archive route is missing")?
                .identity
                .pipeline_id(),
            "archive"
        );
        assert_eq!(
            routes
                .get(1)
                .context("daily route is missing")?
                .identity
                .pipeline_id(),
            "daily"
        );
        assert!(
            routes
                .iter()
                .all(|route| route.identity.tenant_id() == "tenant_a")
        );
        Ok(())
    }

    struct BrokenCatalog;

    struct MailCatalog;

    #[async_trait::async_trait]
    impl PipelineCatalog for MailCatalog {
        fn authorize_tenant(&self, _: &str) -> Result<()> {
            Ok(())
        }

        async fn published(
            &self,
            tenant: &str,
        ) -> Result<Vec<PublishedPipeline>> {
            Ok(vec![PublishedPipeline {
                identity: PipelineIdentity::new(tenant, "mail", "revision")?,
                definition: r#"{"sources":[{"id":"mail","topic":"raw","match_pattern":".*","parser":"text","group_id":"email","content_types":["text/plain"],"source_kind":"email"}]}"#.to_owned(),
            }])
        }
    }

    #[tokio::test]
    async fn semantic_source_filters_do_not_confuse_all_text_with_email()
    -> Result<()> {
        let router = PipelineRouter::new(Box::new(MailCatalog), 10);
        let routes = router
            .resolve_event_routes(
                "tenant_a",
                "tenant_a/raw/email/message.txt",
                "text/plain; charset=utf-8",
            )
            .await?;
        let EventRoutes::Matched(routes) = routes else {
            bail!("mail route missing");
        };
        assert_eq!(
            routes.first().context("mail route missing")?.source_kind,
            "email"
        );
        for (key, media) in [
            ("tenant_a/raw/default/document.txt", "text/plain"),
            ("tenant_a/raw/email/photo.jpg", "image/jpeg"),
        ] {
            assert!(matches!(
                router.resolve_event_routes("tenant_a", key, media).await?,
                EventRoutes::NoMatch
            ));
        }
        assert!(
            router
                .resolve_event_routes(
                    "tenant_a",
                    "tenant_b/raw/email/message.txt",
                    "text/plain",
                )
                .await
                .is_err()
        );
        Ok(())
    }

    #[tokio::test]
    async fn unknown_media_type_cannot_rule_out_a_matching_source()
    -> Result<()> {
        let router = PipelineRouter::new(Box::new(MailCatalog), 10);
        assert!(
            router
                .resolve_event_routes(
                    "tenant_a",
                    "tenant_a/raw/email/message.txt",
                    "",
                )
                .await
                .is_err()
        );
        assert!(matches!(
            router
                .resolve_event_routes(
                    "tenant_a",
                    "tenant_a/raw/unrelated/message.txt",
                    "",
                )
                .await?,
            EventRoutes::NoMatch
        ));
        Ok(())
    }

    #[async_trait::async_trait]
    impl PipelineCatalog for BrokenCatalog {
        fn authorize_tenant(&self, _: &str) -> Result<()> {
            Ok(())
        }

        async fn published(&self, _: &str) -> Result<Vec<PublishedPipeline>> {
            bail!("database unavailable")
        }
    }

    #[tokio::test]
    async fn unavailable_database_fails_closed() {
        let router = PipelineRouter::new(Box::new(BrokenCatalog), 10);
        assert!(
            router
                .resolve_routes("tenant_a", "tenant_a/images/a.jpg")
                .await
                .is_err()
        );
    }
}
