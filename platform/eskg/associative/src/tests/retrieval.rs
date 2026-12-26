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
    Snapshot::new(
        "tenant",
        Key::new("scope")?,
        Key::new("profile")?,
        1,
        1,
        records,
        vec![reference(Kind::Selector, "universe")?],
    )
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
    let mut tokens = Vec::new();
    for (passage, text, event, admitted) in raw {
        if admitted {
            tokens.push((passage, Key::new(text)?));
            records.extend([record(passage.clone()), record(event.clone())]);
            links.extend([edge(event, passage, 0), edge(passage, passage, 0)]);
        }
    }
    let graph = snapshot(records)?;
    let segments = tokens
        .iter()
        .map(|(id, token)| Segment {
            id,
            tokens: std::slice::from_ref(token),
            vector: &[1.],
        })
        .collect::<Vec<_>>();
    let index = Index::build(&graph, &segments, 1, 100, &Live)?;
    let hits = index.lexical(&[Key::new("same")?], 1.2, 0.75, &Live)?;
    assert_eq!(
        hits.iter().map(|h| h.target).collect::<Vec<_>>(),
        [&p1, &p2]
    );
    for hit in hits {
        let Signal::Bm25(score) = hit.signal else {
            return Err(Error::InvalidTuple);
        };
        assert!((score - 1.2_f64.ln()).abs() < 1e-14);
    }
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
        &reference(Kind::Run, "result")?,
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

#[test]
fn first_passing_step_and_final_evaluation_budget() -> Result<(), Error> {
    let s = reference(Kind::Event, "s")?;
    let a = reference(Kind::Passage, "a")?;
    let graph = snapshot(vec![record(a.clone()), record(s.clone())])?;
    let links = [edge(&s, &a, 0), edge(&a, &a, 0)];
    let mut config = Profile {
        iterations: 0,
        max_work: 4,
        ..profile()
    };
    let result = run(&graph, &links, &s, config, &Live)?;
    assert_eq!(result.status, Status::Exhausted);
    assert!(result.trace.is_empty() && result.score(&s).is_none());
    config.approximate = true;
    let early = run(&graph, &links, &s, config, &Live)?;
    assert_eq!((early.status, early.step), (Status::Approximate, 0));
    assert_eq!(early.score(&s).map(Mass::value), Some(1.));
    config.iterations = 1;
    assert_eq!(
        run(&graph, &links, &s, config, &Live).err(),
        Some(Error::Budget)
    );
    config.max_work = 8;
    let fixed = run(&graph, &links, &s, config, &Live)?;
    assert_eq!((fixed.status, fixed.step), (Status::Empirical, 1));
    assert_eq!(fixed.trace.len(), 4);
    config.restart = 1.;
    let immediate = run(&graph, &links, &s, config, &Live)?;
    assert_eq!((immediate.status, immediate.step), (Status::Empirical, 0));
    Ok(())
}

#[test]
fn two_cycle_matches_ordered_finite_iteration_bitwise() -> Result<(), Error> {
    let a = reference(Kind::Passage, "a")?;
    let b = reference(Kind::Passage, "b")?;
    let graph = snapshot(vec![record(a.clone()), record(b.clone())])?;
    let mut links = [edge(&b, &a, 0), edge(&a, &b, 0)];
    let (mut left, mut right) = (1_f64, 0_f64);
    for iterations in 0..32 {
        links.reverse();
        let config = Profile {
            iterations,
            approximate: true,
            tolerance: 0.,
            ..profile()
        };
        let result = run(&graph, &links, &a, config, &Live)?;
        assert_eq!(result.step, iterations);
        assert_eq!(
            result.score(&a).map(|m| m.value().to_bits()),
            Some(left.to_bits())
        );
        assert_eq!(
            result.score(&b).map(|m| m.value().to_bits()),
            Some(right.to_bits())
        );
        (left, right) = (0.15 + 0.85 * right, 0.85 * left);
    }
    Ok(())
}

