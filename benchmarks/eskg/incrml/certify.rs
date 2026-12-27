//! Test-only IncRML cohort. No authority to publish observations.
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, BufRead};

use anyhow::{Context, Result, ensure};
use eskg_core::{
    Dependency, DependencyRole as Role, Error, Justification, Key, Kind, Ref,
};
use eskg_gol::maintenance::{Cut, State, Strategy};
use galadril_ontology::certification::Pin;
use galadril_ontology::deduction::Atom;
use galadril_ontology::rules::{Polarity, Program};
use sha2::{Digest, Sha256};

const RULES: &str = "
domain Slot = A | B | C | D | E | F | G | H | I | J | K | L | M | N | O | P;
input Matches(Slot);
output Original(Slot);
rule same: Original(?x) :- Matches(?x);
rule altered: !Original(?x) :- !Matches(?x);
";
const NAMES: [&str; 16] = [
    "A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L", "M", "N", "O",
    "P",
];

fn checked<T>(value: Result<T, Error>) -> Result<T> {
    value.map_err(|error| anyhow::anyhow!("component refused {error:?}"))
}

fn digest(label: &str) -> bool {
    label.len() == 64 &&
        label
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn occurrence(
    cut: &mut Cut,
    key: &str,
    value: &str,
    atom: Atom,
) -> Result<(), Error> {
    let issue =
        |kind, name: &str| Ref::new("benchmark", "incrml", kind, name, value);
    let reading = issue(Kind::Observation, key)?;
    let claim = issue(Kind::Assertion, key)?;
    let activity = issue(Kind::Activity, key)?;
    cut.proofs.push(Justification::new(
        issue(Kind::Evidence, &format!("o{key}"))?,
        reading.clone(),
        activity.clone(),
        vec![Dependency::new(Role::Source, issue(Kind::Source, key)?)?],
    )?);
    cut.proofs.push(Justification::new(
        issue(Kind::Evidence, &format!("a{key}"))?,
        claim.clone(),
        activity,
        vec![Dependency::new(Role::Observation, reading)?],
    )?);
    if cut.claims.insert(claim, atom).is_some() {
        return Err(Error::Conflict);
    }
    Ok(())
}

fn atoms(program: &Program, name: &str, unchanged: bool) -> Result<[Atom; 2]> {
    let polarity = if unchanged {
        Polarity::Support
    } else {
        Polarity::Refute
    };
    Ok([
        program.atom("Matches", &[name], polarity)?,
        program.atom("Original", &[name], polarity)?,
    ])
}

fn main() -> Result<()> {
    let mut args = std::env::args().skip(1);
    let population = args.next().context("missing population")?;
    let count = match population.as_str() {
        "BlueBike" => 1440u64,
        "NMBS" => 7,
        "KMI" => 144,
        "VVC" => 28_761,
        _ => anyhow::bail!("unknown population"),
    };
    let binding = args.next().context("missing archive or manifest digest")?;
    let changes = args.next().context("missing CHANGE digest")?;
    ensure!(digest(&binding) && digest(&changes) && args.next().is_none());
    let archive: [u8; 32] =
        Sha256::digest(format!("{binding}{changes}")).into();
    let mut lines = io::stdin().lock().lines();
    let header = lines.next().context("missing cohort")??;
    let keys = header.split_ascii_whitespace().collect::<Vec<_>>();
    ensure!(
        keys.len() == NAMES.len() &&
            keys.iter().all(|key| digest(key)) &&
            keys.windows(2).all(|pair| pair.first() < pair.last())
    );
    let collection: [u8; 32] =
        Sha256::digest(format!("incrml-gol-v1/{population}/{header}")).into();
    let program = Program::compile(RULES)?;
    let mut active: Option<State> = None;
    let mut base = BTreeMap::new();
    let mut chain = Sha256::new();
    let mut transitions = 0usize;
    let mut covered = 0usize;
    for revision in 1..=count {
        let row = lines.next().context("missing prefix")??;
        let mut fields = row.split_ascii_whitespace();
        let present =
            fields.next().context("presence mask")?.parse::<u16>()?;
        let changed = fields.next().context("change mask")?.parse::<u16>()?;
        ensure!(changed & !present == 0);
        let raw: [u8; 32] = Sha256::digest(format!("{revision}/{row}")).into();
        let mut cut = Cut {
            tenant: checked(Key::new("benchmark"))?,
            domain: checked(Key::new(&population))?,
            tenant_pin: Sha256::digest(b"qualified-fixture").into(),
            pin: Pin::new(collection, archive, raw)?,
            revision,
            claims: BTreeMap::new(),
            proofs: Vec::new(),
        };
        let mut expected = BTreeSet::new();
        let mut citations = Vec::new();
        for (i, (name, key)) in NAMES.iter().zip(&keys).enumerate() {
            let value = fields.next().context("missing value")?;
            if revision == 1 {
                ensure!(digest(value));
                base.insert(*key, value.to_owned());
            }
            if present & (1 << i) != 0 {
                expected.extend(atoms(
                    &program,
                    name,
                    changed & (1 << i) == 0,
                )?);
            }
            if value != "-" {
                ensure!(digest(value));
                let same =
                    base.get(key).context("missing initial value")? == value;
                let [fact, consequence] = atoms(&program, name, same)?;
                checked(occurrence(&mut cut, key, value, fact))?;
                citations.push((
                    checked(Ref::new(
                        "benchmark",
                        "incrml",
                        Kind::Source,
                        key,
                        value,
                    ))?,
                    fact,
                    consequence,
                ));
            }
        }
        ensure!(fields.next().is_none());
        let next = if let Some(previous) = active.take() {
            let delta = checked(previous.advance(&program, cut.clone()))?;
            let old = previous.model().atoms();
            ensure!(delta.strategy == Strategy::Revise);
            ensure!(delta.removed.iter().eq(old.difference(&expected)));
            ensure!(delta.inserted.iter().eq(expected.difference(old)));
            transitions += usize::from(
                !delta.removed.is_empty() || !delta.inserted.is_empty(),
            );
            delta.next
        } else {
            checked(State::rebuild(&program, cut.clone()))?
        };
        cut.proofs.reverse();
        let cold = checked(State::rebuild(&program, cut.clone()))?;
        ensure!(
            next.model().atoms() == &expected &&
                next.model().supports() == cold.model().supports()
        );
        ensure!(
            next.manifest() == cold.manifest() &&
                next.certificate() == cold.certificate() &&
                next.output() == cold.output() &&
                next.postings() == cold.postings()
        );
        for (source, a, b) in citations {
            ensure!(
                checked(next.sourced(source.stable()))? ==
                    BTreeSet::from([a, b])
            );
            covered += 1;
        }
        chain.update(next.commitment());
        let recovered =
            checked(State::recover(&program, cut, next.certificate()))?;
        ensure!(
            recovered.output() == next.output() &&
                recovered.postings() == next.postings()
        );
        active = Some(next);
    }
    ensure!(lines.next().is_none());
    println!(
        "population={population} certified={count} revised={} logical_changes={transitions} checked_occurrences={covered} commitment_sha256={:x}",
        count - 1,
        chain.finalize()
    );
    Ok(())
}
