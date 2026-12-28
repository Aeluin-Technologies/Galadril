//! Replay the frozen mixed corpus through checked ESKG components.
//! Every seed starts a fresh, independent installation.
use std::collections::BTreeSet;

use eskg_core::{
    Dependency, DependencyRole as Role, Edit, Entry, Error, Extent, Journal,
    Justification, Key, Kind, Ref, Stable, TimeFilter,
};
use eskg_gol::maintenance::{Cut, State, Strategy};

use super::*;

fn issued(kind: Kind, key: &str) -> Result<Ref, Error> {
    Ref::new("tenant", "vision", kind, key, "version")
}

fn cut(revision: u64, facts: &[Atom], public: &[Atom]) -> Result<Cut, Error> {
    let mut claims = BTreeMap::new();
    let mut proofs = Vec::new();
    for &fact in facts {
        let (key, version) = match public {
            [_, bd] if fact == *bd => ("primary".to_owned(), "2"),
            [ab, _] if fact == *ab && revision == 3 => {
                ("primary".to_owned(), "1")
            },
            [ab, _] if fact == *ab => ("secondary".to_owned(), "1"),
            _ => (fact.0.to_string(), "1"),
        };
        let pin =
            |kind, key: &str| Ref::new("tenant", "vision", kind, key, version);
        let source = if public.contains(&fact) {
            "retained"
        } else {
            "withdrawn"
        };
        let reading = pin(Kind::Observation, &key)?;
        let claim = pin(Kind::Assertion, &key)?;
        let capture = pin(Kind::Activity, &key)?;
        proofs.push(Justification::new(
            pin(Kind::Evidence, &format!("o{key}"))?,
            reading.clone(),
            capture.clone(),
            vec![Dependency::new(
                Role::Source,
                issued(Kind::Source, source)?,
            )?],
        )?);
        proofs.push(Justification::new(
            pin(Kind::Evidence, &format!("a{key}"))?,
            claim.clone(),
            capture,
            vec![Dependency::new(Role::Observation, reading)?],
        )?);
        assert!(claims.insert(claim, fact).is_none());
    }
    Ok(Cut {
        tenant: Key::new("tenant")?,
        domain: Key::new("admitted")?,
        tenant_pin: TENANT,
        pin: Pin::new([2; 32], [3; 32], [4; 32]).map_err(|_| Error::Scope)?,
        revision,
        claims,
        proofs,
    })
}

fn checked<T>(result: Result<T, Error>) -> Result<T> {
    result.map_err(|error| anyhow::anyhow!("component refused {error:?}"))
}

fn exercise(program: &Program, seed: u32) -> Result<()> {
    let ab = edge(program, "A", "B")?;
    let bd = edge(program, "B", "D")?;
    let opposing = program.atom("Edge", &["A", "D"], Polarity::Refute)?;
    let retained = [ab, bd];
    let background = population(program, seed)?;
    let mut revision = 1;
    let genesis = checked(cut(revision, &[], &retained))?;
    let mut history = checked(Timeline::start())?;
    checked(history.append(&genesis))?;
    let mut active = checked(State::rebuild(program, genesis))?;
    let withdrawn = checked(issued(Kind::Source, "withdrawn"))?;
    let mut impact = BTreeSet::new();
    for (include, edits) in [
        (true, &[][..]),
        (true, &[ab]),
        (true, &[bd]),
        (true, &[ab, bd, opposing]),
        (true, &[ab, bd, opposing]),
        (false, &[ab, bd]),
        (false, &[bd]),
        (false, &[]),
    ] {
        let mut facts = if include {
            background.clone()
        } else {
            Vec::new()
        };
        facts.extend_from_slice(edits);
        revision += 1;
        let input = checked(cut(revision, &facts, &retained))?;
        checked(history.append(&input))?;
        let update = checked(active.advance(program, input))?;
        ensure!(update.strategy == Strategy::Revise, "unexpected fallback");
        let old = active.model().atoms();
        let expected = cold(&snapshot(program, revision, &facts)?)?;
        let new = expected.atoms();
        ensure!(
            update.removed.iter().eq(old.difference(new)),
            "retirement mismatch"
        );
        ensure!(
            update.inserted.iter().eq(new.difference(old)),
            "insert mismatch"
        );
        ensure!(
            update.removed.is_subset(&update.invalidated) &&
                update.inserted.is_subset(&update.refreshed),
            "delta coverage"
        );
        if revision == 6 {
            impact = checked(active.sourced(withdrawn.stable()))?;
        }
        if revision == 7 {
            ensure!(
                impact.contains(&opposing) &&
                    impact.is_subset(&update.invalidated),
                "incomplete source invalidation"
            );
            ensure!(
                checked(update.next.sourced(withdrawn.stable()))?.is_empty(),
                "lingering source"
            );
        }
        active = update.next;

        facts.reverse();
        let mut external = checked(cut(revision, &facts, &retained))?;
        external.proofs.reverse();
        let reference = checked(State::rebuild(program, external.clone()))?;
        ensure!(
            active.model().atoms() == new &&
                active.model().supports() == expected.supports(),
            "verified closure mismatch"
        );
        ensure!(
            active.certificate() == reference.certificate() &&
                active.manifest() == reference.manifest() &&
                active.output() == reference.output() &&
                active.postings() == reference.postings(),
            "noncanonical component"
        );
        if revision == 5 {
            let bytes = active.certificate().to_vec();
            drop(active);
            history = checked(history.restart())?;
            checked(external.check_history(&history.journal, 7))?;
            active = checked(State::recover(program, external, &bytes))?;
            ensure!(
                active.output() == reference.output() &&
                    active.postings() == reference.postings(),
                "recovery mismatch"
            );
        }
    }
    ensure!(
        revision == 9 && active.model().atoms().is_empty(),
        "incomplete replay"
    );
    checked(history.verify())?;
    Ok(())
}

