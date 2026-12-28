//! Canonical, bounded binary form for private replay, independent of proof
//! order.
use eskg_core::{DependencyRole as Role, Error, Kind, Ref};
use galadril_ontology::certification::Pin;
use galadril_ontology::deduction::{Atom, Model, Scope};
use sha2::{Digest, Sha256};

use super::Cut;

type Digest32 = [u8; 32];
pub(super) type Posting = (Digest32, Digest32);

fn kind(value: Kind) -> u8 {
    match value {
        Kind::Entity => 1,
        Kind::Observation => 2,
        Kind::Assertion => 3,
        Kind::Passage => 4,
        Kind::Concept => 5,
        Kind::Event => 6,
        Kind::State => 7,
        Kind::Selector => 8,
        Kind::Run => 9,
        Kind::Projection => 10,
        Kind::Hypothesis => 11,
        Kind::Evidence => 12,
        Kind::Definition => 13,
        Kind::Decision => 14,
        Kind::Measurement => 15,
        Kind::Relation => 16,
        Kind::Source => 17,
        Kind::Activity => 18,
        Kind::Agent => 19,
        Kind::DerivedKnowledge => 20,
        Kind::Revision => 21,
    }
}

fn role(value: Role) -> u8 {
    match value {
        Role::Source => 1,
        Role::Observation => 2,
        Role::Premise => 3,
        Role::Rule => 4,
        Role::Model => 5,
        Role::Agent => 6,
        Role::Contest => 7,
        Role::Competitor => 8,
        Role::Selection => 9,
        Role::NegativeRead => 10,
        Role::Control => 11,
    }
}

fn count(bytes: &mut Vec<u8>, n: usize) -> Result<(), Error> {
    bytes.extend(u32::try_from(n).map_err(|_| Error::Budget)?.to_be_bytes());
    Ok(())
}

fn text(bytes: &mut Vec<u8>, s: &str) -> Result<(), Error> {
    count(bytes, s.len())?;
    bytes.extend_from_slice(s.as_bytes());
    Ok(())
}

fn address(bytes: &mut Vec<u8>, r: &Ref) -> Result<Digest32, Error> {
    let start = bytes.len();
    bytes.push(kind(r.kind()));
    for field in [r.tenant(), r.issuer(), r.key(), r.revision()] {
        text(bytes, field)?;
    }
    let record = bytes.get(start..).ok_or(Error::Budget)?;
    Ok(Sha256::new()
        .chain_update(b"ESKG/ref/v1")
        .chain_update(record)
        .finalize()
        .into())
}

pub(super) struct Frame {
    pub(super) bytes: Vec<u8>,
    pub(super) postings: Vec<Posting>,
    pub(super) pin: Pin,
    namespace: Digest32,
}
impl Frame {
    pub(super) fn new(cut: &Cut, scope: Scope) -> Result<Self, Error> {
        let mut bytes = b"ESKG/input/v1\0".to_vec();
        let mut postings = Vec::new();
        text(&mut bytes, cut.tenant.as_str())?;
        text(&mut bytes, cut.domain.as_str())?;
        bytes.extend(scope.tenant());
        bytes.extend(cut.pin.collection());
        bytes.extend(cut.pin.archive());
        bytes.extend(scope.program());
        let namespace = Sha256::digest(&bytes).into();
        bytes.extend(scope.revision().to_be_bytes());
        bytes.extend(cut.pin.inputs());

        count(&mut bytes, cut.claims.len())?;
        for (reference, atom) in &cut.claims {
            let from = address(&mut bytes, reference)?;
            bytes.extend(atom.0.to_be_bytes());
            postings.push((from, slot(&namespace, *atom)));
        }
        count(&mut bytes, cut.proofs.len())?;
        for proof in &cut.proofs {
            let target = address(&mut bytes, proof.output())?;
            for pin in [proof.id(), proof.activity()] {
                postings.push((address(&mut bytes, pin)?, target));
            }
            count(&mut bytes, proof.inputs().len())?;
            for input in proof.inputs() {
                bytes.push(role(input.role()));
                postings
                    .push((address(&mut bytes, input.reference())?, target));
            }
        }
        if bytes.len() > 1_048_576 {
            return Err(Error::Budget);
        }
        let pin = Pin::new(
            *cut.pin.collection(),
            *cut.pin.archive(),
            Sha256::digest(&bytes).into(),
        )
        .map_err(|_| Error::Scope)?;
        Ok(Self {
            bytes,
            postings,
            pin,
            namespace,
        })
    }

    pub(super) fn close(
        &mut self,
        model: &Model,
        commitment: Digest32,
    ) -> Result<Vec<u8>, Error> {
        let mut output = b"ESKG/closure/v1\0".to_vec();
        output.extend(commitment);
        count(&mut output, model.atoms().len())?;
        for atom in model.atoms() {
            output.extend(atom.0.to_be_bytes());
        }
        count(&mut output, model.supports().len())?;
        for id in model.supports() {
            output.extend(id.0.to_be_bytes());
            let rule = model
                .snapshot()
                .rules()
                .get(id)
                .ok_or(Error::InvalidLineage)?;
            let target = slot(&self.namespace, rule.head());
            let clause = Sha256::new()
                .chain_update(b"ESKG/rule/v1")
                .chain_update(self.namespace)
                .chain_update(id.0.to_be_bytes())
                .finalize()
                .into();
            self.postings.push((clause, target));
            self.postings.extend(
                rule.body()
                    .iter()
                    .map(|&atom| (slot(&self.namespace, atom), target)),
            );
        }
        Ok(output)
    }
}

fn slot(namespace: &Digest32, atom: Atom) -> Digest32 {
    Sha256::new()
        .chain_update(b"ESKG/atom/v1")
        .chain_update(namespace)
        .chain_update(atom.0.to_be_bytes())
        .finalize()
        .into()
}
