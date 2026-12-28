use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{
    Dependency, DependencyRole, Error, Journal, Justification, Key, Kind,
    Provenance, Ref, TimeFilter,
};
use galadril_ontology::certification::{self, Pin};
use galadril_ontology::deduction::{
    self, Atom, Engine, Model, Reference, Scope, Snapshot,
};
use galadril_ontology::rules::Program;

use super::frame::Frame;
use super::lineage::Index;

/// Complete authenticated component input. Empty selections and controls
/// belong in the host pin even when there are no projected claims.
#[derive(Clone)]
pub struct Cut {
    /// Tenant name bound by the issuer to the tenant commitment.
    pub tenant: Key,
    /// Independent dependency-closed visibility domain.
    pub domain: Key,
    /// Authenticated GOL tenant commitment.
    pub tenant_pin: [u8; 32],
    /// Owner commitments for collection, archive and raw evidence.
    pub pin: Pin,
    /// Contiguous component-local publication position, starting at one.
    pub revision: u64,
    /// Explicitly admitted, signed input occurrences under this program.
    /// Several distinct occurrences may justify the same tuple.
    pub claims: BTreeMap<Ref, Atom>,
    /// Complete structural proofs for the cut, including controls.
    pub proofs: Vec<Justification>,
}

pub(super) const LIMIT: usize = 16_384;
type Links = BTreeMap<Atom, BTreeSet<Atom>>;

/// Staged private state. Keep the prior version until durable activation.
/// No API here publishes, changes policy or issues external effects.
pub struct State {
    pub(super) cut: Cut,
    pub(super) model: Model,
    pub(super) provenance: Provenance,
    pub(super) reverse: Links,
    pub(super) index: Index,
    commitment: [u8; 32],
    frame: Frame,
    output: Vec<u8>,
    certificate: Vec<u8>,
}

pub(super) enum Mode<'a> {
    Rebuild,
    Verify(&'a [u8]),
    Revise(&'a Model),
}

impl Mode<'_> {
    fn solve(self, pin: Pin, snapshot: &Snapshot) -> Result<Model, Error> {
        let result = match self {
            Self::Rebuild => {
                let cert = Reference
                    .derive(snapshot)
                    .map_err(|_| Error::InvalidLineage)?;
                deduction::verify(snapshot, &cert)
            },
            Self::Verify(bytes) => certification::verify(pin, snapshot, bytes),
            Self::Revise(old) => old.revise(snapshot),
        };
        result.map_err(|_| Error::InvalidLineage)
    }
}

impl Cut {
    /// Validate an entirely journal-backed component at one valid instant.
    /// Check every control and proof identity before advancing or recovering.
    /// The issuer separately authenticates bodies, completeness, clocks and
    /// selector identity in the raw pin. External references require their
    /// own owner checks and are refused by this profile.
    ///
    /// # Errors
    /// Refuses uncommitted cuts, non-current references, foreign scopes and
    /// exhausted budgets. An empty set still requires a published position.
    pub fn check_history(
        &self,
        journal: &Journal,
        valid_at: i64,
    ) -> Result<(), Error> {
        if journal.scope() != (self.tenant.as_str(), self.domain.as_str()) {
            return Err(Error::Scope);
        }
        if self.revision == 0 || self.revision > journal.known_by(i64::MAX) {
            return Err(Error::Unavailable);
        }
        let pins = self.proofs.iter().flat_map(|proof| {
            [proof.id(), proof.output(), proof.activity()]
                .into_iter()
                .chain(proof.inputs().iter().map(Dependency::reference))
        });
        for (index, pin) in self.claims.keys().chain(pins).enumerate() {
            if index >= LIMIT + 4096 {
                return Err(Error::Budget);
            }
            let current = journal.select(
                pin.stable(),
                self.revision,
                TimeFilter::At(valid_at),
            )?;
            if current.map(|row| row.head().edit().reference()) != Some(pin) {
                return Err(Error::Conflict);
            }
        }
        Ok(())
    }

    pub(super) fn check_size(&self) -> Result<(), Error> {
        if self.claims.len() > 4096 || self.proofs.len() > LIMIT {
            return Err(Error::Budget);
        }
        let mut budget = LIMIT;
        for proof in &self.proofs {
            budget = budget
                .checked_sub(proof.inputs().len() + 3)
                .ok_or(Error::Budget)?;
        }
        Ok(())
    }

