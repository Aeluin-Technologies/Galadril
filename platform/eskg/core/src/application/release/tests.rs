use std::cell::{Cell, RefCell};

use super::*;
use crate::{
    Cancellation, Dependency, DependencyRole, Edit, Entry, Error, Extent,
    Journal, Justification, Key, Kind, Provenance, Record, Ref, TimeFilter,
};

#[derive(Default)]
struct Host {
    denied: Option<(RightsAt, Ref)>,
    revoked: Cell<bool>,
    cancel: Cell<bool>,
    revoke_before_emit: bool,
    missing_retirement: bool,
    missing_external: bool,
    selections: RefCell<Vec<(RightsAt, Option<Ref>, bool)>>,
    delivered: RefCell<Vec<Option<Record>>>,
}

impl Cancellation for Host {
    fn cancelled(&self) -> bool {
        self.cancel.get()
    }
}

impl HistoryAuthority for Host {
    type Fence<'a> = &'a Self;

    fn admit(&self, context: HistoryContext<'_>) -> Result<(), Error> {
        if self.revoked.get() ||
            context.request.scope.as_str() != "read" ||
            context.request.manifest.key() != "manifest"
        {
            return Err(Error::Denied);
        }
        Ok(())
    }

    fn fence<'a>(
        &'a self,
        context: HistoryContext<'a>,
    ) -> Result<Self::Fence<'a>, Error> {
        self.admit(context)?;
        Ok(self)
    }
}

impl HistoryFence for &Host {
    fn check(
        &self,
        at: RightsAt,
        obligation: HistoryObligation<'_>,
    ) -> Result<(), Error> {
        match obligation {
            HistoryObligation::Pin(pin) => {
                if self
                    .denied
                    .as_ref()
                    .is_some_and(|(point, r)| *point == at && pin == r)
                {
                    return Err(Error::Denied);
                }
            },
            HistoryObligation::Selection { head, matched } => {
                let key = head.map(|row| row.edit().reference().clone());
                self.selections.borrow_mut().push((at, key, matched));
            },
            HistoryObligation::External { .. } => {
                if self.missing_external {
                    return Err(Error::Unavailable);
                }
            },
            HistoryObligation::Transition(head) => {
                if self.missing_retirement && head.edit().extent().is_none() {
                    return Err(Error::Unavailable);
                }
            },
        }
        Ok(())
    }

    fn emit(self, output: HistoryOutput<'_>) -> Result<(), Error> {
        if self.revoke_before_emit {
            self.revoked.set(true);
        }
        if self.revoked.get() {
            return Err(Error::Denied);
        }
        self.delivered.borrow_mut().push(output.record()?.cloned());
        Ok(())
    }
}

fn pin(tenant: &str, kind: Kind, key: &str, rev: &str) -> Result<Ref, Error> {
    Ref::new(tenant, "issuer", kind, key, rev)
}

fn proof(
    output: &Ref,
    roles: &[(DependencyRole, &Ref)],
) -> Result<Justification, Error> {
    let identity =
        |kind| pin(output.tenant(), kind, output.key(), output.revision());
    let inputs = roles
        .iter()
        .map(|(role, r)| Dependency::new(*role, (*r).clone()))
        .collect::<Result<Vec<_>, _>>()?;
    Justification::new(
        identity(Kind::Evidence)?,
        output.clone(),
        identity(Kind::Activity)?,
        inputs,
    )
}

struct World {
    journal: Journal,
    graph: Provenance,
    read: HistoryRead,
    initial: Ref,
    latest: Ref,
    rival: Ref,
    retired: Ref,
}

