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

    /// Traverse a union of proof roots, expanding shared outputs once.
    /// Every supplied root, including duplicates, consumes one extra unit.
    /// An empty input describes the evidence of a premise-free derivation.
    ///
    /// # Errors
    /// Refuses the whole slice for a foreign or missing root or exhaustion.
    pub fn witnesses<'r>(
        &self,
        roots: impl IntoIterator<Item = &'r Ref>,
        mut budget: usize,
    ) -> Result<Witness<'_>, Error> {
        let mut keys = BTreeSet::new();
        for root in roots {
            charge(&mut budget)?;
            self.check(root.stable())?;
            let (key, _) =
                self.groups.get_key_value(root).ok_or(Error::Unavailable)?;
            keys.insert(key);
        }
        self.traverse(keys, || charge(&mut budget))
    }

    /// Charge the caller's live budget before expanding each occurrence.
    pub(crate) fn visit_witness(
        &self,
        root: &Ref,
        visit: impl FnMut() -> Result<(), Error>,
    ) -> Result<Witness<'_>, Error> {
        self.check(root.stable())?;
        let (key, _) =
            self.groups.get_key_value(root).ok_or(Error::Unavailable)?;
        self.traverse(BTreeSet::from([key]), visit)
    }

    fn traverse<'a>(
        &'a self,
        mut references: BTreeSet<&'a Ref>,
        mut visit: impl FnMut() -> Result<(), Error>,
    ) -> Result<Witness<'a>, Error> {
        let mut proofs = Vec::new();
        let mut pending: Vec<_> = references.iter().copied().collect();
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
    /// Charge one unit for a populated seed and one per reachable posting.
    /// A cycle can return the seed itself without expanding it twice.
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
        self.walk(first, |pin| pin == seed, budget)
    }

    /// Seed every registered revision of a line, as for a source revocation.
    /// Charge one unit per populated seed revision and one per reachable
    /// posting, even when multiple revisions consume each other.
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
            |pin| pin.stable() == line,
            budget,
        )
    }

    fn walk<'a>(
        &'a self,
        seeds: impl IntoIterator<Item = &'a BTreeSet<Ref>>,
        seeded: impl Fn(&Ref) -> bool,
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
                // Every seed is scheduled before traversal, but only a
                // nonempty path makes it an affected consumer.
                if seen.insert(pin) &&
                    !seeded(pin) &&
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
