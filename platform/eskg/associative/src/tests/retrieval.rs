use super::super::*;

#[test]
fn duplicate_text_retains_distinct_events_despite_denied_hub()
-> Result<(), Error> {
    let cold = paired_recall(false)?;
    let attacked = paired_recall(true)?;
    assert_eq!(cold, attacked);
    assert_eq!(
        cold,
        [("p1".to_owned(), 0.85_f64.to_bits()), ("p2".to_owned(), 0)]
    );
    Ok(())
}

use eskg_core::{
    Cancellation, Error, Extent, Key, Kind, Record, Ref, Snapshot,
};

struct Live;
impl Cancellation for Live {
    fn cancelled(&self) -> bool {
        false
    }
}

fn reference(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("tenant", "workspace", kind, key, "v1")
}

fn snapshot(records: Vec<Record>) -> Result<Snapshot, Error> {
    Ok(Snapshot {
        scope: Key::new("scope")?,
        profile: Key::new("profile")?,
        cut: 1,
        frontier: 1,
        records,
        selectors: vec![reference(Kind::Selector, "universe")?],
    })
}

fn record(reference: Ref) -> Record {
    Record {
        reference,
        extent: Extent::Point(1),
    }
}

fn edge<'a>(from: &'a Ref, to: &'a Ref, ordinal: u32) -> Link<'a> {
    Link {
        from,
        to,
        evidence: from,
        ordinal,
        channel: Relation::Mention,
        weight: 1.,
    }
}

fn profile() -> Profile {
    Profile {
        restart: 0.15,
        tolerance: 1e-12,
        iterations: 256,
        approximate: false,
        max_items: 100,
        max_work: 100_000,
        coefficients: [1.; 4],
    }
}

fn paired_recall(attack: bool) -> Result<Vec<(String, u64)>, Error> {
    let p1 = reference(Kind::Passage, "p1")?;
    let p2 = reference(Kind::Passage, "p2")?;
    let a = reference(Kind::Event, "a")?;
    let b = reference(Kind::Event, "b")?;
    let hub = reference(Kind::Concept, "hidden")?;
    let mut raw = vec![(&p1, "same", &a, true), (&p2, "same", &b, true)];
    if attack {
        raw.extend(std::iter::repeat_n((&hub, "same", &a, false), 1025));
        raw.reverse();
    }
    let mut records = vec![];
    let mut links = vec![];
    for (passage, _, event, admitted) in raw {
        if admitted {
            records.extend([record(passage.clone()), record(event.clone())]);
            links.extend([edge(event, passage, 0), edge(passage, passage, 0)]);
        }
    }
    let graph = snapshot(records)?;
    let result = run(&graph, &links, &a, profile(), &Live)?;
    Ok(result
        .passages()
        .map(|(id, mass)| (id.key().to_owned(), mass.value().to_bits()))
        .collect())
}

fn run<'a>(
    graph: &'a Snapshot,
    links: &[Link<'a>],
    seed: &'a Ref,
    config: Profile,
    cancel: &dyn Cancellation,
) -> Result<Recall<'a>, Error> {
    let hits = [Hit {
        target: seed,
        signal: Signal::Recognition(1.0),
    }];
    let channels = [Channel {
        hits: &hits,
        coefficient: 1.,
        cap: 1,
        offset: 1.,
    }];
    recall(
        graph,
        links,
        &channels,
        reference(Kind::Run, "result")?,
        config,
        cancel,
    )
}

#[test]
fn all_three_vertex_digraphs_match_rational_solve() -> Result<(), Error> {
    let vertices = [
        reference(Kind::Passage, "a")?,
        reference(Kind::Passage, "b")?,
        reference(Kind::Passage, "c")?,
    ];
    let graph = snapshot(vertices.clone().map(record).into())?;
    for mask in 0..512 {
        let matrix = std::array::from_fn(|i| {
            std::array::from_fn(|j| (mask >> (3 * i + j)) & 1)
        });
        let mut links = vec![];
        for (row, from) in matrix.iter().zip(&vertices) {
            for ((weight, to), ordinal) in row.iter().zip(&vertices).zip(0..) {
                if *weight != 0 {
                    links.push(edge(from, to, ordinal));
                }
            }
        }
        let [seed, ..] = &vertices;
        let result = run(&graph, &links, seed, profile(), &Live)?;
        let expected = super::oracle::stationary(matrix);
        for (id, mass) in vertices.iter().zip(expected) {
            let found = result.score(id).ok_or(Error::Unavailable)?.value();
            assert!((mass - found).abs() < 2e-12, "mask {mask}");
        }
    }
    Ok(())
}