#[test]
fn paired_dispatch_is_checked_against_fresh_materialization() -> Result<()> {
    use eskg_gol::maintenance::{Calibration, Order};

    let program = Program::compile(PATHS)?;
    let ab = edge(&program, "A", "B")?;
    let bd = edge(&program, "B", "D")?;
    let retained = [ab, bd];
    let mut rebuilt = 0;
    for seed in 0..64 {
        let mut facts = population(&program, seed)?;
        facts.push(ab);
        let initial = checked(cut(3, &facts, &retained))?;
        let state = checked(State::rebuild(&program, initial))?;
        ensure!(facts.pop() == Some(ab));
        facts.push(bd);
        let next = checked(cut(4, &facts, &retained))?;
        let environment = checked(Key::new("fixture"))?;
        let mut profile =
            checked(Calibration::new(&state, &next, &environment))?;
        let mut unanimous = true;
        for pair in 0..6 {
            let order = if (pair + seed).is_multiple_of(2) {
                Order::ReviseFirst
            } else {
                Order::RebuildFirst
            };
            let sample = checked(profile.measure(
                &state,
                &program,
                &next,
                order,
                &environment,
            ))?;
            unanimous &= sample.rebuild < sample.revision;
        }
        let selected = checked(state.adapt(
            &program,
            next.clone(),
            &profile,
            &environment,
        ))?;
        let cold = checked(State::rebuild(&program, next))?;
        ensure!((selected.strategy == Strategy::MeasuredRebuild) == unanimous);
        ensure!(cold.output() == selected.next.output());
        ensure!(cold.certificate() == selected.next.certificate());
        ensure!(cold.postings() == selected.next.postings());
        rebuilt += usize::from(unanimous);
    }
    eprintln!("correction calibration: {rebuilt}/64 unanimous cold choices");
    Ok(())
}

#[test]
fn ten_thousand_component_replays() -> Result<()> {
    let program = Program::compile(PATHS)?;
    for seed in 0..HISTORIES {
        exercise(&program, seed).with_context(|| format!("history {seed}"))?;
    }
    Ok(())
}

#[derive(Default)]
struct Prefix {
    entries: Vec<Entry>,
    current: BTreeMap<Stable, Ref>,
}

struct Timeline {
    journal: Journal,
    history: Vec<Prefix>,
}

impl Timeline {
    fn start() -> Result<Self, Error> {
        Ok(Self {
            journal: Journal::new("tenant", "admitted")?,
            history: Vec::new(),
        })
    }

    fn append(&mut self, cut: &Cut) -> Result<(), Error> {
        let mut batch = Prefix::default();
        for proof in &cut.proofs {
            let pins = [proof.id(), proof.output(), proof.activity()]
                .into_iter()
                .chain(proof.inputs().iter().map(Dependency::reference));
            for pin in pins {
                let stored =
                    batch.current.insert(pin.stable().clone(), pin.clone());
                assert!(stored.is_none_or(|old| &old == pin));
            }
        }
        let empty = BTreeMap::new();
        let before = self.history.last().map_or(&empty, |p| &p.current);
        for (line, pin) in &batch.current {
            let prior = before.get(line);
            if prior == Some(pin) {
                continue;
            }
            let edit = Edit::write(
                prior.cloned(),
                pin.clone(),
                Extent::period(0, 10)?,
            );
            batch.entries.push(if pin.kind() == Kind::Observation {
                Entry::observed(edit, 2)?
            } else {
                Entry::plain(edit)?
            });
        }
        for (line, prior) in before {
            if !batch.current.contains_key(line) {
                let tombstone = Ref::new(
                    line.tenant(),
                    line.issuer(),
                    line.kind(),
                    line.key(),
                    "retired",
                )?;
                batch.entries.push(Entry::plain(Edit::retire(
                    prior.clone(),
                    tombstone,
                ))?);
            }
        }
        let marker = issued(Kind::Revision, &cut.revision.to_string())?;
        batch.entries.push(Entry::plain(Edit::write(
            None,
            marker,
            Extent::Point(7),
        ))?);
        self.install(batch)?;
        cut.check_history(&self.journal, 7)
    }

    fn install(&mut self, batch: Prefix) -> Result<(), Error> {
        let index =
            i64::try_from(self.history.len()).map_err(|_| Error::Budget)?;
        let at = 10 + 2 * index;
        let position = self.journal.record(at, batch.entries.clone())?;
        assert_eq!(self.journal.known_by(at) + 1, position);
        self.journal.publish(position, at + 1)?;
        assert_eq!(self.journal.known_by(at + 1), position);
        self.history.push(batch);
        Ok(())
    }

    fn restart(self) -> Result<Self, Error> {
        let Self { journal, history } = self;
        drop(journal);
        let mut restored = Self::start()?;
        for batch in history {
            restored.install(batch)?;
        }
        Ok(restored)
    }

    fn verify(&self) -> Result<(), Error> {
        let lines = self
            .history
            .iter()
            .flat_map(|p| p.current.keys())
            .collect::<BTreeSet<_>>();
        for (idx, prefix) in self.history.iter().enumerate() {
            let pos = u64::try_from(idx).map_err(|_| Error::Budget)? + 1;
            for &line in &lines {
                let actual =
                    self.journal.select(line, pos, TimeFilter::At(7))?;
                assert_eq!(
                    actual.map(|r| r.head().edit().reference()),
                    prefix.current.get(line)
                );
                assert!(
                    self.journal
                        .select(line, pos, TimeFilter::At(10))?
                        .is_none()
                );
            }
        }
        Ok(())
    }
}
