//! Single-anchor knowledge queries for an active, immutable plugin revision.
//!
//! The signed locator authorizes nothing. Keep the closure and authorizations
//! request-local and return neither a partial partition nor a filtered proof.

mod custody;
mod live;
mod projection;
mod solve;
#[cfg(test)]
mod tests;

use anyhow::{Context, Result, ensure};
use custody::{History, Receipt, Selector};
use galadril_ontology::Name;
use galadril_ontology::instance::Instance;
use live::Live;
use serde::Deserialize;
use serde_json::{Value, json};
use tokio::sync::Semaphore;

use super::super::GolService;
use super::super::receipts::ReceiptSigner;
use crate::application::ports::instances::{InstanceScope, InstanceStore};
use crate::application::usecases::instances::Installation;
use crate::application::usecases::pengolo::Principal;

/// A query may select an atom, never provide the rules or premises.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Question {
    pub(crate) instance_id: String,
    program: String,
    predicate: String,
    arguments: Vec<String>,
    #[serde(default, deserialize_with = "present_token")]
    proof: Option<String>,
    #[serde(default, deserialize_with = "present_token")]
    previous_proof: Option<String>,
}

fn present_token<'de, D: serde::Deserializer<'de>>(
    source: D,
) -> Result<Option<String>, D::Error> {
    let value = String::deserialize(source)?;
    if !(1..=1024).contains(&value.len()) {
        return Err(serde::de::Error::custom("Invalid proof"));
    }
    Ok(Some(value))
}

impl Question {
    fn validate(&self) -> Result<Name> {
        ensure!(
            self.proof.is_none() || self.previous_proof.is_none(),
            "Ambiguous recovery"
        );
        ensure!(
            (1..=8).contains(&self.arguments.len()) &&
                self.program.len() <= 64 &&
                self.predicate.len() <= 64 &&
                self.arguments.iter().all(|arg| arg.len() <= 64),
            "Invalid question"
        );
        Ok(self.program.parse()?)
    }

    async fn answer(
        &self,
        signer: &ReceiptSigner,
        history: &History,
        gate: &dyn solve::Gate,
        admitted: &solve::Admission,
    ) -> Result<Value> {
        let row = history.rows.last().context("No active anchor")?;
        let (status, mut receipt) =
            solve::solve(admitted, gate, history, self).await?;
        gate.persist(admitted, &mut receipt).await?;
        gate.recheck(admitted).await?;
        let proof = match &self.proof {
            Some(token) => token.clone(),
            None => {
                let token = receipt.seal(signer, &row.tenant_id)?;
                // Publication may have waited on a replica lock and durable
                // writes. The pre-publication decision cannot release bytes.
                gate.recheck(admitted).await?;
                token
            },
        };
        Ok(json!({
            "status":status,
            "revision":row.revision.to_string(),
            "proof":proof,
            "certificate":receipt.certificate,
        }))
    }

    async fn history(
        &self,
        signer: &ReceiptSigner,
        scope: &InstanceScope,
        store: &dyn InstanceStore,
        selector: Selector,
        row: &Instance,
    ) -> Result<History> {
        let Some(token) = self.proof.as_ref().or(self.previous_proof.as_ref())
        else {
            return History::new(vec![row.clone()], row, selector, None);
        };
        let custody = Receipt::open(signer, &scope.tenant_id, token)?;
        let first = custody.first(
            selector,
            row.revision,
            self.previous_proof.is_some(),
        )?;
        let rows = store
            .revisions(scope, &row.instance_id, first, row.revision)
            .await?;
        History::new(rows, row, selector, Some(custody))
    }
}

impl GolService {
    /// Evaluate only observations from the authoritative active ledger head.
    /// The caller checks the release, scope and head again before disclosure.
    ///
    /// # Errors
    ///
    /// Rejects inaccessible premises, stale pins, incomplete history,
    /// malformed proofs and unavailable custody without producing an answer.
    pub(crate) async fn instance_knowledge(
        &self,
        actor: &Principal<'_>,
        installation: &Installation,
        scope: &InstanceScope,
        store: &dyn InstanceStore,
        row: &Instance,
        question: &Question,
    ) -> Result<Value> {
        static CAPACITY: Semaphore = Semaphore::const_new(8);
        let _slot = CAPACITY.try_acquire().context("Knowledge capacity")?;
        let name = question.validate()?;
        let signer = self
            .backend()?
            .signer
            .as_ref()
            .filter(|signer| signer.detached())
            .context("Unavailable custody")?;
        let selector =
            Selector::bind(actor.user, installation, row, question)?;
        let history = question
            .history(signer, scope, store, selector, row)
            .await?;
        let gate = Live {
            service: self,
            actor,
            scope,
            store,
            history: &history,
            name,
        };
        let admitted = gate.admit().await?;
        question.answer(signer, &history, &gate, &admitted).await
    }
}
