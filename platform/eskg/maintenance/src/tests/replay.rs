use super::*;

fn state(frontier: u64, code: u16) -> Result<Cut, Error> {
    let mut rows = Vec::new();
    for (line, digit) in [("alpha", code % 4), ("beta", code / 4 % 4)] {
        if digit != 0 {
            let time = match digit {
                1 => Extent::Point(1),
                2 => Extent::Point(5),
                _ => Extent::Unknown,
            };
            rows.push(Record {
                reference: Ref::new(
                    "tenant",
                    "installation",
                    Kind::Observation,
                    line,
                    &digit.to_string(),
                )?,
                extent: time,
            });
        }
    }
    let mut reads = vec![Subscription::partition(
        reference(Kind::Selector, "everything")?,
        "installation",
        Kind::Observation,
    )?];
    if code & 16 != 0 {
        reads.push(window("early", 1, 5)?);
    }
    if code & 32 != 0 {
        reads.push(window("late", 5, 7)?);
    }
    if frontier.is_multiple_of(2) {
        rows.reverse();
        reads.reverse();
    }
    admitted(frontier, rows, vec![], reads)
}

fn expected(code: u16) -> Result<BTreeMap<Ref, u64>, Error> {
    let a = code % 4;
    let b = code / 4 % 4;
    let mut answer = BTreeMap::new();
    answer.insert(
        reference(Kind::Selector, "everything")?,
        u64::from(a != 0) + u64::from(b != 0),
    );
    if code & 16 != 0 {
        answer.insert(
            reference(Kind::Selector, "early")?,
            u64::from(a == 1) + u64::from(b == 1),
        );
    }
    if code & 32 != 0 {
        answer.insert(
            reference(Kind::Selector, "late")?,
            u64::from(a == 2) + u64::from(b == 2),
        );
    }
    Ok(answer)
}

#[test]
fn every_pair_of_two_line_and_two_window_states_agrees_with_cold_and_direct_counts()
-> Result<(), Error> {
    for before in 0..64 {
        for after in 0..64 {
            let mut view = Projection::build(state(1, before)?, &Never)?;
            view.apply(Key::new("change")?, state(2, after)?, &Never)?;
            let cold = Projection::build(state(2, after)?, &Never)?;
            assert_eq!(view.output(&Never)?, cold.output(&Never)?);
            assert_eq!(view.output(&Never)?, &expected(after)?);
        }
    }
    Ok(())
}

#[test]
fn every_pair_of_three_vertex_simple_digraphs_matches_path_enumeration()
-> Result<(), Error> {
    let a = reference(Kind::Assertion, "a")?;
    let b = reference(Kind::Assertion, "b")?;
    let c = reference(Kind::Assertion, "c")?;
    let graph = |mask: u8| {
        Dependencies::new(
            [(&a, &b), (&b, &a), (&a, &c), (&c, &a), (&b, &c), (&c, &b)]
                .into_iter()
                .enumerate()
                .filter(|(i, _)| mask & (1 << i) != 0)
                .map(|(_, (from, to))| premise(from, to)),
            [],
        )
    };
    for left in 0..64 {
        for right in 0..64 {
            let reach = graph(left)?.closure(
                &graph(right)?,
                BTreeSet::from([a.clone()]),
                &Never,
            )?;
            let union = left | right;
            let mut oracle = BTreeSet::from([a.clone()]);
            if union & 1 != 0 || union & 36 == 36 {
                oracle.insert(b.clone());
            }
            if union & 4 != 0 || union & 17 == 17 {
                oracle.insert(c.clone());
            }
            assert_eq!(reach, oracle);
        }
    }
    Ok(())
}

#[test]
fn subscriber_change_reads_unchanged_heads_and_rejects_rebinding()
-> Result<(), Error> {
    let row = at(&reference(Kind::Observation, "row")?);
    let mut view = Projection::build(
        admitted(1, vec![row.clone()], vec![], vec![])?,
        &Never,
    )?;
    view.apply(
        Key::new("subscribe")?,
        admitted(2, vec![row.clone()], vec![], vec![window("active", 1, 5)?])?,
        &Never,
    )?;
    let bad = admitted(3, vec![row], vec![], vec![window("active", 5, 9)?])?;
    assert_eq!(
        view.apply(Key::new("rebind")?, bad, &Never),
        Err(Error::Conflict)
    );
    assert_eq!(
        view.output(&Never)?
            .get(&reference(Kind::Selector, "active")?),
        Some(&1)
    );
    Ok(())
}

