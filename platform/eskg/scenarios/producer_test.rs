//! Private producer doubles. No database or live service is contacted.
//!
//! The ten row changes cross ten structural evidence shapes. Compare
//! normalized proof occurrences, edit batches and decision inputs without
//! case numbers, seeds or signatures. This checks distinct fixture traces
//! inside one binary. The debug representation is not a storage format.
//!
//! The only certified conclusion is disagreement at one endpoint and
//! instant. Opposing reports are checked GOL contributions. The two
//! identity candidates stay outside the ground facts. Their distribution
//! is a control dependency of the certificate. Both generations of
//! explanations remain readable in the private journal. Every release
//! checks the selected evidence and all consumed predecessor revisions.
//!
//! Identity proposals, re-pinning a deployment profile, replacing a model
//! namespace and the review of a denied alternative are contract fixtures.
//! They do not execute migrations, train models, authorize public answers
//! or implement identity changes. Test keys have no deployment authority.
#![forbid(unsafe_code)]

use std::collections::BTreeSet;

use eskg_core::{Error, Kind, Ref};

mod graph;
mod producers;
mod read;
mod workflow;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Change {
    Late,
    Partial,
    Withdraw,
    Oppose,
    Expire,
    Rule,
    Ontology,
    Model,
    Merge,
    Split,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum Shape {
    Chain,
    Diamond,
    Duplicate,
    Alternatives,
    Orphan,
    Seeded,
    Roles,
    Fanout,
    Foreign,
    Hidden,
}

type Result<T> = std::result::Result<T, Error>;

fn item(kind: Kind, number: u32, revision: u64) -> Result<Ref> {
    Ref::new(
        "tenant",
        "fixture",
        kind,
        &format!("00000000-0000-4000-8000-{number:012}"),
        &revision.to_string(),
    )
}

/// Inputs and independent signed conclusion for one private publication.
pub struct Generation {
    /// The exact program the producer used for its signed certificate.
    pub program: galadril_ontology::rules::Program,
    /// Current assertions and the retained structural history.
    pub cut: eskg_gol::maintenance::Cut,
    /// The ground disagreement atom at valid instant seven.
    pub goal: galadril_ontology::deduction::Atom,
    /// Whether the producer proved that atom.
    pub present: bool,
}

/// Verify all producer messages and return both generations of each case.
///
/// # Errors
/// Rejects invalid fixture inputs, failed validation or untrusted signatures.
///
/// # Panics
/// This test-only oracle asserts that all 100 normalized histories are
/// distinct and that both cuts satisfy each independent fixture expectation.
pub fn histories() -> Result<Vec<[Generation; 2]>> {
    use Change::*;
    use Shape::*;
    let initial = producers::compile(1)?;
    let migrated = producers::compile(2)?;
    assert_ne!(initial.pin(), migrated.pin());
    let mut traces = BTreeSet::new();
    let mut cases = Vec::new();
    for change in [
        Late, Partial, Withdraw, Oppose, Expire, Rule, Ontology, Model, Merge,
        Split,
    ] {
        for shape in [
            Chain,
            Diamond,
            Duplicate,
            Alternatives,
            Orphan,
            Seeded,
            Roles,
            Fanout,
            Foreign,
            Hidden,
        ] {
            let case = traces.len();
            let trace =
                workflow::run(change, shape, case, &initial, &migrated);
            assert!(
                trace.is_ok(),
                "{change:?}/{shape:?}: {:?}",
                trace.as_ref().err()
            );
            let (normalized, generations) = trace?;
            assert!(
                traces.insert(normalized),
                "repeated normalized trace {change:?}/{shape:?}"
            );
            cases.push(generations);
        }
    }
    assert_eq!(traces.len(), 100);
    Ok(cases)
}

#[test]
fn one_hundred_distinct_producer_workflows() -> Result<()> {
    assert_eq!(histories()?.len(), 100);
    Ok(())
}

#[test]
fn signatures_bind_payload_publisher_and_cut() -> Result<()> {
    use producers::Publisher::{Amarth, Linkage, Vision};
    for (actor, wrong) in
        [(Vision, Linkage), (Linkage, Amarth), (Amarth, Vision)]
    {
        let signed = actor.sign(3, 1, b"record")?;
        assert!(actor.verify(3, 1, b"record", &signed).is_ok());
        assert_eq!(
            actor.verify(3, 1, b"changed", &signed),
            Err(Error::Denied)
        );
        assert_eq!(actor.verify(3, 2, b"record", &signed), Err(Error::Denied));
        assert_eq!(actor.verify(4, 1, b"record", &signed), Err(Error::Denied));
        assert_eq!(wrong.verify(3, 1, b"record", &signed), Err(Error::Denied));
    }
    Ok(())
}
