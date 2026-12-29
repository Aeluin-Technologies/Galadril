//! Exact logical scope and durable physical dependencies of a proof.

use anyhow::{Context, Result, ensure};
use base64::Engine as _;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use galadril_ontology::authorization::Flow;
use galadril_ontology::certification::MAX_BYTES;
use galadril_ontology::instance::Instance;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use super::super::super::receipts::ReceiptSigner;
use super::Question;
use crate::application::ports::instances::ProjectionRecovery;
use crate::application::usecases::instances::Installation;

pub(super) fn hash(domain: &[u8], value: &impl Serialize) -> Result<[u8; 32]> {
    let mut digest = Sha256::new();
    digest.update(domain);
    digest.update(serde_json::to_vec(value)?);
    Ok(digest.finalize().into())
}

#[derive(Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Selector {
    pub collection: [u8; 32],
    pub query: [u8; 32],
}

impl Selector {
    pub(super) fn bind(
        user: &str,
        installation: &Installation,
        row: &Instance,
        request: &Question,
    ) -> Result<Self> {
        let collection = hash(
            // Preserve the published browser certificate format. The model
            // channel has its own domain and never accepts a browser proof.
            match request.audience {
                super::Audience::Browser => {
                    b"galadril.knowledge.collection.v1\0"
                },
                super::Audience::Model => {
                    b"galadril.knowledge.llm.extraction.v2\0"
                },
            },
            &(
                &row.tenant_id,
                &row.actor_id,
                &row.installation_id,
                &row.workspace_id,
                &row.instance_id,
                installation,
                &row.definition,
                &request.program,
            ),
        )?;
        let query = hash(
            b"galadril.knowledge.question.v1\0",
            &(collection, user, &request.predicate, &request.arguments),
        )?;
        Ok(Self { collection, query })
    }
}

/// The signed interval names every immutable predecessor. The ledger, not
/// the caller, supplies their values and the head must still be active.
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Receipt {
    selector: Selector,
    first: u64,
    pub(super) last: u64,
    dependencies: [u8; 32],
    execution: [u8; 32],
    pub flow: Flow,
    pub certificate: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub checkpoint: Option<super::projection::Checkpoint>,
}

impl Receipt {
    pub(super) fn open(
        signer: &ReceiptSigner,
        tenant: &str,
        token: &str,
    ) -> Result<Self> {
        let source = signer.open_knowledge(tenant, token)?;
        let value: Self = serde_json::from_slice(&source)?;
        ensure!(value.certificate.len() <= 10972, "Oversized certificate");
        Ok(value)
    }

    pub(super) fn seal(
        &self,
        signer: &ReceiptSigner,
        tenant: &str,
    ) -> Result<String> {
        signer.seal_knowledge(tenant, serde_json::to_vec(self)?)
    }

    /// Bind the independently authenticated envelope, including the entire
    /// immutable interval and the previous execution commitment.
    pub(super) fn commitment(&self) -> Result<[u8; 32]> {
        hash(b"galadril.knowledge.custody.v1\0", self)
    }

    pub(super) fn bytes(&self) -> Result<Vec<u8>> {
        let bytes = URL_SAFE_NO_PAD.decode(&self.certificate)?;
        ensure!(bytes.len() <= MAX_BYTES, "Oversized certificate");
        Ok(bytes)
    }

    pub(super) fn first(
        &self,
        selector: Selector,
        head: u64,
        revise: bool,
    ) -> Result<u64> {
        let prior = if revise {
            head.checked_sub(1).context("No predecessor")?
        } else {
            head
        };
        ensure!(
            self.selector == selector &&
                self.first > 0 &&
                self.first <= self.last &&
                self.last == prior &&
                head.checked_sub(self.first).is_some_and(|span| span < 16),
            "Wrong custody scope"
        );
        Ok(self.first)
    }
}

pub(super) struct History {
    pub rows: Vec<Instance>,
    pub selector: Selector,
    pub previous: Option<Receipt>,
}

impl History {
    pub(super) fn new(
        rows: Vec<Instance>,
        head: &Instance,
        selector: Selector,
        previous: Option<Receipt>,
    ) -> Result<Self> {
        ensure!(
            (1..=16).contains(&rows.len()) &&
                rows.last() == Some(head) &&
                head.state == "active",
            "Invalid history"
        );
        let first = rows.first().context("Missing history")?.revision;
        ensure!(first > 0, "Invalid history");
        for (index, row) in rows.iter().enumerate() {
            ensure!(
                first.checked_add(u64::try_from(index)?) == Some(row.revision) &&
                    same_anchor(row, head),
                "Invalid history"
            );
        }
        if let Some(record) = &previous {
            let count = record
                .last
                .checked_sub(first)
                .and_then(|n| n.checked_add(1))
                .context("Invalid record")?;
            let prefix = rows
                .get(..usize::try_from(count)?)
                .context("Missing evidence")?;
            ensure!(
                record.selector == selector &&
                    record.first == first &&
                    head.revision
                        .checked_sub(record.last)
                        .is_some_and(|span| span <= 1) &&
                    record.dependencies == dependencies(prefix)?,
                "Changed evidence"
            );
        } else {
            ensure!(rows.len() == 1, "Unexpected predecessor");
        }
        Ok(Self {
            rows,
            selector,
            previous,
        })
    }

    pub(super) fn receipt(
        &self,
        proof: &galadril_ontology::certification::Certified,
    ) -> Result<Receipt> {
        let first = self.rows.first().context("No history")?.revision;
        let last = self.rows.last().context("No head")?.revision;
        let execution = hash(
            b"galadril.knowledge.execution.v1\0",
            &(
                self.previous.as_ref().map(|value| value.execution),
                proof.history(),
            ),
        )?;
        Ok(Receipt {
            selector: self.selector,
            first,
            last,
            execution,
            dependencies: dependencies(&self.rows)?,
            flow: proof.flow().clone(),
            certificate: URL_SAFE_NO_PAD.encode(proof.bytes()),
            checkpoint: None,
        })
    }
}

fn dependencies(rows: &[Instance]) -> Result<[u8; 32]> {
    let mut digest = Sha256::new();
    digest.update(b"galadril.knowledge.history.v1\0");
    for row in rows {
        digest.update(hash(b"galadril.knowledge.revision.v1\0", row)?);
    }
    Ok(digest.finalize().into())
}

fn same_anchor(row: &Instance, head: &Instance) -> bool {
    row.tenant_id == head.tenant_id &&
        row.actor_id == head.actor_id &&
        row.installation_id == head.installation_id &&
        row.workspace_id == head.workspace_id &&
        row.instance_id == head.instance_id &&
        row.definition == head.definition &&
        row.state == "active"
}

/// Select the purpose of an authenticated checkpoint within one history.
/// A historical cut can justify a correction but never a current disclosure.
pub(super) fn recovery_role(
    row: &Instance,
    current: &Instance,
    anchor: [u8; 32],
) -> Result<ProjectionRecovery> {
    ensure!(
        row.revision > 0 && same_anchor(row, current),
        "Wrong checkpoint history"
    );
    if row == current {
        return Ok(ProjectionRecovery::Current(anchor));
    }
    ensure!(
        row.revision.checked_add(1) == Some(current.revision),
        "Missing immediate predecessor"
    );
    Ok(ProjectionRecovery::Predecessor(anchor))
}
