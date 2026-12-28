//! Independent indexing of the frozen field map. This verifier never
//! estimates an effect or infers the randomization mechanism.

use std::collections::BTreeMap;

use serde::Deserialize;
use sha2::{Digest, Sha256};
use study_receipts::{Evidence, Occurrence};

use super::Error;

const SOURCE: &[u8] = include_bytes!("../fixtures/yates.oats.txt");
const PLAN: &[u8] = include_bytes!("../../PAIRED_TRIAL.md");
const ARCHIVE: &[u8] = include_bytes!("../fixtures/yates.replay.json");

type Position = [u8; 2];
type Allocation = [Position; 4];

/// Only the two fields needed to check the source projection are decoded.
/// The entire original archive is independently pinned and carried intact.
#[derive(Deserialize)]
struct Report {
    evidence: Contrasts,
}

#[derive(Deserialize)]
struct Contrasts {
    pair_order: [String; 18],
    differences: [f64; 18],
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Offer {
    version: u8,
    source: String,
    plan: String,
    archive: String,
    allocations: [Allocation; 18],
}

impl Offer {
    pub(super) fn proposed(&self) -> Result<Layout<'_>, Error> {
        if self.version != 1 ||
            self.source != digest(SOURCE) ||
            self.plan != digest(PLAN)
        {
            return Err("unsupported input".into());
        }
        let revision = Sha256::digest(SOURCE).into();
        let mut roster = Vec::with_capacity(72);
        let mut selection = Vec::with_capacity(36);
        for group in self.allocations {
            let ids = group.map(|pos| occurrence(revision, pos));
            let [control, _, _, treated] = ids;
            roster.extend(ids);
            selection.extend([control, treated]);
        }
        Ok(Layout {
            archive: self.archive.as_bytes(),
            roster,
            selection,
        })
    }
}

fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

// The revision binds every cell of the original TSV. The two fixed-width
// coordinates identify one physical unit within it.
fn occurrence(revision: [u8; 32], position: Position) -> Occurrence {
    Sha256::new()
        .chain_update(revision)
        .chain_update(position)
        .finalize()
        .into()
}

pub(super) struct Layout<'a> {
    archive: &'a [u8],
    roster: Vec<Occurrence>,
    selection: Vec<Occurrence>,
}

impl Layout<'_> {
    pub(super) fn evidence(&self) -> Evidence<'_> {
        Evidence {
            source: SOURCE,
            plan: PLAN,
            archive: self.archive,
            roster: &self.roster,
            selection: &self.selection,
        }
    }
}

/// Derive the admitted roster entirely from reviewed fixtures, with no
/// candidate-supplied row labels or choices about the population.
pub(super) fn reference() -> Result<Layout<'static>, Error> {
    if digest(SOURCE) !=
        "b8947828cd4afcb99bd00baac290142f399fb8f13c9494953f042af813bfca83" ||
        digest(PLAN) !=
            "72267bd419937e506b4f82613da768937aea68bda6684cd044ac5a900c66f479" ||
        digest(ARCHIVE) !=
            "d0d3ae97bb64544e78f535f47f97d10c20091130190b3888017bb34797ed0685"
    {
        return Err("unreviewed fixture".into());
    }
    let revision = Sha256::digest(SOURCE).into();
    let mut map = BTreeMap::new();
    for row in std::str::from_utf8(SOURCE)?.lines().skip(1) {
        let fields: Vec<_> = row.split('\t').collect();
        let [r, c, _, dose, variety, block, grain, _] = fields.as_slice()
        else {
            return Err("invalid TSV".into());
        };
        let position: Position = [r.parse()?, c.parse()?];
        if map
            .insert(
                (format!("{block}_{variety}"), *dose),
                (occurrence(revision, position), grain.parse::<f64>()?),
            )
            .is_some()
        {
            return Err("duplicate allocation".into());
        }
    }

    let report: Report = serde_json::from_slice(ARCHIVE)?;
    let contrasts = report.evidence;
    let mut roster = Vec::with_capacity(72);
    let mut selection = Vec::with_capacity(36);
    for (label, difference) in
        contrasts.pair_order.into_iter().zip(contrasts.differences)
    {
        let mut take =
            |dose| map.remove(&(label.clone(), dose)).ok_or("missing dose");
        let (control, low) = take("0")?;
        let (a, _) = take("0.2")?;
        let (b, _) = take("0.4")?;
        let (treated, high) = take("0.6")?;
        // These observations are exact multiples of one quarter pound.
        if (high - low).to_bits() != difference.to_bits() {
            return Err("mismatched grain difference".into());
        }
        // Select by source dose, independently of the transport's offsets.
        roster.extend([control, a, b, treated]);
        selection.push(control);
        selection.push(treated);
    }
    if !map.is_empty() {
        return Err("unaccounted input".into());
    }
    Ok(Layout {
        archive: ARCHIVE,
        roster,
        selection,
    })
}
