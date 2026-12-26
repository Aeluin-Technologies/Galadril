use std::collections::{BTreeMap, BTreeSet};

use eskg_core::{Cancellation, ChangeBatch, Error, Influence, Key, Ref};

use crate::domain::influence::check;
use crate::domain::invariants::contiguous;
use crate::domain::subscriptions::Scan;
use crate::{Cut, Dependencies, INDEX_LIMIT, Plan};

/// Trusted composition port. Evaluation must be pure and bounded. The host
/// must authenticate complete inputs, historical reuse and every control read.
/// Verification and installation here never authorize external effects.
pub trait Owner: Cancellation {
    /// Complete scientific output, including witnesses, status and
    /// obligations.
    type Output;

    /// Authenticate both cuts, including the independent staged run rosters,
    /// complete input manifests and historical obligations, before any reuse.
    ///
    /// # Errors
    /// Refuse stale pins, denied history and unavailable authority.
    fn readmit(&self, old: Option<&Cut>, next: &Cut) -> Result<(), Error>;

    /// Stage a new result. Solve recursion only via its certified owner.
    ///
    /// # Errors
    /// Refuse incomplete or cancelled evaluations and resource exhaustion.
    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error>;

    /// Independently check scope, solver receipts and full manifest agreement.
    ///
    /// # Errors
    /// Refuse stale results, missing controls and unverifiable evidence.
    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error>;
}

/// One changed direct input, retaining site, group and occurrence identity.
/// This describes maintenance of the manifest. No solver conclusion follows.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum InputChange<'a> {
    /// Withdraw this exact former contribution.
    Removed(&'a Influence),
    /// Include this exact current contribution.
    Added(&'a Influence),
}

/// Borrowed private work. No previous output is supplied for cold evaluation.
pub struct Work<'a, V> {
    previous_inputs: Option<&'a Dependencies>,
    /// Previous verified output for local repair.
    pub previous: Option<&'a V>,
    /// Complete target cut.
    pub next: &'a Cut,
    /// Exact occurrence changes on an update.
    pub changes: Option<&'a ChangeBatch>,
    /// Consumers and inputs to replace or remove.
    pub dirty: &'a BTreeSet<Ref>,
    /// Required scientific dependencies.
    pub operations: &'a BTreeSet<eskg_core::InfluenceKind>,
    /// Updated selector cardinalities, including empty selections.
    pub counts: &'a BTreeMap<Ref, u64>,
}

impl<V> Work<'_, V> {
    /// Replay direct input changes for one consumer, removals before
    /// additions. A cold solve starts empty so every current input is
    /// added. Repaired consumers can retain unchanged alternatives,
    /// including repeated uses of an occurrence at other sites. Selector
    /// membership has its own counts.
    ///
    /// Visit each dirty consumer once. The iterator borrows the two admitted
    /// sets without allocating a second manifest. Across distinct consumers
    /// each set participates in at most two differences.
    pub fn input_changes(
        &self,
        consumer: &Ref,
    ) -> impl Iterator<Item = InputChange<'_>> {
        let (prior, current) = self.input_sets(consumer);
        prior
            .difference(current)
            .map(InputChange::Removed)
            .chain(current.difference(prior).map(InputChange::Added))
    }

    pub(super) fn input_sets(
        &self,
        consumer: &Ref,
    ) -> (&BTreeSet<Influence>, &BTreeSet<Influence>) {
        static EMPTY: BTreeSet<Influence> = BTreeSet::new();
        let prior = self
            .previous_inputs
            .and_then(|index| index.incoming.get(consumer))
            .unwrap_or(&EMPTY);
        let current = self
            .next
            .dependencies()
            .incoming
            .get(consumer)
            .unwrap_or(&EMPTY);
        (prior, current)
    }
}

/// One in-memory private generation. Exclusive mutation serializes success
/// and prevents stale worker completions. A host must separately fence
/// disclosure, persist a journal and drop state on authority loss.
pub struct Projection<O: Owner> {
    cut: Cut,
    output: O::Output,
    counts: BTreeMap<Ref, u64>,
    plan: Plan,
    issued: BTreeSet<Key>,
    last: Option<Key>,
}

