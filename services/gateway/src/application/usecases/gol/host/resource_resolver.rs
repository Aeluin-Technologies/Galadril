//! Keeps the Registry-approved resource resolver private to the GOL lease.

use anyhow::{Context, Result, ensure};
use galadril_registry::proto::{GolBinding, PublishedResourceResolver};

use super::RuntimeRequest;
use crate::application::ports::capability_activation::parse_activation_revision;

/// An exact, already-published resolver role. This pin does not authorize an
/// effect or provide a destination address.
#[derive(Clone, PartialEq)]
pub(super) struct ResourceResolverPin(PublishedResourceResolver);

impl ResourceResolverPin {
    /// Validates the approved role against the requested root calculation.
    pub(super) fn capture(
        request: &RuntimeRequest,
        binding: &GolBinding,
    ) -> Result<Option<Self>> {
        let Some(role) = &binding.resource_resolver else {
            return Ok(None);
        };
        let release = role
            .release
            .as_ref()
            .context("Published resource resolver release unavailable")?;
        ensure!(
            role.tenant_id == request.tenant_id &&
                role.pipeline_id == request.pipeline_id &&
                role.pipeline_revision_id == request.pipeline_revision_id &&
                role.block_id == request.block_id &&
                !role.capability_id.is_empty() &&
                role.capability_id.len() <= 128 &&
                !role.capability_version.is_empty() &&
                role.capability_version.len() <= 64 &&
                parse_activation_revision(&role.activation_revision)
                    .is_some() &&
                canonical_digest(&role.publication_sha256) &&
                canonical_digest(&release.artifact_sha256) &&
                release.projection_version == 1 &&
                valid_workload_alias(&release.workload_alias) &&
                !release.transfer_symbol.is_empty() &&
                release.transfer_symbol.len() <= 512 &&
                binding.symbols.contains(&release.transfer_symbol),
            "Published resource resolver scope unavailable"
        );
        Ok(Some(Self(role.clone())))
    }

    /// Retains the exact role across live Registry reauthorization, including
    /// absence of a role on older publications.
    pub(super) fn matches(
        pinned: Option<&Self>,
        binding: &GolBinding,
    ) -> bool {
        pinned.map(|pin| &pin.0) == binding.resource_resolver.as_ref()
    }
}

fn canonical_digest(value: &str) -> bool {
    value.len() == 64 &&
        value.bytes().all(|byte| {
            byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)
        })
}

fn valid_workload_alias(value: &str) -> bool {
    value.len() <= 64 &&
        value.as_bytes().first().is_some_and(u8::is_ascii_lowercase) &&
        value.bytes().all(|byte| {
            byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-'
        })
}

#[cfg(test)]
mod tests {
    use galadril_registry::proto::ResourceResolverBinding;
    use uuid::Uuid;

    use super::*;

    fn published() -> (RuntimeRequest, GolBinding) {
        let request = RuntimeRequest {
            tenant_id: "fixture".into(),
            pipeline_id: "pipeline".into(),
            pipeline_revision_id: "a".repeat(32),
            block_id: "lookup".into(),
            source_object_id: "raw:fixture/source".into(),
            admission: "b".repeat(32),
            metadata_target: None,
            projection_publication_sha256: None,
        };
        let target = "fixture.ontology::Entry";
        let binding = GolBinding {
            symbols: vec![target.into()],
            resource_resolver: Some(PublishedResourceResolver {
                tenant_id: request.tenant_id.clone(),
                pipeline_id: request.pipeline_id.clone(),
                pipeline_revision_id: request.pipeline_revision_id.clone(),
                block_id: request.block_id.clone(),
                capability_id: "fixture.retrieval.lookup".into(),
                capability_version: "1.0.0".into(),
                activation_revision: Uuid::new_v4().to_string(),
                publication_sha256: "c".repeat(64),
                release: Some(ResourceResolverBinding {
                    artifact_sha256: "d".repeat(64),
                    workload_alias: "fixture-resolver".into(),
                    transfer_symbol: target.into(),
                    projection_version: 1,
                }),
            }),
            ..Default::default()
        };
        (request, binding)
    }

    #[test]
    fn resource_resolver_pin_rejects_reactivation_and_removal() -> Result<()> {
        let (request, mut binding) = published();
        let pin = ResourceResolverPin::capture(&request, &binding)?
            .context("Missing approved fixture pin")?;
        assert!(ResourceResolverPin::matches(Some(&pin), &binding));

        let mut substituted = binding.clone();
        let role =
            binding.resource_resolver.as_mut().context("Missing role")?;
        role.activation_revision = Uuid::new_v4().to_string();
        assert!(!ResourceResolverPin::matches(Some(&pin), &binding));

        let release = substituted
            .resource_resolver
            .as_mut()
            .and_then(|role| role.release.as_mut())
            .context("Missing approved fixture release")?;
        release.artifact_sha256 = "e".repeat(64);
        assert!(!ResourceResolverPin::matches(Some(&pin), &substituted));

        binding.resource_resolver = None;
        assert!(!ResourceResolverPin::matches(Some(&pin), &binding));
        assert!(ResourceResolverPin::matches(None, &binding));
        Ok(())
    }

    #[test]
    fn resource_resolver_pin_rejects_foreign_scope_and_unbound_symbol()
    -> Result<()> {
        let (mut request, mut binding) = published();
        request.tenant_id = "other-tenant".into();
        assert!(ResourceResolverPin::capture(&request, &binding).is_err());
        request.tenant_id = "fixture".into();
        request.block_id = "other-block".into();
        assert!(ResourceResolverPin::capture(&request, &binding).is_err());
        request.block_id = "lookup".into();

        let role =
            binding.resource_resolver.as_mut().context("Missing role")?;
        let release = role.release.as_mut().context("Missing release")?;
        release.transfer_symbol = "fixture.ontology::Unbound".into();
        assert!(ResourceResolverPin::capture(&request, &binding).is_err());
        Ok(())
    }
}
