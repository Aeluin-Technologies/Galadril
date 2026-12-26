use super::*;

fn state(index: u64) -> Result<Ref, Error> {
    reference(Kind::State, "state", &index.to_string())
}

#[test]
fn interleaved_replay_is_bounded_and_never_extends_custody()
-> Result<(), Error> {
    let mut history = History::new("tenant")?;
    let mut prior = None;
    let mut oracle = Vec::new();
    for index in 1..=62 {
        let head = state(index)?;
        history.apply(vec![Edit::write(
            None,
            reference(Kind::Event, &index.to_string(), "1")?,
            Extent::Unknown,
        )])?;
        let cut = history.apply(vec![Edit::write(
            prior,
            head.clone(),
            Extent::Point(1),
        )])?;
        oracle.push(head.clone());
        let custody = history.bounded_prefix(&head);
        if index <= 16 {
            assert_eq!(custody?.len(), oracle.len());
        } else {
            assert_eq!(custody, Err(Error::Budget));
        }
        if matches!(index, 17 | 32 | 47 | 62) {
            assert_eq!(history.replay(&head, cut), Err(Error::Budget));
            let previous = state(index - 1)?;
            assert!(history.checkpoint(&head, cut - 1).is_err());
            assert_eq!(history.replay(&head, cut), Err(Error::Budget));
            history.checkpoint(&previous, cut - 1)?;
            assert!(history.checkpoint(&previous, cut - 1).is_err());
            assert!(history.replay(&state(index - 2)?, cut - 4).is_err());
            assert_eq!(history.bounded_prefix(&head), Err(Error::Budget));
        }
        let rows = history.replay(&head, cut)?;
        let start = if index <= 16 {
            0
        } else {
            ((oracle.len() - 2) / 15) * 15
        };
        assert!(
            rows.iter()
                .map(|r| r.edit().reference())
                .eq(oracle.iter().skip(start))
        );
        assert!(rows.len() <= 16);
        if rows.len() != 16 {
            assert!(history.checkpoint(&head, cut).is_err());
        }
        prior = Some(head);
    }
    for (index, expected) in (1_u64..).zip(&oracle) {
        assert_eq!(
            history
                .head(expected.stable(), 2 * index)?
                .map(|r| r.edit().reference()),
            Some(expected)
        );
    }
    Ok(())
}

#[test]
fn replay_distinguishes_retirement_scope_and_cut() -> Result<(), Error> {
    let mut history = History::new("tenant")?;
    history.apply(vec![Edit::write(None, state(1)?, Extent::Point(7))])?;
    history.apply(vec![Edit::retire(state(1)?, state(2)?)])?;
    assert!(history.bounded_prefix(&state(1)?).is_err());
    assert!(history.bounded_prefix(&state(2)?).is_err());
    assert_eq!(history.replay(&state(2)?, 2)?.len(), 2);
    assert!(history.replay(&state(2)?, 1).is_err());
    assert!(history.replay(&state(2)?, 3).is_err());
    let foreign =
        Ref::new("foreign", "installation", Kind::State, "state", "2")?;
    assert_eq!(history.replay(&foreign, 2), Err(Error::Scope));
    Ok(())
}
