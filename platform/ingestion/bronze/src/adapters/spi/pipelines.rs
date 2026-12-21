//! Loads published definitions through the typed Registry gRPC boundary.

use anyhow::{Context, Result, ensure};
use galadril_registry::grpc::RegistryClient;
use galadril_registry::proto;

use crate::domain::ports::{
    PipelineCatalog, PipelineIdentity, PublishedPipeline,
    validate_pipeline_tenant,
};

const PUBLISHED_PIPELINES_LIMIT: u32 = 100;

/// Tenant-scoped pipeline catalogue backed exclusively by Registry.
pub struct RegistryPipelineCatalog {
    client: RegistryClient,
}

impl RegistryPipelineCatalog {
    /// Creates a catalogue that validates each requested tenant with Registry.
    pub fn new(client: RegistryClient) -> Self {
        Self { client }
    }
}

#[async_trait::async_trait]
impl PipelineCatalog for RegistryPipelineCatalog {
    fn authorize_tenant(&self, tenant_id: &str) -> Result<()> {
        validate_pipeline_tenant(tenant_id)
    }

    async fn published(
        &self,
        tenant_id: &str,
    ) -> Result<Vec<PublishedPipeline>> {
        decode_complete_catalog(tenant_id, self.page(tenant_id).await?)
    }

    async fn pinned(
        &self,
        pin: &PipelineIdentity,
    ) -> Result<PublishedPipeline> {
        decode_pin(pin, self.page(pin.tenant_id()).await?)
    }
}

impl RegistryPipelineCatalog {
    async fn page(&self, tenant_id: &str) -> Result<Vec<proto::Pipeline>> {
        self.authorize_tenant(tenant_id)?;
        let mut client = self.client.clone();
        let validation = client
            .validate_tenants(proto::ValidateTenantsRequest {
                tenant_ids: vec![tenant_id.to_owned()],
            })
            .await
            .context("Registry tenant validation failed")?
            .into_inner();
        ensure!(
            validation.tenants.first().is_some_and(
                |tenant| tenant.exists && tenant.tenant_id == tenant_id
            ),
            "Pipeline tenant is unavailable"
        );
        let pipelines = client
            .list_published_pipelines(proto::ListPublishedPipelinesRequest {
                tenant_id: tenant_id.to_owned(),
                limit: PUBLISHED_PIPELINES_LIMIT,
            })
            .await
            .context("Registry published pipeline request failed")?
            .into_inner()
            .pipelines;
        Ok(pipelines)
    }
}

/// Match Vision's bounded deployment window without inferring any route from
/// the absence of other pipelines outside that window.
fn decode_pin(
    pin: &PipelineIdentity,
    page: Vec<proto::Pipeline>,
) -> Result<PublishedPipeline> {
    ensure!(
        page.len() <= PUBLISHED_PIPELINES_LIMIT as usize,
        "Registry publication limit exceeded"
    );
    pin.select(
        page.into_iter()
            .map(|p| decode_publication(pin.tenant_id(), p))
            .collect::<Result<_>>()?,
    )
}

fn decode_complete_catalog(
    tenant_id: &str,
    pipelines: Vec<proto::Pipeline>,
) -> Result<Vec<PublishedPipeline>> {
    // Registry caps the response without reporting whether it was truncated.
    ensure!(
        pipelines.len() < PUBLISHED_PIPELINES_LIMIT as usize,
        "Registry response reached the published pipeline limit"
    );
    pipelines
        .into_iter()
        .map(|pipeline| decode_publication(tenant_id, pipeline))
        .collect()
}

