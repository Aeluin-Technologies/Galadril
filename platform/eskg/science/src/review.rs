//! Capture only the scope and evidence of an actual GOL read.

use std::collections::BTreeSet;

use eskg_postgres::Commitment;
use galadril_ontology::authorization::{Computation, Flow};
use galadril_ontology::connection::Stage;
use galadril_ontology::knowledge::{
    Partition, ResultKind, ScientificInput, ScientificRead, Unavailable,
};
use galadril_ontology::{QualifiedName, SymbolRef};
use study_receipts::Presentation;

use crate::{Guards, Obligation};

/// Verbatim receipt and audit metadata. No public deserialization path.
/// The original authority handles stay with the host for live admission.
pub struct Slot {
    pub(crate) kind: ResultKind,
    pub(crate) subject: SymbolRef,
    pub(crate) partition: Partition,
    pub(crate) issuer: QualifiedName,
    pub(crate) run: String,
    pub(crate) destination: QualifiedName,
    pub(crate) purpose: QualifiedName,
    pub(crate) receipt: Vec<u8>,
    pub(crate) obligations: BTreeSet<Commitment>,
    pub(crate) record: Vec<u8>,
    pub(crate) seal: Commitment,
    provenance: Commitment,
    flow: Flow,
}

impl Slot {
    /// Resolve the presentation solely against host-issued handles. The host
    /// must authenticate the schema, route, evidence replay, scientific role
    /// and complete guard set independently of the untrusted presentation.
    ///
    /// # Errors
    /// Fails on any refused read, release, substitution or encoding error.
    pub fn review<'a>(
        offer: &Presentation<'_>,
        read: &'a ScientificRead<'a>,
        guards: &Guards<'_>,
        seal: &Obligation,
        context: &mut Computation,
        expected: &'a ScientificInput<'a>,
        mut authorize: impl FnMut(
            Stage,
            &BTreeSet<Commitment>,
        ) -> Option<Partition>,
    ) -> Result<Self, Unavailable> {
        let gate = guards.gate();
        let checked =
            offer.review(read, &gate, context, expected, |stage, pins| {
                if !guards.matches(expected, seal) {
                    return None;
                }
                authorize(stage, pins)
            })?;
        let transfer = checked.value();
        let input = transfer.input();
        let (source, target) = transfer.read().endpoints();
        let [receipt] = input.payload.values() else {
            return Err(Unavailable);
        };
        if !std::ptr::eq(input, expected) || checked.label() != gate.sink {
            return Err(Unavailable);
        }
        // A union of authorization pins loses the role and occurrence of
        // each dependency. Commit the ordered bindings independently.
        let bindings = (
            guards.control.audit(),
            guards
                .roots
                .iter()
                .map(Obligation::audit)
                .collect::<Vec<_>>(),
        );
        let lineage =
            serde_json::to_vec(&bindings).map_err(|_| Unavailable)?;
        let record = serde_json::to_vec(&(
            source.key(),
            target.key(),
            source.subject(),
            source.payload(),
            input.run.issuer(),
            input.run.local_id(),
            checked.partition().commitments(),
            &gate.route.purpose,
            &gate.route.destination,
            checked.label(),
            checked.obligations(),
            (&bindings, seal.audit()),
        ))
        .map_err(|_| Unavailable)?;
        Ok(Self {
            kind: source.kind(),
            subject: source.subject().clone(),
            partition: checked.partition(),
            issuer: input.run.issuer().clone(),
            run: input.run.local_id().to_owned(),
            destination: gate.route.destination.clone(),
            purpose: gate.route.purpose.clone(),
            receipt: receipt.to_vec(),
            obligations: checked.obligations().clone(),
            record,
            seal: seal.audit().0,
            provenance: eskg_postgres::Canonical::digest(&lineage),
            flow: checked.label().clone(),
        })
    }

    /// Retain the producer's epistemic tag without reinterpretation.
    #[must_use]
    pub const fn kind(&self) -> ResultKind {
        self.kind
    }

    pub(crate) fn same_study(&self, other: &Self) -> bool {
        self.subject == other.subject &&
            self.provenance == other.provenance &&
            self.flow == other.flow &&
            self.partition == other.partition &&
            self.issuer == other.issuer &&
            self.run == other.run &&
            self.purpose == other.purpose &&
            self.destination == other.destination &&
            self.receipt == other.receipt
    }
}
