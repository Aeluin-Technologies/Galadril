//! An approved release determines which declarations are eligible.
//! Only Gateway chooses a new UUID and the authenticated recipient.
use anyhow::{Result, ensure};

use super::service::{Installation, InstanceService};
use crate::application::usecases::pengolo::Principal;

impl InstanceService {
    /// Reserve a fresh UUID for a declared and currently visible symbol.
    /// No client-provided source, principal, relationship or object ID.
    pub(crate) async fn reserve(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        symbol: &str,
    ) -> Result<String> {
        let session = self.session(actor, installation).await?;
        session.require_symbol(symbol)?;
        let (pin, _) = self
            .authority
            .describe(actor, &session.declaration.ontology_id, symbol)
            .await?;
        session.require_pin(&pin)?;
        ensure!(pin.symbol == symbol, "Unrelated definition");
        session.recheck_release().await?;
        let id = self.authority.reserve(actor, &session.scope, &pin).await?;
        session.recheck_release().await?;
        Ok(id.to_string())
    }
}
