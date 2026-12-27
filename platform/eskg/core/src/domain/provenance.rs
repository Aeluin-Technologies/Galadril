//! Private structural provenance for one admitted tenant and frozen cut.
//! No witness, index membership, or diagnostic grants access or establishes
//! truth.

use std::collections::{BTreeMap, BTreeSet};

use crate::{Error, Key, Ref, Stable};

mod dependency;
mod ground;
#[cfg(test)]
mod tests;

pub use dependency::{Dependency, DependencyRole, Justification};

type Postings = BTreeMap<Stable, BTreeMap<Ref, BTreeSet<Ref>>>;

/// Complete structural slice for one revision. Retain all references through
/// the host's final release decision, including alternatives and controls.
#[derive(Debug)]
pub struct Witness<'a> {
    references: BTreeSet<&'a Ref>,
    proofs: Vec<&'a Justification>,
}

impl<'a> Witness<'a> {
    /// Deduplicated exact pins, including the root and all activity manifests.
    pub fn references(&self) -> &BTreeSet<&'a Ref> {
        &self.references
    }

    /// All explanation occurrences, including recursive back edges.
    pub fn proofs(&self) -> &[&'a Justification] {
        &self.proofs
    }
}

/// Frozen private graph of owner-supplied explanations. The host authenticates
/// completeness, chronology, leaf manifests, issuer access and policy for the
/// whole graph. Build a distinct index for each admitted generation.
#[derive(Debug)]
pub struct Provenance {
    tenant: Key,
    groups: BTreeMap<Ref, Vec<Justification>>,
    postings: Postings,
}

fn charge(budget: &mut usize) -> Result<(), Error> {
    *budget = budget.checked_sub(1).ok_or(Error::Budget)?;
    Ok(())
}

impl Provenance {
    /// Tenant of this frozen graph, including an empty authenticated view.
    pub fn tenant(&self) -> &str {
        self.tenant.as_str()
    }

    /// Index a complete finite witness. One unit covers an output occurrence
    /// or input pin, including the evidence and activity references. The same
    /// bound limits the size of the structural grounding check. A citation
    /// of another proof ID must also include its output as an explicit input.
    ///
    /// # Errors
    /// Rejects missing dependencies, reused proof identities, foreign scope,
    /// unsupported cycles, malformed tenants and exhausted budgets.
    pub fn new(
        tenant: &str,
        proofs: Vec<Justification>,
        mut budget: usize,
    ) -> Result<Self, Error> {
        let tenant = Key::new(tenant)?;
        let mut groups: BTreeMap<Ref, Vec<Justification>> = BTreeMap::new();
        let mut postings = Postings::new();
        for proof in proofs {
            charge(&mut budget)?;
            if proof.output().tenant() != tenant.as_str() {
                return Err(Error::Scope);
            }
            for pin in proof.pins() {
                charge(&mut budget)?;
                postings
                    .entry(pin.stable().clone())
                    .or_default()
                    .entry(pin.clone())
                    .or_default()
                    .insert(proof.output().clone());
            }
            groups
                .entry(proof.output().clone())
                .or_default()
                .push(proof);
        }
        ground::check(&groups)?;
        for alternatives in groups.values_mut() {
            alternatives.sort_unstable_by(|a, b| a.id().cmp(b.id()));
        }
        Ok(Self {
            tenant,
            groups,
            postings,
        })
    }

    fn check(&self, line: &Stable) -> Result<(), Error> {
        if line.tenant() != self.tenant.as_str() {
            return Err(Error::Scope);
        }
        Ok(())
    }

    /// Follow every influence on an explained output. Charge once per output
    /// visited, explanation and input occurrence. Shared subgraphs expand
    /// once.
    ///
    /// # Errors
    /// Rejects foreign or unexplained roots and reports exhaustion without
    /// a partial slice.
    pub fn witness(
        &self,
        root: &Ref,
        mut budget: usize,
    ) -> Result<Witness<'_>, Error> {
        self.visit_witness(root, || charge(&mut budget))
    }

    /// Charge the caller's live budget before expanding each occurrence.
    pub(crate) fn visit_witness(
        &self,
        root: &Ref,
        mut visit: impl FnMut() -> Result<(), Error>,
    ) -> Result<Witness<'_>, Error> {
        self.check(root.stable())?;
        let (key, _) =
            self.groups.get_key_value(root).ok_or(Error::Unavailable)?;
        let mut references = BTreeSet::from([key]);
        let mut proofs = Vec::new();
        let mut pending = vec![key];
        while let Some(output) = pending.pop() {
            visit()?;
            for proof in self.groups.get(output).ok_or(Error::Unavailable)? {
                visit()?;
                proofs.push(proof);
                for pin in proof.pins() {
                    visit()?;
                    if references.insert(pin) && self.groups.contains_key(pin)
                    {
                        pending.push(pin);
                    }
                }
            }
        }
        Ok(Witness { references, proofs })
    }

    /// Find all recorded consumers reachable by one or more edges from an
    /// exact revision. An impact is a reason for rechecking, even when another
    /// proof survives. A missing posting says nothing about new matches.
    ///
    /// # Errors
    /// Rejects foreign scope or exhaustion of the seed and posting budget.
    pub fn affected(
        &self,
        seed: &Ref,
        budget: usize,
    ) -> Result<BTreeSet<&Ref>, Error> {
        self.check(seed.stable())?;
        let first = self
            .postings
            .get(seed.stable())
            .and_then(|pins| pins.get(seed));
        self.walk(first, budget)
    }

    /// Seed every registered revision of a line, as for a source revocation.
    ///
    /// # Errors
    /// Rejects foreign scope or exhaustion of the seed and posting budget.
    pub fn affected_line(
        &self,
        line: &Stable,
        budget: usize,
    ) -> Result<BTreeSet<&Ref>, Error> {
        self.check(line)?;
        self.walk(
            self.postings
                .get(line)
                .into_iter()
                .flat_map(BTreeMap::values),
            budget,
        )
    }

    fn walk<'a>(
        &'a self,
        seeds: impl IntoIterator<Item = &'a BTreeSet<Ref>>,
        mut budget: usize,
    ) -> Result<BTreeSet<&'a Ref>, Error> {
        let mut pending = Vec::new();
        for seed in seeds {
            charge(&mut budget)?;
            pending.push(seed);
        }
        let mut seen = BTreeSet::new();
        while let Some(posts) = pending.pop() {
            for pin in posts {
                charge(&mut budget)?;
                if seen.insert(pin) &&
                    let Some(next) = self
                        .postings
                        .get(pin.stable())
                        .and_then(|pins| pins.get(pin))
                {
                    pending.push(next);
                }
            }
        }
        Ok(seen)
    }
}
