use std::mem::size_of_val;
use std::time::Instant;

use eskg_associative::{
    Channel, Hit, Link, Profile, Recall, Relation, Signal, Status, recall,
};
use eskg_core::{Error, Extent, Kind, Record, Ref, Snapshot};

use super::{Active, id, snapshot};

fn link<'a>(
    from: &'a Ref,
    to: &'a Ref,
    ordinal: u32,
    weight: f64,
) -> Link<'a> {
    Link {
        from,
        to,
        evidence: from,
        ordinal,
        channel: Relation::Mention,
        weight,
    }
}

fn solve<'a>(
    view: &'a Snapshot,
    links: &[Link<'a>],
    seed: &'a Ref,
) -> Result<Recall<'a>, Error> {
    let hits = [Hit {
        target: seed,
        signal: Signal::Prior(1.),
    }];
    let channels = [Channel {
        hits: &hits,
        coefficient: 1.,
        cap: 1,
        offset: 1.,
    }];
    let profile = Profile {
        restart: 0.15,
        tolerance: 1e-11,
        iterations: 200,
        approximate: false,
        max_items: 25_000,
        max_work: 5_000_000,
        coefficients: [1.; 4],
    };
    let result = recall(
        view,
        links,
        &channels,
        &id(Kind::Run, "cold", "1")?,
        profile,
        &Active,
    )?;
    assert_eq!(result.status, Status::Empirical);
    assert!(result.residual.is_some_and(|r| r <= 1.5e-12));
    Ok(result)
}

fn passage(i: u32) -> Result<Record, Error> {
    Ok(Record {
        reference: id(Kind::Passage, &format!("p{i:05}"), "1")?,
        extent: Extent::Point(0),
    })
}

pub(super) fn small(seed: usize) -> Result<Vec<f64>, Error> {
    let view = snapshot((0..8).map(passage).collect::<Result<_, _>>()?, 1)?;
    let address = |n: usize| {
        view.records()
            .get(n)
            .map(|row| &row.reference)
            .ok_or(Error::Unavailable)
    };
    let edges = [
        (0, 1, 3.),
        (0, 2, 3.),
        (1, 3, 1.),
        (2, 3, 1.),
        (3, 4, 2.),
        (1, 5, 4.),
        (2, 5, 4.),
        (4, 6, 1.),
    ];
    let mut links = vec![];
    for (ordinal, (a, b, weight)) in (0..).zip(edges) {
        let (left, right) = (address(a)?, address(b)?);
        links.extend([
            link(left, right, ordinal, weight),
            link(right, left, ordinal, weight),
        ]);
    }
    let result = solve(&view, &links, address(seed)?)?;
    assert_eq!(result.passages().count(), 8);
    view.records()
        .iter()
        .map(|r| {
            result
                .score(&r.reference)
                .map(|score| score.value())
                .ok_or(Error::Unavailable)
        })
        .collect()
}

pub(super) struct Stats {
    pub degree: usize,
    pub arcs: usize,
    pub l1: f64,
}

pub(super) fn temporal(instant: i64) -> Result<Stats, Error> {
    let mut records = vec![];
    for n in 0..8192 {
        let start = i64::from(n / 1024);
        let extent = Extent::period(start, start + 8)?;
        if extent.contains(instant) {
            records.push(Record {
                extent,
                ..passage(n)?
            });
        }
    }
    let hub = id(Kind::Event, "hub", "1")?;
    records.push(Record {
        reference: hub.clone(),
        extent: Extent::From(0),
    });
    let view = snapshot(records, 1)?;
    let degree = view.records().len() - 1;
    let mut links = Vec::with_capacity(2 * degree);
    let leaves = view
        .records()
        .iter()
        .filter(|row| row.reference.kind() == Kind::Passage);
    for (ordinal, leaf) in (0..).zip(leaves) {
        links.extend([
            link(&hub, &leaf.reference, ordinal, 1.),
            link(&leaf.reference, &hub, 0, 1.),
        ]);
    }
    let expected_hub = 1. / 1.85;
    let expected_leaf = (1. - expected_hub) /
        f64::from(u32::try_from(degree).map_err(|_| Error::Budget)?);
    let mut maximum = 0_f64;
    let mut baseline = None;
    for repetition in 0..3 {
        if repetition > 0 {
            links.reverse();
        }
        let start = Instant::now();
        let result = solve(&view, &links, &hub)?;
        let elapsed = start.elapsed().as_nanos();
        let center = result.score(&hub).ok_or(Error::Unavailable)?.value();
        let mut l1 = (center - expected_hub).abs();
        let mut ranking = Vec::with_capacity(degree);
        for (reference, mass) in result.passages() {
            l1 += (mass.value() - expected_leaf).abs();
            ranking.push((reference, mass.value().to_bits()));
        }
        assert_eq!(ranking.len(), degree);
        assert!(ranking.is_sorted());
        assert_eq!(result.trace.len(), view.records().len() + links.len());
        let fingerprint = (result.step, center.to_bits(), ranking);
        if let Some(first) = &baseline {
            assert!(
                first == &fingerprint,
                "walk replay mismatch at {instant}"
            );
        } else {
            baseline = Some(fingerprint);
        }
        maximum = maximum.max(l1);
        let payload = size_of_val(links.as_slice()) +
            size_of_val(result.trace.as_slice()) +
            size_of_val(result.influences.as_slice());
        println!(
            "native_ppr instant={instant} leaves={degree} arcs={} repetition={repetition} elapsed_ns={elapsed} residual_evals={} l1={l1:.4e} inline_payload_bytes={payload}",
            links.len(),
            result.step + 1
        );
    }
    Ok(Stats {
        degree,
        arcs: links.len(),
        l1: maximum,
    })
}