#[test]
fn repeated_roles_tie_and_empty_seed_abstains() -> Result<(), Error> {
    let s = reference(Kind::Assertion, "s")?;
    let a = reference(Kind::Passage, "a")?;
    let b = reference(Kind::Passage, "b")?;
    let graph = snapshot(vec![
        record(s.clone()),
        record(b.clone()),
        record(a.clone()),
    ])?;
    let mut links = [
        edge(&s, &b, 1),
        edge(&s, &b, 2),
        Link {
            weight: 2.,
            ..edge(&s, &a, 0)
        },
    ];
    for link in &mut links {
        link.channel = Relation::OutOfAssertion;
    }
    let config = Profile {
        iterations: 1,
        approximate: true,
        ..profile()
    };
    let result = run(&graph, &links, &s, config, &Live)?;
    assert_eq!(
        result
            .passages()
            .map(|(id, m)| (id, m.value()))
            .collect::<Vec<_>>(),
        [(&a, 0.425), (&b, 0.425)]
    );
    let empty = recall(
        &graph,
        &links,
        &[],
        &reference(Kind::Run, "run")?,
        config,
        &Live,
    )?;
    assert_eq!(empty.status, Status::NoSeeds);
    assert_eq!(empty.influences.len(), 4);
    assert_eq!(empty.passages().count(), 0);
    Ok(())
}

#[test]
fn fail_closed_before_release() -> Result<(), Error> {
    let a = reference(Kind::Passage, "a")?;
    let b = reference(Kind::Passage, "b")?;
    let graph = snapshot(vec![record(a.clone())])?;
    for weight in [f64::INFINITY, f64::NAN, -1.] {
        let link = Link {
            weight,
            ..edge(&a, &a, 0)
        };
        assert_eq!(
            run(&graph, &[link], &a, profile(), &Live).err(),
            Some(Error::InvalidTuple)
        );
    }
    for link in [
        edge(&a, &b, 0),
        edge(&b, &a, 0),
        Link {
            evidence: &b,
            ..edge(&a, &a, 0)
        },
    ] {
        assert_eq!(
            run(&graph, &[link], &a, profile(), &Live).err(),
            Some(Error::Denied)
        );
    }
    assert_eq!(
        run(&graph, &[], &b, profile(), &Live).err(),
        Some(Error::Denied)
    );
    struct Withdraw(std::cell::Cell<u32>);
    impl Cancellation for Withdraw {
        fn cancelled(&self) -> bool {
            self.0.set(self.0.get() + 1);
            self.0.get() >= 4
        }
    }
    assert_eq!(
        run(&graph, &[], &a, profile(), &Withdraw(0.into())).err(),
        Some(Error::Cancelled)
    );
    Ok(())
}

#[test]
fn exact_index_corrections_and_deletion_match_cold_replay() -> Result<(), Error>
{
    let a = reference(Kind::Passage, "a")?;
    let b = reference(Kind::Passage, "b")?;
    let revised = Ref::new("tenant", "workspace", Kind::Passage, "a", "v2")?;
    let first = snapshot(vec![record(a.clone()), record(b.clone())])?;
    let generation = |n, records| {
        Snapshot::new(
            "tenant",
            Key::new("scope")?,
            Key::new("profile")?,
            n,
            n,
            records,
            first.selectors().to_vec(),
        )
    };
    let corrected =
        generation(2, vec![record(revised.clone()), record(b.clone())])?;
    let removed = generation(3, vec![record(b.clone())])?;
    let x = Key::new("x")?;
    let y = Key::new("y")?;
    let left = Segment {
        id: &a,
        tokens: std::slice::from_ref(&x),
        vector: &[1., 2.],
    };
    let right = Segment {
        id: &b,
        tokens: std::slice::from_ref(&y),
        vector: &[2., 1.],
    };
    let changed = Segment {
        id: &revised,
        ..right
    };
    let initial = Index::build(&first, &[left, right], 2, 100, &Live)?;
    let delta = first.changes_to(&corrected, Key::new("update")?)?;
    let updated = initial.advance(&corrected, &delta, &[changed], &Live)?;
    let rebuilt = Index::build(&corrected, &[right, changed], 2, 100, &Live)?;
    assert_eq!(updated, rebuilt);
    assert!(
        updated
            .lexical(std::slice::from_ref(&x), 1.2, 0.75, &Live)?
            .is_empty()
    );
    assert_eq!(
        updated
            .lexical(std::slice::from_ref(&y), 1.2, 0.75, &Live)?
            .len(),
        2
    );
    let delta = corrected.changes_to(&removed, Key::new("delete")?)?;
    let dropped = updated.advance(&removed, &delta, &[], &Live)?;
    assert_eq!(dropped, Index::build(&removed, &[right], 2, 100, &Live)?);
    assert_eq!(
        dropped.distances(&[2., 1.], &Live)?,
        [Hit {
            target: &b,
            signal: Signal::Distance(0.)
        }]
    );
    Ok(())
}

