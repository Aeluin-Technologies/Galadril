//! Project declared graph labels, then combine only the per-space positions.

use std::collections::{BTreeMap, BTreeSet};

use anyhow::{Context, Result, ensure};
use galadril_ontology::instance::Instance;
use serde_json::{Value, json};

use crate::domain::profiled_embedding::ProfiledEmbedding;

/// One synthetic text can stand for several indistinguishable participants.
/// The map keys are the complete encoder inputs. Values stay in Gateway.
pub(super) fn labels(
    rows: &[Instance],
) -> Result<BTreeMap<String, Vec<&Instance>>> {
    let mut participants = BTreeMap::new();
    for row in rows {
        participants.insert(
            row.instance_id.as_str(),
            (row, BTreeSet::<String>::new()),
        );
    }
    for row in rows {
        let mut roles = BTreeSet::new();
        for (role, targets) in &row.body.roles {
            for id in targets {
                let (endpoint, links) = participants
                    .get_mut(id.as_str())
                    .context("Missing graph endpoint")?;
                ensure!(
                    row.definition.kind == "relation" &&
                        endpoint.definition.kind == "entity",
                    "Invalid graph topology"
                );
                links.insert(format!("{} {role}", row.definition.symbol));
                roles.insert(format!("{role} {}", endpoint.definition.symbol));
            }
        }
        participants
            .get_mut(row.instance_id.as_str())
            .context("Missing graph member")?
            .1
            .extend(roles);
    }
    let mut groups = BTreeMap::<String, Vec<&Instance>>::new();
    for (row, links) in participants.into_values() {
        let mut label = row.definition.symbol.clone();
        for link in links {
            label.push(' ');
            label.push_str(&link);
        }
        ensure!(label.len() <= 4096, "Graph label budget exceeded");
        groups.entry(label).or_default().push(row);
    }
    Ok(groups)
}

/// Both operands have passed execution, dimension and unit-norm checks.
/// Smaller distances rank first, exclusively inside this space.
pub(super) fn distance(
    query: &ProfiledEmbedding,
    indexed: &ProfiledEmbedding,
) -> Result<f64> {
    ensure!(
        query.contract() == indexed.contract(),
        "Incompatible encoders"
    );
    let pairs = query.as_slice().iter().zip(indexed.as_slice());
    match query.contract().metric() {
        "cosine" => Ok(1. -
            pairs
                .map(|(&left, &right)| f64::from(left) * f64::from(right))
                .sum::<f64>()),
        "l2" => Ok(pairs
            .map(|(&left, &right)| {
                (f64::from(left) - f64::from(right)).powi(2)
            })
            .sum()),
        _ => anyhow::bail!("Unsupported distance"),
    }
}

/// Equal distances share the same position. UUIDs only break final ties.
#[derive(Default)]
pub(super) struct Ballot<'a> {
    votes: BTreeMap<(&'a str, u64), f64>,
}

impl<'a> Ballot<'a> {
    pub(super) fn add(&mut self, mut results: Vec<(&'a Instance, f64)>) {
        results.sort_unstable_by(|a, b| a.1.total_cmp(&b.1));
        let mut rank = 0;
        let mut previous: Option<f64> = None;
        for (position, (row, distance)) in (1u32..).zip(results) {
            if previous.is_none_or(|d| d.total_cmp(&distance).is_ne()) {
                rank = position;
                previous = Some(distance);
            }
            let key = (row.instance_id.as_str(), row.revision);
            *self.votes.entry(key).or_default() +=
                1. / (60. + f64::from(rank));
        }
    }

    pub(super) fn hits(self, limit: u16) -> Value {
        let mut ordered: Vec<_> = self.votes.into_iter().collect();
        ordered.sort_unstable_by(|a, b| {
            b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0))
        });
        Value::Array(
            (1u16..)
                .zip(ordered)
                .take(usize::from(limit))
                .map(|(rank, ((instance_id, revision), _))| {
                    json!({"instance_id":instance_id,"revision":revision,
                    "rank":rank,"source":"gol_association"})
                })
                .collect(),
        )
    }
}