#[test]
fn bridge_to_a_coupled_model_forces_a_complete_solver_run() -> Result<(), Error>
{
    let a = reference(Kind::Observation, "a")?;
    let b = reference(Kind::Hypothesis, "b")?;
    let c = reference(Kind::Hypothesis, "c")?;
    for kind in [InfluenceKind::Probabilistic, InfluenceKind::Causal] {
        let rows = vec![at(&a), at(&b), at(&c)];
        let mut view = Projection::build(
            admitted(1, rows.clone(), vec![], vec![])?,
            &Never,
        )?;
        let mut bridge = premise(&a, &b);
        bridge.kind = kind;
        let next = admitted(2, rows.clone(), vec![bridge], vec![])?;
        let plan = view.apply(Key::new("join")?, next, &Never)?;
        assert!(plan.rebuild_required());
        assert!(plan.dirty().contains(&c));
        assert_eq!(plan.operations(), &BTreeSet::from([kind]));
        let plan = view.apply(
            Key::new("split")?,
            admitted(3, rows, vec![], vec![])?,
            &Never,
        )?;
        assert!(plan.rebuild_required());
        assert_eq!(plan.operations(), &BTreeSet::from([kind]));
    }
    Ok(())
}

fn recall_cut(frontier: u64, run: &Ref) -> Result<Cut, Error> {
    let passage = reference(Kind::Passage, "passage")?;
    let pin = reference(Kind::Selector, "read")?;
    let read =
        Subscription::partition(pin.clone(), "installation", Kind::Passage)?;
    let edges = [&passage, &pin]
        .into_iter()
        .zip(0_u32..)
        .map(|(input, occurrence)| Influence {
            kind: InfluenceKind::Associative,
            occurrence,
            ..premise(input, run)
        })
        .collect();
    let input = admitted(frontier, vec![at(&passage)], edges, vec![read])?;
    Cut::with_runs(input.snapshot, input.index, [run.clone()])
}

#[test]
fn recall_runs_are_admitted_separately_and_never_appear_as_recall_inputs()
-> Result<(), Error> {
    let a = reference(Kind::Run, "old")?;
    let b = reference(Kind::Run, "new")?;
    let old = recall_cut(1, &a)?;
    assert_eq!(old.runs(), &BTreeSet::from([a.clone()]));
    assert_eq!(old.snapshot().records().len(), 1);
    assert!(
        old.snapshot()
            .records()
            .iter()
            .all(|r| r.reference.kind() != Kind::Run)
    );
    let mut view = Projection::build(old, &Never)?;
    let plan = view.apply(Key::new("rerank")?, recall_cut(2, &b)?, &Never)?;
    assert_eq!(plan.dirty(), &BTreeSet::from([a, b]));
    assert_eq!(
        plan.operations(),
        &BTreeSet::from([InfluenceKind::Associative])
    );
    Ok(())
}

#[test]
fn absent_colliding_or_foreign_output_rosters_fail_closed() -> Result<(), Error>
{
    let a = reference(Kind::Run, "run")?;
    let rogue = Ref::new("other", "installation", Kind::Run, "run", "v1")?;
    let old = recall_cut(1, &a)?;
    assert!(matches!(
        Projection::build(Cut::new(old.snapshot, old.index), &Never),
        Err(Error::Scope)
    ));
    for (run, error) in [
        (rogue, Error::Scope),
        (reference(Kind::Passage, "other")?, Error::Scope),
        (a.clone(), Error::Conflict),
    ] {
        let cut = admitted(1, vec![at(&a)], vec![], vec![])?;
        assert_eq!(Cut::with_runs(cut.snapshot, cut.index, [run]), Err(error));
    }
    let b = reference(Kind::Run, "b")?;
    let cut = admitted(
        1,
        vec![at(&b)],
        vec![premise(&a, &b), premise(&b, &a)],
        vec![],
    )?;
    let proposed = Cut::with_runs(cut.snapshot, cut.index, [a])?;
    assert!(matches!(
        Projection::build(proposed, &Never),
        Err(Error::Scope)
    ));
    Ok(())
}