impl<O: Owner> Projection<O> {
    /// Reconstruct and verify a cold generation from an admitted checkpoint.
    ///
    /// # Errors
    /// Rejects missing dependencies, invalid cycles, refusal and incomplete
    /// work.
    pub fn build(mut cut: Cut, owner: &O) -> Result<Self, Error> {
        check(owner)?;
        owner.readmit(None, &cut)?;
        let mut scan = Scan::new(owner);
        cut.validate(&mut scan)?;
        let plan = Plan::rebuild(None, &cut);
        let counts = cut.counts(&mut scan)?;
        let output = stage(owner, None, &cut, None, &plan, &counts)?;
        Ok(Self {
            cut,
            output,
            counts,
            plan,
            issued: BTreeSet::new(),
            last: None,
        })
    }

    /// Access private output after live readmission. No external release
    /// permit.
    ///
    /// # Errors
    /// Returns denial or cancellation without returning a cached value.
    pub fn output(&self, owner: &O) -> Result<&O::Output, Error> {
        check(owner)?;
        owner.readmit(None, &self.cut)?;
        check(owner)?;
        Ok(&self.output)
    }

    /// Repair at the next contiguous frontier. An identical latest retry
    /// returns its recorded plan. Superseded keys require host reconciliation.
    ///
    /// # Errors
    /// Rejects conflicting retries, gaps, inaccessible history and
    /// verification failures. Errors leave the private generation
    /// unchanged.
    pub fn apply(
        &mut self,
        key: Key,
        mut next: Cut,
        owner: &O,
    ) -> Result<&Plan, Error> {
        check(owner)?;
        let prior = self.cut.snapshot();
        let target = next.snapshot();
        if prior.tenant() != target.tenant() ||
            prior.scope() != target.scope() ||
            prior.profile() != target.profile()
        {
            return Err(Error::Scope);
        }
        owner.readmit(Some(&self.cut), &next)?;
        check(owner)?;
        let mut scan = Scan::new(owner);
        next.validate(&mut scan)?;
        if self.issued.contains(&key) {
            if self.last.as_ref() == Some(&key) && self.cut == next {
                owner.readmit(Some(&self.cut), &next)?;
                check(owner)?;
                return Ok(&self.plan);
            }
            return Err(Error::Conflict);
        }
        if self.issued.len() >= INDEX_LIMIT {
            return Err(Error::Budget);
        }
        if !contiguous(self.cut.snapshot.frontier(), next.snapshot.frontier())
        {
            return Err(Error::Conflict);
        }
        let changes =
            self.cut.snapshot.changes_to(&next.snapshot, key.clone())?;
        let mut counts = self.counts.clone();
        let plan =
            self.cut
                .transition(&next, &changes, &mut counts, &mut scan)?;
        let output =
            stage(owner, Some(self), &next, Some(&changes), &plan, &counts)?;

        self.issued.insert(key.clone());
        self.last = Some(key);
        self.cut = next;
        self.counts = counts;
        self.plan = plan;
        self.output = output;
        Ok(&self.plan)
    }
}

fn stage<O: Owner>(
    owner: &O,
    prior: Option<&Projection<O>>,
    next: &Cut,
    changes: Option<&ChangeBatch>,
    plan: &Plan,
    counts: &BTreeMap<Ref, u64>,
) -> Result<O::Output, Error> {
    check(owner)?;
    owner.readmit(prior.map(|view| &view.cut), next)?;
    check(owner)?;
    let reusable = prior.filter(|_| !plan.rebuild_required());
    let output = owner.evaluate(Work {
        previous_inputs: reusable.map(|view| view.cut.dependencies()),
        previous: reusable.map(|view| &view.output),
        next,
        changes,
        dirty: plan.dirty(),
        operations: plan.operations(),
        counts,
    })?;
    check(owner)?;
    owner.verify(next, &output)?;
    owner.readmit(prior.map(|view| &view.cut), next)?;
    check(owner)?;
    Ok(output)
}