#[test]
fn adjacent_hops_have_no_common_instant() -> Result<(), Error> {
    let a = reference(Kind::Event, "a")?;
    let b = reference(Kind::Observation, "b")?;
    let graph = snapshot(vec![
        Record {
            reference: a.clone(),
            extent: Extent::period(1, 3)?,
        },
        Record {
            reference: b.clone(),
            extent: Extent::period(3, 5)?,
        },
    ])?;
    let window = Extent::period(1, 5)?;
    assert_eq!(common_instant(&graph, &[&a], window, 2, &Live)?, Some(1));
    assert_eq!(common_instant(&graph, &[&b], window, 2, &Live)?, Some(3));
    assert_eq!(common_instant(&graph, &[&a, &b], window, 2, &Live)?, None);
    Ok(())
}

#[test]
fn heterogeneous_seed_channels_and_rank_fusion() -> Result<(), Error> {
    let a = reference(Kind::Passage, "a")?;
    let b = reference(Kind::Passage, "b")?;
    let graph = snapshot(vec![record(a.clone()), record(b.clone())])?;
    let distance = [
        Hit {
            target: &a,
            signal: Signal::Distance(0.1),
        },
        Hit {
            target: &b,
            signal: Signal::Distance(0.2),
        },
    ];
    let lexical = [
        Hit {
            target: &a,
            signal: Signal::Bm25(1.),
        },
        Hit {
            target: &b,
            signal: Signal::Bm25(2.),
        },
    ];
    let channels = [
        Channel {
            hits: &lexical,
            coefficient: 3.,
            cap: 1,
            offset: 1.,
        },
        Channel {
            hits: &distance,
            coefficient: 1.,
            cap: 1,
            offset: 1.,
        },
    ];
    let fused = fuse(&graph, &channels, 20, &Live)?;
    assert_eq!(
        fused,
        [
            Hit {
                target: &b,
                signal: Signal::Fusion(1.5)
            },
            Hit {
                target: &a,
                signal: Signal::Fusion(0.5)
            }
        ]
    );
    let result = recall(
        &graph,
        &[],
        &channels,
        &reference(Kind::Run, "run")?,
        profile(),
        &Live,
    )?;
    assert_eq!(result.score(&a).map(Mass::value), Some(0.25));
    assert_eq!(result.score(&b).map(Mass::value), Some(0.75));
    Ok(())
}

#[test]
fn zero_row_channel_does_not_scale_active_rows() -> Result<(), Error> {
    let s = reference(Kind::Assertion, "s")?;
    let a = reference(Kind::Passage, "a")?;
    let graph = snapshot(vec![record(a.clone()), record(s.clone())])?;
    let active = edge(&s, &a, 0);
    let inactive = Link {
        channel: Relation::Similarity,
        weight: 0.,
        ..edge(&s, &s, 0)
    };
    let config = Profile {
        coefficients: [0., 0., f64::MIN_POSITIVE, f64::MAX],
        ..profile()
    };
    let baseline = run(&graph, &[active], &s, config, &Live)?;
    let expanded = run(&graph, &[active, inactive], &s, config, &Live)?;
    assert_eq!(baseline.score(&a), expanded.score(&a));
    Ok(())
}

#[test]
fn generated_numeric_inputs_reject_invalid_signal_even_below_cap()
-> Result<(), Error> {
    let a = reference(Kind::Passage, "a")?;
    let b = reference(Kind::Passage, "b")?;
    let graph = snapshot(vec![record(a.clone()), record(b.clone())])?;
    let consumer = reference(Kind::Run, "check")?;
    for exponent in 0_u64..2048 {
        for sign in [0_u64, 1] {
            let value = f64::from_bits((sign << 63) | (exponent << 52) | 1);
            let hits = [
                Hit {
                    target: &a,
                    signal: Signal::Distance(0.),
                },
                Hit {
                    target: &b,
                    signal: Signal::Distance(value),
                },
            ];
            let channels = [Channel {
                hits: &hits,
                coefficient: 1.,
                cap: 1,
                offset: 1.,
            }];
            let result =
                recall(&graph, &[], &channels, &consumer, profile(), &Live);
            if value.is_finite() && value >= 0. {
                let staged = result?;
                assert_eq!(staged.score(&a).map(Mass::value), Some(1.));
                assert!(
                    staged.influences.iter().any(|entry| entry.input == b)
                );
            } else {
                assert_eq!(result.err(), Some(Error::InvalidTuple));
            }
        }
    }
    Ok(())
}