    /// A structural witness can explain a hypothesis. A signed GOL input
    /// must keep candidates outside every logical support path, including
    /// alternative derivations of intermediate assertions.
    fn check_claims(&self) -> Result<(), Error> {
        let mut premises: BTreeMap<&Ref, Vec<&Ref>> = BTreeMap::new();
        for proof in &self.proofs {
            let inputs = premises.entry(proof.output()).or_default();
            inputs.extend(
                proof
                    .inputs()
                    .iter()
                    .filter(|input| input.role() == DependencyRole::Premise)
                    .map(Dependency::reference),
            );
        }
        for reference in self.claims.keys() {
            if reference.tenant() != self.tenant.as_str() {
                return Err(Error::Scope);
            }
            if !matches!(reference.kind(), Kind::Assertion | Kind::Relation) ||
                !premises.contains_key(reference)
            {
                return Err(Error::InvalidLineage);
            }
        }

        // Consume each output once across roots and cycles. Provenance
        // separately checks grounding and keeps all non-premise influences.
        let mut pending: Vec<_> = self.claims.keys().collect();
        while let Some(reference) = pending.pop() {
            if reference.kind() == Kind::Hypothesis {
                return Err(Error::InvalidLineage);
            }
            if let Some(inputs) = premises.remove(reference) {
                pending.extend(inputs);
            }
        }
        Ok(())
    }

    fn validate(
        &mut self,
        program: &Program,
    ) -> Result<(Provenance, Snapshot), Error> {
        self.check_size()?;
        self.check_claims()?;
        self.proofs.sort_unstable_by(|a, b| a.id().cmp(b.id()));
        let index =
            Provenance::new(self.tenant.as_str(), self.proofs.clone(), LIMIT)?;
        let digest = program.digest().map_err(|_| Error::Scope)?;
        let scope = Scope::new(self.tenant_pin, digest, self.revision)
            .map_err(|_| Error::Scope)?;
        let facts: Vec<_> = self
            .claims
            .values()
            .copied()
            .collect::<BTreeSet<_>>()
            .into_iter()
            .collect();
        let snapshot = program
            .snapshot(scope, &facts)
            .map_err(|_| Error::InvalidTuple)?;
        Ok((index, snapshot))
    }
}

impl State {
    /// Evaluate a complete component with GOL's reference solver.
    ///
    /// # Errors
    /// Refuses ungrounded claims, malformed proofs, invalid scopes or limits.
    pub fn rebuild(program: &Program, cut: Cut) -> Result<Self, Error> {
        Self::evaluate(program, cut, Mode::Rebuild)
    }

    /// Check persisted canonical proof bytes against independently admitted
    /// input. Rebuild the private reverse index without trusting a checkpoint.
    ///
    /// # Errors
    /// Rejects any difference in scope, dictionary, material or certificate.
    pub fn recover(
        program: &Program,
        cut: Cut,
        certificate: &[u8],
    ) -> Result<Self, Error> {
        Self::evaluate(program, cut, Mode::Verify(certificate))
    }

    pub(super) fn evaluate(
        program: &Program,
        mut cut: Cut,
        mode: Mode<'_>,
    ) -> Result<Self, Error> {
        let (provenance, snapshot) = cut.validate(program)?;
        let mut frame = Frame::new(&cut, snapshot.scope())?;
        let model = mode.solve(frame.pin, &snapshot)?;
        let certificate = certification::encode(frame.pin, &model)
            .map_err(|_| Error::InvalidLineage)?;
        let commitment = frame.pin.commitment(model.snapshot());
        let output = frame.close(&model, commitment)?;
        let mut reverse = Links::new();
        let mut index = Index::claims(&cut);
        for id in model.supports() {
            let rule =
                snapshot.rules().get(id).ok_or(Error::InvalidLineage)?;
            index.attach(rule.head(), *id);
            for input in rule.body() {
                reverse.entry(*input).or_default().insert(rule.head());
            }
        }
        Ok(Self {
            cut,
            model,
            provenance,
            reverse,
            index,
            commitment,
            frame,
            output,
            certificate,
        })
    }

    /// Opaque tenant of the evaluated domain.
    pub fn tenant(&self) -> &str {
        self.cut.tenant.as_str()
    }

    /// Dependency-closed publication domain.
    pub fn domain(&self) -> &str {
        self.cut.domain.as_str()
    }

    /// Position of this complete private cut.
    pub fn revision(&self) -> u64 {
        self.cut.revision
    }

    /// GOL archive commitment.
    pub fn definition(&self) -> [u8; 32] {
        *self.cut.pin.archive()
    }

    /// GOL commitment covering the full framed cut, facts and rules.
    pub fn commitment(&self) -> [u8; 32] {
        self.commitment
    }

    /// Canonical occurrence records and raw host commitments.
    pub fn manifest(&self) -> &[u8] {
        &self.frame.bytes
    }

    /// GOL canonical proof for independent replay.
    pub fn certificate(&self) -> &[u8] {
        &self.certificate
    }

    /// Direct occurrence uses and enabled rule dependencies in stable order.
    pub fn postings(&self) -> &[([u8; 32], [u8; 32])] {
        &self.frame.postings
    }

    /// Private signed membership and all enabled rule IDs under the
    /// commitment.
    pub fn output(&self) -> &[u8] {
        &self.output
    }

    /// Access GOL's verified model, including signed atoms and every
    /// grounding.
    pub fn model(&self) -> &Model {
        &self.model
    }
}