impl World {
    fn new(tenant: &str, private: &str) -> Result<Self, Error> {
        use DependencyRole as D;
        let local = |kind, key| pin(tenant, kind, key, "one");
        let initial = local(Kind::Assertion, "result")?;
        let latest = pin(tenant, Kind::Assertion, "result", "two")?;
        let retired = pin(tenant, Kind::Assertion, "result", "three")?;
        let source = local(Kind::Source, "publication")?;
        let reading = local(Kind::Observation, "reading")?;
        let rival = local(Kind::Hypothesis, private)?;
        let graph = Provenance::new(
            tenant,
            vec![
                proof(&initial, &[(D::Observation, &reading)])?,
                proof(&reading, &[(D::Source, &source)])?,
                proof(&rival, &[(D::Observation, &reading)])?,
                proof(
                    &latest,
                    &[(D::Observation, &reading), (D::Competitor, &rival)],
                )?,
            ],
            64,
        )?;
        let mut journal = Journal::new(tenant, "public")?;
        journal.record(
            1,
            vec![
                Entry::plain(Edit::write(
                    None,
                    initial.clone(),
                    Extent::From(0),
                ))?,
                Entry::plain(Edit::write(
                    None,
                    rival.clone(),
                    Extent::From(0),
                ))?,
                Entry::observed(
                    Edit::write(None, reading, Extent::From(0)),
                    0,
                )?,
            ],
        )?;
        journal.record(
            2,
            vec![Entry::plain(Edit::write(
                Some(initial.clone()),
                latest.clone(),
                Extent::From(2),
            ))?],
        )?;
        journal.record(
            3,
            vec![Entry::plain(Edit::retire(latest.clone(), retired.clone()))?],
        )?;
        journal.publish(1, 1)?;
        journal.publish(2, 2)?;
        journal.publish(3, 3)?;
        let read = HistoryRead {
            scope: Key::new("read")?,
            domain: Key::new("public")?,
            manifest: local(Kind::Evidence, "manifest")?,
            selector: local(Kind::Selector, "membership")?,
            line: initial.stable().clone(),
            filter: TimeFilter::At(3),
            cut: 2,
            budget: 512,
        };
        Ok(Self {
            journal,
            graph,
            read,
            initial,
            latest,
            rival,
            retired,
        })
    }

    fn release(&self, host: &Host) -> Result<(), Error> {
        release_history(&self.read, &self.journal, &self.graph, host, host)
    }
}

#[test]
fn paired_ten_tenants_do_not_release_private_competitors() -> Result<(), Error>
{
    for index in 0..10 {
        let tenant = format!("t{index}");
        let mut answers = Vec::new();
        for secret in ["left", "right"] {
            let mut world = World::new(&tenant, secret)?;
            let host = Host {
                denied: Some((RightsAt::Current, world.rival.clone())),
                ..Host::default()
            };
            assert_eq!(world.release(&host), Err(Error::Denied));
            assert!(host.delivered.borrow().is_empty());
            world.read.cut = 1;
            world.release(&host)?;
            answers.push(host.delivered.into_inner());
            world.read.line = pin(
                &format!("t{}", (index + 1) % 10),
                Kind::Assertion,
                "result",
                "one",
            )?
            .stable()
            .clone();
            assert_eq!(world.release(&Host::default()), Err(Error::Denied));
        }
        assert!(
            matches!(answers.as_slice(), [left, right] if left == right && left.len() == 1)
        );
    }
    Ok(())
}

#[test]
fn past_and_current_denials_never_resurrect_a_predecessor() -> Result<(), Error>
{
    let mut world = World::new("t", "hidden")?;
    for at in [RightsAt::Historical, RightsAt::Current] {
        for pin in [
            &world.initial,
            &world.latest,
            &world.rival,
            &world.read.selector,
            &world.read.manifest,
        ] {
            let host = Host {
                denied: Some((at, pin.clone())),
                ..Host::default()
            };
            for instant in [1, 3] {
                world.read.filter = TimeFilter::At(instant);
                assert_eq!(world.release(&host), Err(Error::Denied));
            }
            assert!(host.delivered.borrow().is_empty());
        }
    }
    Ok(())
}

#[test]
fn absence_retirement_and_filtering_require_explicit_selection()
-> Result<(), Error> {
    let mut world = World::new("t", "hidden")?;
    world.read.filter = TimeFilter::At(1);
    for (cut, key) in [
        (0, None),
        (2, Some(world.latest.clone())),
        (3, Some(world.retired.clone())),
    ] {
        world.read.cut = cut;
        let host = Host::default();
        world.release(&host)?;
        assert_eq!(host.delivered.into_inner(), vec![None]);
        let selections = host.selections.into_inner();
        for at in [RightsAt::Historical, RightsAt::Current] {
            assert!(selections.contains(&(at, key.clone(), false)));
        }
    }
    let missing = Host {
        missing_retirement: true,
        ..Host::default()
    };
    assert_eq!(world.release(&missing), Err(Error::Denied));
    assert!(missing.delivered.into_inner().is_empty());
    Ok(())
}

#[test]
fn in_flight_revoke_cancellation_and_missing_lineage_fail_closed()
-> Result<(), Error> {
    let mut world = World::new("t", "hidden")?;
    let host = Host {
        revoke_before_emit: true,
        ..Host::default()
    };
    assert_eq!(world.release(&host), Err(Error::Denied));
    assert!(host.revoked.get());
    assert!(host.delivered.borrow().is_empty());
    let cancelled = Host::default();
    cancelled.cancel.set(true);
    assert_eq!(world.release(&cancelled), Err(Error::Denied));
    assert!(cancelled.delivered.borrow().is_empty());
    let hidden = Host {
        missing_external: true,
        ..Host::default()
    };
    assert_eq!(world.release(&hidden), Err(Error::Denied));
    assert!(hidden.delivered.into_inner().is_empty());
    world.graph = Provenance::new("t", vec![], 1)?;
    for cut in [1, 2, 3] {
        world.read.cut = cut;
        let missing = Host::default();
        assert_eq!(world.release(&missing), Err(Error::Denied));
        assert!(missing.delivered.borrow().is_empty());
    }
    Ok(())
}

