//! Private evidence receipts for already admitted scientific results.
//! Keep originals outside GOLT and commit to the exact bytes that were
//! checked by the scientific provider.

use std::collections::BTreeSet;

use galadril_ontology::Version;
use galadril_ontology::authorization::Computation;
use galadril_ontology::connection::Stage;
use galadril_ontology::knowledge::{
    Gate, Identity, Partition, Reviewed, ScientificContract, ScientificInput,
    ScientificRead, ScientificTransfer, Unavailable,
};
use sha2::{Digest, Sha256};

#[cfg(test)]
mod tests;

/// Immutable evidence commitment profile for the host's trusted schema.
pub const SCHEMA: &str = include_str!("../receipt.golt");

/// One source occurrence, including its position and content.
pub type Occurrence = [u8; 32];

/// Exact bytes and positions for a finite selection without replacement.
/// The issuer must independently verify the study design, roles, outcome
/// order and scientific replay before sealing the canonical record.
#[derive(Clone, Copy)]
pub struct Evidence<'a> {
    /// Original immutable source, including rows used for conditioning.
    pub source: &'a [u8],
    /// Frozen protocol whose selection rule defines both orders.
    pub plan: &'a [u8],
    /// Full replay archive before parsing, rounding or reserialization.
    pub archive: &'a [u8],
    /// All input occurrences in authenticated manifest order.
    pub roster: &'a [Occurrence],
    /// Ordered analysis subset in the roles required by the protocol.
    pub selection: &'a [Occurrence],
}

fn sequence(ids: &[Occurrence]) -> String {
    let mut hash = Sha256::new();
    for id in ids {
        hash.update(id);
    }
    format!("{:x}", hash.finalize())
}

impl Evidence<'_> {
    /// Encode a GOLT record for data the caller is authorized to inspect.
    /// Both sequences concatenate fixed-width SHA-256 commitments.
    ///
    /// # Errors
    ///
    /// Rejects empty inputs, malformed rosters and invalid subsets.
    pub fn canonical(&self) -> Result<Vec<u8>, Unavailable> {
        // Bound work before examining any supplied sequence. This private
        // profile handles small in-memory archives, never a document corpus.
        if !(1..=4096).contains(&self.roster.len()) ||
            !(1..=self.roster.len()).contains(&self.selection.len()) ||
            [self.source, self.plan, self.archive]
                .iter()
                .any(|bytes| !(1..=1024 * 1024).contains(&bytes.len()))
        {
            return Err(Unavailable);
        }
        let mut available = BTreeSet::new();
        for id in self.roster {
            if *id == [0; 32] || !available.insert(*id) {
                return Err(Unavailable);
            }
        }
        if self.selection.iter().any(|id| !available.remove(id)) {
            return Err(Unavailable);
        }

        let fields = serde_json::json!({
            "archive": format!("{:x}",Sha256::digest(self.archive)),
            "plan": format!("{:x}",Sha256::digest(self.plan)),
            "roster": sequence(self.roster),
            "selection": sequence(self.selection),
            "source": format!("{:x}",Sha256::digest(self.source)),
        });
        serde_json::to_vec(
            &serde_json::json!({"fields":fields,"type":"Receipt"}),
        )
        .map_err(|_| Unavailable)
    }
}

/// A request carries proposed evidence and identifiers, never authority
/// handles or an instruction to issue a new label.
pub struct Presentation<'a> {
    /// Original result contract.
    pub producer: &'a ScientificContract,
    /// Exact permitted use site.
    pub recipient: &'a ScientificContract,
    /// Original execution identity.
    pub run: &'a Identity,
    /// Claimed tenant and revision.
    pub partition: Partition,
    /// Proposed untrusted bytes and occurrence order.
    pub evidence: Evidence<'a>,
}

impl Presentation<'_> {
    fn matches(
        &self,
        read: &ScientificRead<'_>,
        expected: &ScientificInput<'_>,
    ) -> bool {
        let payload = self.producer.payload();
        let Ok(module) =
            "study.evidence".parse::<galadril_ontology::OntologyId>()
        else {
            return false;
        };
        if self.recipient != read.endpoints().1 ||
            self.run.kind() != self.producer.key() ||
            payload.key().ontology() != &module ||
            payload.key().name().as_str() != "Receipt" ||
            payload.version() != &Version::new(1, 0, 0) ||
            self.recipient.payload() != payload ||
            self.evidence.roster.len() != expected.roots.len() ||
            !self
                .evidence
                .roster
                .iter()
                .copied()
                .eq(expected.roots.iter().map(|root| root.occurrence))
        {
            return false;
        }
        self.evidence
            .canonical()
            .is_ok_and(|bytes| expected.payload.values() == [bytes.as_slice()])
    }

    /// Check a proposed receipt against an independent, preauthorized run.
    /// The host authenticates the schema, both declarations, the exact
    /// route and the interned manifest before calling. Gate control must
    /// include the proposed bytes' own provenance and flow, even for an
    /// invalid presentation from a different source. Reject foreign input
    /// at ingress before resolving a local manifest. The seal must cover
    /// the provider replay, all guards, aliases and selection decisions.
    /// Both authority decisions cover the full obligation set, including
    /// observations omitted from the estimate. Recheck before any effect.
    ///
    /// # Errors
    ///
    /// Denial or mismatched evidence poisons the current computation.
    pub fn review<'a>(
        &self,
        read: &'a ScientificRead<'a>,
        gate: &Gate<'_>,
        context: &mut Computation,
        expected: &'a ScientificInput<'a>,
        mut authorize: impl FnMut(Stage, &BTreeSet<[u8; 32]>) -> Option<Partition>,
    ) -> Result<Reviewed<ScientificTransfer<'a>>, Unavailable> {
        // Resolve only the host's handles. GOL checks the run and producer.
        // The authorized read below binds those handles to external bytes.
        let candidate = ScientificInput {
            producer: self.producer,
            run: self.run,
            ..*expected
        };
        read.observe(
            gate,
            context,
            expected,
            &candidate,
            |stage, obligations| {
                let granted = authorize(stage, obligations)?;
                if granted != gate.control.partition() ||
                    granted != self.partition
                {
                    return None;
                }
                if stage == Stage::Read && !self.matches(read, expected) {
                    return None;
                }
                Some(granted)
            },
        )
    }
}
