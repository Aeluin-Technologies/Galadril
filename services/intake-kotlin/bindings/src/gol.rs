//! Check Gateway's projection without fetching protected source or policy.
//! Gateway owns live IFC and instance checks. These coordinates can reject
//! a grant, but possession of them cannot authorize a transfer.

use anyhow::{Context, Result, ensure};
use galadril_ingestion_bronze::adapters::spi::permits::GatewayPermits;
use galadril_ingestion_bronze::domain::permits::{
    DeliveryPermit, PermitPhase, PermitRequest,
};
use galadril_ontology::archive::remote::Generation;
use galadril_ontology::{OntologyId, SymbolKey};
use galadril_registry::domain::identity::{valid_revision, valid_tenant};
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Projection {
    tenant: String,
    ontology_id: OntologyId,
    symbol_key: String,
    generation: String,
    source_revision: String,
    block_id: String,
    fingerprint: String,
}

/// Private deployment pin held alongside the read grant for one attempt.
#[derive(Clone, Deserialize, Eq, PartialEq)]
#[serde(try_from = "Projection")]
pub(crate) struct Binding {
    tenant: String,
    symbol: SymbolKey,
    generation: Generation,
    source_revision: String,
    block_id: String,
    fingerprint: String,
}

impl TryFrom<Projection> for Binding {
    type Error = anyhow::Error;

    fn try_from(pin: Projection) -> Result<Self> {
        let (owner, name) = pin
            .symbol_key
            .split_once("::")
            .context("Missing GOL target")?;
        ensure!(
            owner.parse::<OntologyId>()? == pin.ontology_id &&
                valid_tenant(&pin.tenant) &&
                valid_revision(&pin.source_revision) &&
                !pin.block_id.is_empty() &&
                !pin.block_id.contains(char::is_whitespace) &&
                !pin.block_id.contains(char::is_control),
            "Invalid GOL deployment"
        );
        ensure!(
            pin.fingerprint.len() == 64 &&
                pin.fingerprint.bytes().all(|byte| {
                    byte.is_ascii_digit() || matches!(byte, b'a'..=b'f')
                }),
            "Invalid GOL route fingerprint"
        );
        Ok(Self {
            tenant: pin.tenant,
            symbol: SymbolKey::new(pin.ontology_id, name.parse()?),
            generation: pin.generation.parse()?,
            source_revision: pin.source_revision,
            block_id: pin.block_id,
            fingerprint: pin.fingerprint,
        })
    }
}

impl Binding {
    pub(crate) fn validate(
        &self,
        tenant: &str,
        expected: Option<&Self>,
    ) -> Result<()> {
        ensure!(self.tenant == tenant, "Foreign GOL grant");
        ensure!(
            expected.is_none_or(|pin| pin == self),
            "GOL deployment changed"
        );
        Ok(())
    }
}

/// A read establishes the binding. All subsequent grants and receipts must
/// reproduce it, even when their opaque admission locators differ.
///
/// # Errors
/// An inconsistent or unavailable reply leaves the offset unsettled.
pub(crate) async fn authorize(
    gateway: &GatewayPermits,
    request: &PermitRequest<'_>,
    expected: Option<&Binding>,
) -> Result<Option<(DeliveryPermit, Binding)>> {
    ensure!(
        (request.phase == PermitPhase::Read) == expected.is_none(),
        "Missing or unexpected GOL pin"
    );
    let reply = gateway.authorize_bound::<Binding>(request).await?;
    if let Some((_, binding)) = &reply {
        binding.validate(request.tenant, expected)?;
    }
    Ok(reply)
}

#[cfg(test)]
mod tests {
    use serde_json::json;

    use super::*;

    fn projection() -> serde_json::Value {
        json!({
            "tenant": "laboratory",
            "ontology_id": "lab.samples",
            "symbol_key": "lab.samples::Sample",
            "generation": "902bc87324ef4c28912f48eb5480cd0d",
            "source_revision": "a".repeat(64),
            "block_id": "process",
            "fingerprint": "b".repeat(64)
        })
    }

    #[test]
    fn rejects_missing_or_incoherent_projections() -> Result<()> {
        for (field, invalid) in [
            ("tenant", "foreign"),
            ("generation", "902bc87324ef4c28912f48eb5480cd0D"),
            ("ontology_id", "lab.foreign"),
            ("symbol_key", "lab.samples::Bad-Name"),
            ("symbol_key", "lab.samples::Sample.foo"),
            ("symbol_key", "wrong"),
            ("source_revision", "main"),
            ("block_id", ""),
            ("fingerprint", "not-a-digest"),
        ] {
            let mut data = projection();
            *data.get_mut(field).context("fixture")? = json!(invalid);
            let invalid = serde_json::from_value::<Binding>(data)
                .is_ok_and(|pin| pin.validate("laboratory", None).is_ok());
            assert!(!invalid, "{field}");
            let mut missing = projection();
            missing
                .as_object_mut()
                .context("fixture")?
                .remove(field)
                .context("field")?;
            assert!(serde_json::from_value::<Binding>(missing).is_err());
        }
        Ok(())
    }

    #[test]
    fn fresh_receipts_must_preserve_the_entire_read_pin() -> Result<()> {
        let read: Binding = serde_json::from_value(projection())?;
        read.validate("laboratory", None)?;
        read.validate("laboratory", Some(&read))?;
        for (field, replacement) in [
            ("generation", "a".repeat(32)),
            ("symbol_key", "lab.samples::Observation".into()),
            ("source_revision", "b".repeat(64)),
            ("block_id", "alternative".into()),
            ("fingerprint", "a".repeat(64)),
        ] {
            let mut data = projection();
            *data.get_mut(field).context("fixture")? = json!(replacement);
            let alternate: Binding = serde_json::from_value(data)?;
            alternate.validate("laboratory", None)?;
            assert!(alternate.validate("laboratory", Some(&read)).is_err());
        }
        Ok(())
    }

    #[test]
    fn concurrent_decoders_cannot_share_a_tenant_pin() -> Result<()> {
        std::thread::scope(|scope| {
            let mut workers = Vec::new();
            for tenant in ["north", "south", "east", "west"] {
                let mut data = projection();
                *data.get_mut("tenant").context("fixture")? = json!(tenant);
                let encoded = serde_json::to_vec(&data)?;
                workers.push(scope.spawn(move || -> Result<()> {
                    let original: Binding = serde_json::from_slice(&encoded)?;
                    for _ in 0..128 {
                        let reply: Binding = serde_json::from_slice(&encoded)?;
                        reply.validate(tenant, Some(&original))?;
                        let foreign: Binding =
                            serde_json::from_value(projection())?;
                        assert!(
                            foreign
                                .validate("laboratory", Some(&original))
                                .is_err()
                        );
                    }
                    Ok(())
                }));
            }
            for worker in workers {
                worker
                    .join()
                    .map_err(|_| anyhow::anyhow!("Decoder failed"))??;
            }
            Ok(())
        })
    }
}
