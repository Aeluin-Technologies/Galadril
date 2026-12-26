use crate::domain::{
    channels::seeds,
    incidence::transitions,
    walk::{check, solve},
};
use crate::{Channel, Contribution, Link, Mass, Profile, Status};
use eskg_core::{
    Cancellation, Error, Influence, InfluenceKind, Kind, Ref, Snapshot,
};
use std::collections::BTreeMap;

/// Private result. The host retains the complete query and profile manifest
/// and must reauthorize every dependency, including on abstention.
#[derive(Debug)]
pub struct Recall<'a> {
    /// Termination category.
    pub status: Status,
    /// Number of completed updates.
    pub step: u32,
    /// L1 residual of this iterate, absent when there were no seeds.
    pub residual: Option<f64>,
    /// Full ordered explanation for the returned step.
    pub trace: Vec<Contribution<'a>>,
    /// Includes every competitor and selector, even without a hit.
    pub influences: Vec<Influence>,
    scores: BTreeMap<&'a Ref, Mass>,
    passages: Vec<(&'a Ref, Mass)>,
}

impl<'a> Recall<'a> {
    /// Lookup by exact address. Abstentions never expose partial scores.
    pub fn score(&self, id: &Ref) -> Option<Mass> {
        self.scores.get(id).copied()
    }
    /// All eligible passage occurrences in descending order with canonical ties.
    pub fn passages(&self) -> impl Iterator<Item = (&'a Ref, Mass)> + '_ {
        self.passages.iter().copied()
    }
}

fn budget(
    graph: &Snapshot,
    links: &[Link<'_>],
    channels: &[Channel<'_>],
    limit: usize,
) -> Result<(), Error> {
    let counts = [
        graph.records().len(),
        graph.selectors().len(),
        links.len(),
        channels.len(),
    ];
    let items = counts
        .into_iter()
        .chain(channels.iter().map(|channel| channel.hits.len()));
    let mut remaining = limit;
    for n in items {
        remaining = remaining.checked_sub(n).ok_or(Error::Budget)?;
    }
    Ok(())
}

/// Cold native walk on one preauthorized temporal view. The host admits all
/// directed link sites and raw signals before constructing these arguments.
/// Endpoints and evidence must resolve exactly in this snapshot. No inferred
/// reverse edges, global statistics, automatic fallback or release occurs.
///
/// # Errors
/// Rejects missing controls, unavailable endpoints, invalid arithmetic,
/// conflicting occurrences, cancellation and exhausted work quotas.
pub fn recall<'a>(
    graph: &'a Snapshot,
    links: &[Link<'a>],
    channels: &[Channel<'_>],
    consumer: &Ref,
    profile: Profile,
    cancel: &dyn Cancellation,
) -> Result<Recall<'a>, Error> {
    check(cancel)?;
    if consumer.kind() != Kind::Run
        || consumer.tenant() != graph.tenant()
        || graph.selectors().is_empty()
    {
        return Err(Error::Scope);
    }
    budget(graph, links, channels, profile.max_items)?;
    let ids: Vec<_> = graph.records().iter().map(|r| &r.reference).collect();
    let positions = ids.iter().copied().zip(0..).collect::<BTreeMap<_, _>>();
    if positions.contains_key(consumer) {
        return Err(Error::Conflict);
    }
    let rows = transitions(links, &positions, profile.coefficients)?;
    check(cancel)?;
    let p = seeds(channels, &positions)?;
    let outcome = solve(&rows, &ids, p, profile, cancel)?;
    let scores: BTreeMap<_, _> =
        ids.iter().copied().zip(outcome.scores).collect();
    let mut passages: Vec<_> = scores
        .iter()
        .filter(|(id, _)| id.kind() == Kind::Passage)
        .map(|(&id, &mass)| (id, mass))
        .collect();
    passages.sort_unstable_by(|(a, x), (b, y)| {
        y.value().total_cmp(&x.value()).then(a.cmp(b))
    });
    let mut influences = vec![];
    for (n, input) in ids.into_iter().chain(graph.selectors()).enumerate() {
        influences.push(Influence {
            input: input.clone(),
            consumer: consumer.clone(),
            kind: InfluenceKind::Associative,
            site: 0,
            group: 0,
            occurrence: u32::try_from(n).map_err(|_| Error::Budget)?,
        });
    }
    check(cancel)?;
    Ok(Recall {
        status: outcome.status,
        step: outcome.step,
        residual: outcome.residual,
        trace: outcome.trace,
        influences,
        scores,
        passages,
    })
}
