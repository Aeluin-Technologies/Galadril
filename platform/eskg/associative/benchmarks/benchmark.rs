//! Frozen differential controls and bounded native measurements.
#![forbid(unsafe_code)]

use eskg_core::{Cancellation, Error, Key, Kind, Record, Ref, Snapshot};

mod updates;
mod walk;

#[test]
fn extracted_hipporag_undirected_control() -> Result<(), Error> {
    let expected = [
        (
            0,
            [
                0.2847164522873923,
                0.21131992515669382,
                0.21131992515669382,
                0.06576992927857149,
                0.03681960914607186,
                0.1796219363831897,
                0.010432222591387024,
                0.0,
            ],
        ),
        (
            3,
            [
                0.0986548939178572,
                0.15475277477310934,
                0.15475277477310934,
                0.26785884692345546,
                0.14995390991324073,
                0.13153985855714295,
                0.04248694114208487,
                0.0,
            ],
        ),
        (7, [0., 0., 0., 0., 0., 0., 0., 1.]),
    ];
    for (seed, scores) in expected {
        let actual = walk::small(seed)?;
        assert_eq!(actual.len(), scores.len());
        let mut maximum = 0_f64;
        for (reference, observed) in scores.iter().zip(&actual) {
            maximum = maximum.max((reference - observed).abs());
            assert!((reference - observed).abs() <= 2e-11);
        }
        println!(
            "extracted_prpack seed={seed} components=8 max_abs_error={maximum:.4e}"
        );
        for (&a, &b) in scores.iter().zip(&actual) {
            for (&c, &d) in scores.iter().zip(&actual) {
                if a > c {
                    assert!(b > d);
                }
                if a == c {
                    assert!((b - d).abs() <= 4e-11);
                }
            }
        }
    }
    Ok(())
}

#[test]
fn temporal_star_spectrum() -> Result<(), Error> {
    for (instant, count) in [
        (0, 1024),
        (1, 2048),
        (3, 4096),
        (7, 8192),
        (8, 7168),
        (14, 1024),
    ] {
        let stats = walk::temporal(instant)?;
        assert_eq!(stats.degree, count);
        assert!(stats.l1 <= 2e-10);
        assert_eq!(stats.arcs, 2 * count);
    }
    Ok(())
}

#[test]
fn incremental_postings_match_reconstruction() -> Result<(), Error> {
    for edits in [1, 32, 256] {
        let result = updates::compare(edits)?;
        assert_eq!(result.changes, 3 * edits);
        assert_eq!(result.documents, 4096);
        assert_eq!(result.replacements, 2 * edits);
    }
    Ok(())
}

struct Active;
impl Cancellation for Active {
    fn cancelled(&self) -> bool {
        false
    }
}

fn id(kind: Kind, key: &str, revision: &str) -> Result<Ref, Error> {
    Ref::new("bench", "generated", kind, key, revision)
}

fn snapshot(records: Vec<Record>, cut: u64) -> Result<Snapshot, Error> {
    Snapshot::new(
        "bench",
        Key::new("synthetic")?,
        Key::new("native-v1")?,
        cut,
        cut,
        records,
        vec![id(Kind::Selector, "readable", &cut.to_string())?],
    )
}