struct ManifestOwner;
impl eskg_core::Cancellation for ManifestOwner {
    fn cancelled(&self) -> bool {
        false
    }
}
impl Owner for ManifestOwner {
    type Output = BTreeMap<Ref, BTreeSet<Influence>>;

    fn readmit(&self, _old: Option<&Cut>, next: &Cut) -> Result<(), Error> {
        for read in next.dependencies().subscriptions() {
            if read.issuer() != "installation" ||
                read.kind() != Kind::Observation ||
                read.window() != Some(Extent::period(1, 5)?) ||
                read.selector() != &reference(Kind::Selector, "read")?
            {
                return Err(Error::Denied);
            }
        }
        Ok(())
    }

    fn evaluate(
        &self,
        work: Work<'_, Self::Output>,
    ) -> Result<Self::Output, Error> {
        let mut result = work.previous.cloned().unwrap_or_default();
        for consumer in work.dirty {
            let inputs: BTreeSet<_> =
                work.next.dependencies().inputs(consumer).cloned().collect();
            if inputs.is_empty() {
                result.remove(consumer);
            } else {
                result.insert(consumer.clone(), inputs);
            }
        }
        Ok(result)
    }

    fn verify(&self, next: &Cut, value: &Self::Output) -> Result<(), Error> {
        if value != &next.index.incoming {
            return Err(Error::Unavailable);
        }
        Ok(())
    }
}

fn diamond(frontier: u64, arms: u8) -> Result<Cut, Error> {
    let root = reference(Kind::Observation, "root")?;
    let sink = reference(Kind::Projection, "result")?;
    let mut rows = vec![at(&root), at(&sink)];
    let mut edges = Vec::new();
    for (flag, key) in [(1, "left"), (2, "right")] {
        if arms & flag != 0 {
            let arm = reference(Kind::Assertion, key)?;
            rows.push(at(&arm));
            edges.push(premise(&root, &arm));
            edges.push(Influence {
                group: u32::from(flag),
                ..premise(&arm, &sink)
            });
        }
    }
    admitted(frontier, rows, edges, vec![window("read", 1, 5)?])
}

#[test]
fn withdrawal_preserves_only_the_remaining_alternative_after_restart()
-> Result<(), Error> {
    let mut maintained = Projection::build(diamond(1, 3)?, &ManifestOwner)?;
    let sink = reference(Kind::Projection, "result")?;
    assert_eq!(
        maintained
            .output(&ManifestOwner)?
            .get(&sink)
            .map(BTreeSet::len),
        Some(2)
    );
    maintained.apply(
        Key::new("remove-left")?,
        diamond(2, 2)?,
        &ManifestOwner,
    )?;
    let mut restored = Projection::build(diamond(2, 2)?, &ManifestOwner)?;
    assert_eq!(
        maintained.output(&ManifestOwner)?,
        restored.output(&ManifestOwner)?
    );
    let surviving = Influence {
        group: 2,
        ..premise(&reference(Kind::Assertion, "right")?, &sink)
    };
    assert_eq!(
        maintained.output(&ManifestOwner)?.get(&sink),
        Some(&BTreeSet::from([surviving]))
    );
    for view in [&mut maintained, &mut restored] {
        view.apply(Key::new("remove-right")?, diamond(3, 0)?, &ManifestOwner)?;
        assert!(view.output(&ManifestOwner)?.is_empty());
    }
    Ok(())
}

#[test]
fn admission_can_reject_a_substituted_predicate_before_work()
-> Result<(), Error> {
    let cut = admitted(1, vec![], vec![], vec![window("read", 1, 6)?])?;
    assert!(matches!(
        Projection::build(cut, &ManifestOwner),
        Err(Error::Denied)
    ));
    Ok(())
}

mod support;
