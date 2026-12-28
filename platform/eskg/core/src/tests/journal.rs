use super::*;

#[test]
fn structural_kinds_never_alias_one_another() -> Result<(), Error> {
    let kinds = [
        Kind::Entity,
        Kind::Observation,
        Kind::Assertion,
        Kind::Event,
        Kind::Relation,
        Kind::Source,
        Kind::Activity,
        Kind::Agent,
        Kind::Evidence,
        Kind::Hypothesis,
        Kind::DerivedKnowledge,
        Kind::Revision,
    ];
    let refs = kinds
        .into_iter()
        .map(|kind| reference(kind, "same", "one"))
        .collect::<Result<std::collections::BTreeSet<_>, _>>()?;
    assert_eq!(refs.len(), kinds.len());
    Ok(())
}

#[test]
fn pending_correction_has_no_retroactive_operational_effect()
-> Result<(), Error> {
    let first = reference(Kind::Observation, "example", "one")?;
    let correction = reference(Kind::Observation, "example", "two")?;
    let mut journal = Journal::new("tenant", "domain")?;
    let original = Edit::write(None, first.clone(), Extent::From(0));
    let one = journal.record(5, vec![Entry::observed(original, -8)?])?;
    assert_eq!(journal.known_by(6), 0);
    journal.publish(one, 7)?;
    let revised =
        Edit::write(Some(first.clone()), correction.clone(), Extent::From(2));
    let two = journal.record(8, vec![Entry::observed(revised, 4)?])?;
    assert_eq!(journal.issuance(&first)?, one);
    assert_eq!(journal.issuance(&correction)?, two);
    assert_eq!(
        journal.issuance(&reference(Kind::Observation, "example", "three")?),
        Err(Error::Unavailable)
    );
    assert_eq!(journal.recorded_by(8), two);
    assert_eq!(journal.known_by(8), one);
    journal.publish(two, 10)?;
    let previously = journal
        .select(first.stable(), journal.known_by(9), TimeFilter::At(1))?
        .ok_or(Error::Unavailable)?;
    assert_eq!(previously.head().edit().reference(), &first);
    assert_eq!(previously.recorded_at(), 5);
    assert_eq!(previously.observed_at(), ObservationTime::At(-8));
    assert_eq!(previously.known_at(), 7);
    assert!(!previously.forecast_eligible(6));
    assert!(previously.forecast_eligible(7));
    assert!(
        journal
            .select(first.stable(), two, TimeFilter::At(1))?
            .is_none()
    );
    let latest = journal
        .select(first.stable(), two, TimeFilter::At(2))?
        .ok_or(Error::Unavailable)?;
    assert_eq!(latest.head().edit().reference(), &correction);
    assert!(!latest.forecast_eligible(9));
    assert!(latest.forecast_eligible(10));
    Ok(())
}

#[test]
fn no_gaps_preassigned_availability_or_unpublished_reads() -> Result<(), Error>
{
    let line = reference(Kind::Source, "station", "first")?;
    let correction = reference(Kind::Source, "station", "second")?;
    let proposal = Edit::write(None, line.clone(), Extent::Point(i64::MAX));
    let mut journal = Journal::new("tenant", "domain")?;
    assert_eq!(
        journal
            .record(5, vec![Entry::plain(proposal.clone().available_at(5))?]),
        Err(Error::InvalidTime)
    );
    let first = journal.record(5, vec![Entry::plain(proposal)?])?;
    let retirement = Edit::retire(line.clone(), correction);
    assert_eq!(
        journal.record(4, vec![Entry::plain(retirement.clone())?]),
        Err(Error::InvalidTime)
    );
    let second = journal.record(5, vec![Entry::plain(retirement)?])?;
    assert_eq!(journal.recorded_by(5), second);
    assert!(matches!(
        journal.select(line.stable(), first, TimeFilter::At(i64::MAX)),
        Err(Error::Unavailable)
    ));
    assert_eq!(journal.publish(second, 5), Err(Error::Conflict));
    assert_eq!(journal.publish(first, 4), Err(Error::InvalidTime));
    journal.publish(first, 8)?;
    journal.publish(first, 8)?;
    assert_eq!(journal.publish(first, 9), Err(Error::Conflict));
    assert_eq!(journal.publish(second, 7), Err(Error::InvalidTime));
    assert_eq!(journal.known_by(8), first);
    journal.publish(second, 8)?;
    assert_eq!(journal.known_by(8), second);
    assert!(
        journal
            .select(line.stable(), first, TimeFilter::At(i64::MAX))?
            .is_some()
    );
    assert!(
        journal
            .select(line.stable(), second, TimeFilter::At(i64::MAX))?
            .is_none()
    );
    assert_eq!(
        journal
            .audit(line.stable(), second)?
            .ok_or(Error::Unavailable)?
            .head()
            .edit()
            .extent(),
        None
    );
    Ok(())
}

#[test]
fn partial_history_is_never_an_authorization_or_a_recording_permit()
-> Result<(), Error> {
    let line = reference(Kind::Observation, "station", "first")?;
    let other =
        Ref::new("other", "installation", Kind::Observation, "station", "v2")?;
    let fact = Edit::write(None, line.clone(), Extent::Unknown);
    assert!(matches!(
        Entry::plain(fact.clone()),
        Err(Error::InvalidTime)
    ));
    let entry = Entry::undated(fact, "unclocked")?;
    let mut journal = Journal::new("tenant", "domain")?;
    let foreign =
        Entry::observed(Edit::write(None, other, Extent::From(1)), 4)?;
    assert_eq!(
        journal.record(5, vec![entry.clone(), foreign]),
        Err(Error::Scope)
    );
    assert_eq!(journal.recorded_by(i64::MAX), 0);
    let cut = journal.record(5, vec![entry])?;
    let row = journal
        .audit(line.stable(), cut)?
        .ok_or(Error::Unavailable)?;
    assert_eq!(row.known_at(), None);
    assert_eq!(
        row.observed_at(),
        ObservationTime::Unavailable(Key::new("unclocked")?)
    );
    journal.publish(cut, 5)?;
    assert!(
        journal
            .select(line.stable(), cut, TimeFilter::Undated)?
            .is_some()
    );
    Ok(())
}
