//! A single ordered study revision. No general scientific deserializer.

use std::collections::BTreeSet;

use eskg_postgres::{Candidate, Canonical, Commitment, Posting, Refused};
use galadril_ontology::QualifiedName;
use galadril_ontology::knowledge::ResultKind;
use study_receipts::Evidence;

use crate::Slot;

/// One admission for a finite estimate with both prerequisite contracts.
/// Keep one archive for all three roles. Duplicate input occurrences are
/// forbidden by the receipt profile, shared obligations remain in every
/// role's proof and in the union used for reverse lookups.
pub struct Dossier {
    pub(crate) tenant: Commitment,
    pub(crate) destination: QualifiedName,
    pub(crate) purpose: QualifiedName,
    run: String,
    cut: Commitment,
    manifest: Canonical,
    result: Candidate,
}

fn blob(bytes: Vec<u8>) -> Result<Canonical, Refused> {
    let digest = Canonical::digest(&bytes);
    Canonical::checked(bytes, digest)
}

fn frame(tag: &[u8], parts: &[&[u8]]) -> Result<Canonical, Refused> {
    let mut buffer = tag.to_vec();
    for part in parts {
        let size = u32::try_from(part.len()).map_err(|_| Refused)?;
        buffer.extend_from_slice(&size.to_be_bytes());
        buffer.extend_from_slice(part);
    }
    blob(buffer)
}

impl Dossier {
    /// Match the exact replay to the mechanism, identification and estimate,
    /// in that order. Roles must concern the same subject and execution.
    /// The issuer authenticates scientific admissibility and relevance.
    ///
    /// # Errors
    /// Rejects substitutions, missing evidence and any journal overflow.
    pub fn checked(
        evidence: Evidence<'_>,
        [model, identification, estimate]: [Slot; 3],
    ) -> Result<Self, Refused> {
        if model.kind != ResultKind::Mechanism ||
            identification.kind != ResultKind::Identification ||
            estimate.kind != ResultKind::Estimate ||
            model.seal == identification.seal ||
            model.seal == estimate.seal ||
            identification.seal == estimate.seal ||
            !model.same_study(&identification) ||
            !model.same_study(&estimate) ||
            model.receipt != evidence.canonical().map_err(|_| Refused)?
        {
            return Err(Refused);
        }
        let proof = frame(
            b"study.proof.v1",
            &[
                &model.receipt,
                b"Mechanism",
                &model.record,
                b"Identification",
                &identification.record,
                b"Estimate",
                &estimate.record,
            ],
        )?;
        let consumer = Canonical::digest(proof.bytes());
        // Include conditioning rows, selection order and every role's
        // controls. The input commits to the proof even on pending retries.
        let manifest = frame(
            b"study.input.v1",
            &[
                evidence.source,
                evidence.plan,
                evidence.roster.as_flattened(),
                evidence.selection.as_flattened(),
                &consumer,
            ],
        )?;
        let obligations = model
            .obligations
            .union(&identification.obligations)
            .chain(&estimate.obligations)
            .copied()
            .collect::<BTreeSet<_>>();
        let postings = evidence
            .roster
            .iter()
            .chain(&obligations)
            .map(|&input| Posting { input, consumer })
            .collect::<Vec<_>>();
        let (tenant, cut) = model.partition.commitments();
        let result = Candidate {
            produced_at: 0,
            output: blob(evidence.archive.to_vec())?,
            proof,
            delivery: frame(b"study.private.v1", &[&consumer])?,
            postings,
        };
        result.validate()?;
        Ok(Self {
            tenant,
            cut,
            destination: model.destination,
            purpose: model.purpose,
            run: model.run,
            manifest,
            result,
        })
    }

    /// Host-authenticated execution key, scoped by the issuer in the proof.
    #[must_use]
    pub fn run(&self) -> &str {
        &self.run
    }

    /// Immutable authorized snapshot, never a permission token.
    #[must_use]
    pub const fn cut(&self) -> Commitment {
        self.cut
    }

    /// Exact input and proof commitment for a private journal command.
    #[must_use]
    pub const fn manifest(&self) -> &Canonical {
        &self.manifest
    }

    /// Prepare a private journal result at the host-attested production time.
    /// The host must authenticate this clock independently on every retry.
    #[must_use]
    pub fn candidate(&self, produced_at: i64) -> Candidate {
        Candidate {
            produced_at,
            ..self.result.clone()
        }
    }

    pub(crate) fn matches(&self, candidate: &Candidate) -> bool {
        self.result.proof == candidate.proof &&
            self.result.output == candidate.output &&
            self.result.delivery == candidate.delivery &&
            self.result.postings == candidate.postings
    }
}