#[test]
fn transitive_control_must_exist_when_its_own_consumer_was_issued()
-> Result<(), Error> {
    use DependencyRole as D;
    let mut world = World::new("t", "hidden")?;
    let reading = pin("t", Kind::Observation, "reading", "one")?;
    let source = pin("t", Kind::Source, "publication", "one")?;
    world.graph = Provenance::new(
        "t",
        vec![
            proof(&world.initial, &[(D::Observation, &reading)])?,
            proof(&reading, &[(D::Source, &source)])?,
            proof(
                &world.rival,
                &[(D::Observation, &reading), (D::Control, &world.latest)],
            )?,
            proof(
                &world.latest,
                &[(D::Observation, &reading), (D::Competitor, &world.rival)],
            )?,
        ],
        64,
    )?;
    let host = Host::default();
    assert_eq!(world.release(&host), Err(Error::Denied));
    assert!(host.delivered.into_inner().is_empty());
    Ok(())
}

#[test]
fn split_child_inherits_parent_and_retirement_obligations() -> Result<(), Error>
{
    let mut world = World::new("t", "hidden")?;
    let observation = |key| pin("t", Kind::Observation, key, "one");
    let parent = observation("parent")?;
    let retired = pin("t", Kind::Observation, "parent", "two")?;
    let first = observation("first")?;
    let second = observation("second")?;
    let source = pin("t", Kind::Source, "capture", "one")?;
    world.journal = Journal::new("t", "public")?;
    world.journal.record(
        1,
        vec![Entry::observed(
            Edit::write(None, parent.clone(), Extent::period(0, 10)?),
            0,
        )?],
    )?;
    world.journal.record(
        2,
        vec![
            Entry::plain(Edit::retire(parent.clone(), retired.clone()))?,
            Entry::observed(
                Edit::derive(
                    first.clone(),
                    Extent::period(0, 5)?,
                    vec![parent.clone()],
                )?,
                0,
            )?,
            Entry::observed(
                Edit::derive(
                    second,
                    Extent::period(5, 10)?,
                    vec![parent.clone()],
                )?,
                0,
            )?,
        ],
    )?;
    world.journal.publish(1, 1)?;
    world.journal.publish(2, 2)?;
    world.read.line = first.stable().clone();
    world.graph = Provenance::new(
        "t",
        vec![
            proof(&parent, &[(DependencyRole::Source, &source)])?,
            proof(&first, &[(DependencyRole::Source, &source)])?,
        ],
        64,
    )?;
    let accepted = Host::default();
    world.release(&accepted)?;
    assert_eq!(
        accepted.delivered.into_inner(),
        vec![Some(Record {
            reference: first,
            extent: Extent::period(0, 5)?
        })]
    );
    for obligation in [parent, retired, source] {
        let host = Host {
            denied: Some((RightsAt::Historical, obligation)),
            ..Host::default()
        };
        assert_eq!(world.release(&host), Err(Error::Denied));
        assert!(host.delivered.into_inner().is_empty());
    }
    Ok(())
}

#[test]
fn malformed_scope_manifest_or_cut_fail_without_any_delivery()
-> Result<(), Error> {
    let mut world = World::new("t", "hidden")?;
    let host = Host::default();
    world.read.cut = 4;
    assert_eq!(world.release(&host), Err(Error::Denied));
    world.read.cut = 0;
    world.read.domain = Key::new("other")?;
    assert_eq!(world.release(&host), Err(Error::Denied));
    world.read.domain = Key::new("public")?;
    world.read.budget = 1;
    assert_eq!(world.release(&host), Err(Error::Denied));
    world.read.budget = 512;
    world.read.manifest = pin("t", Kind::Evidence, "forged", "one")?;
    assert_eq!(world.release(&host), Err(Error::Denied));
    world.read.manifest = pin("t", Kind::Evidence, "manifest", "one")?;
    world.graph = Provenance::new("other", vec![], 1)?;
    assert_eq!(world.release(&host), Err(Error::Denied));
    assert!(host.delivered.into_inner().is_empty());
    Ok(())
}