/// Converts the runtime view into the coordinates forwarded to Vision.
///
/// The Registry list-published endpoint sets the view's head revision to the
/// compiled runtime revision, independently of any working draft.
fn decode_publication(
    tenant_id: &str,
    pipeline: proto::Pipeline,
) -> Result<PublishedPipeline> {
    ensure!(pipeline.deleted_at_ms.is_none(), "Retired pipeline");
    let identity = PipelineIdentity::new(
        tenant_id,
        &pipeline.pipeline_id,
        &pipeline.head_revision_id,
    )?;
    let definition = String::from_utf8(pipeline.definition_json)
        .context("Registry returned invalid pipeline JSON encoding")?;

    Ok(PublishedPipeline {
        identity,
        definition,
    })
}

#[cfg(test)]
mod tests {
    use galadril_registry::grpc::registry_client;

    use super::*;

    #[test]
    fn refuses_a_catalogue_at_its_unmarked_limit() -> Result<()> {
        let publication = proto::Pipeline {
            pipeline_id: "daily".into(),
            head_revision_id: "revision_1".into(),
            definition_json: b"{}".to_vec(),
            ..Default::default()
        };
        let limit = PUBLISHED_PIPELINES_LIMIT as usize;
        assert_eq!(
            decode_complete_catalog(
                "tenant",
                vec![publication.clone(); limit - 1],
            )?
            .len(),
            limit - 1
        );
        assert!(
            decode_complete_catalog("tenant", vec![publication; limit])
                .is_err()
        );
        Ok(())
    }

    #[test]
    fn only_a_unique_live_pin_can_use_a_full_page() -> Result<()> {
        let pin = PipelineIdentity::new("tenant", "daily", "revision_1")?;
        let selected = proto::Pipeline {
            pipeline_id: "daily".into(),
            head_revision_id: "revision_1".into(),
            definition_json: b"{}".to_vec(),
            ..Default::default()
        };
        let mut page: Vec<_> = (0..99)
            .map(|i| proto::Pipeline {
                pipeline_id: format!("pipeline_{i}"),
                ..selected.clone()
            })
            .collect();
        page.push(selected.clone());
        assert_eq!(decode_pin(&pin, page.clone())?.identity, pin);
        let stale = PipelineIdentity::new("tenant", "daily", "revision_2")?;
        assert!(decode_pin(&stale, page.clone()).is_err());
        let absent = PipelineIdentity::new("tenant", "hidden", "revision_1")?;
        assert!(decode_pin(&absent, page.clone()).is_err());
        page.push(selected.clone());
        assert!(decode_pin(&pin, page).is_err());
        assert!(decode_pin(&pin, vec![selected; 2]).is_err());
        Ok(())
    }

    #[test]
    fn runtime_views_preserve_the_revision_and_require_utf8() -> Result<()> {
        let pipeline = decode_publication(
            "tenant",
            proto::Pipeline {
                pipeline_id: "daily".into(),
                head_revision_id: "revision_1".into(),
                definition_json: b"{}".to_vec(),
                ..Default::default()
            },
        )?;

        assert_eq!(
            pipeline.identity.execution_identity(),
            "tenant/daily/revision_1"
        );
        assert_eq!(pipeline.definition, "{}");

        assert!(
            decode_publication(
                "tenant",
                proto::Pipeline {
                    pipeline_id: "daily".into(),
                    head_revision_id: "revision_1".into(),
                    definition_json: vec![0xff],
                    ..Default::default()
                }
            )
            .is_err()
        );
        Ok(())
    }

    #[tokio::test]
    async fn tenant_boundary_rejects_paths_and_untrusted_context() -> Result<()>
    {
        let client = registry_client("http://127.0.0.1:50052")?;
        let catalog = RegistryPipelineCatalog::new(client);

        for tenant in [
            "",
            " tenant_a",
            "tenant_a/tenant_b",
            "tenant_a%2Ftenant_b",
            "..",
        ] {
            assert!(catalog.authorize_tenant(tenant).is_err());
        }
        assert!(catalog.published("tenant/foreign").await.is_err());
        assert!(catalog.authorize_tenant("tenant_A-1").is_ok());
        assert!(catalog.authorize_tenant("tenant_b").is_ok());
        Ok(())
    }
}
