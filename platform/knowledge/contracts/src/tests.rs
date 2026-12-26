use super::*;

#[test]
fn an_authenticated_scalar_must_fit_both_ports() -> Result<(), Refused> {
    let producer = Bounds::new(0, 5).ok_or(Refused)?;
    let consumer = Bounds::new(0, 10).ok_or(Refused)?;
    assert!(consumer.covers(producer));
    assert_eq!(check_scalar(8, producer, consumer), Err(Refused));
    assert_eq!(check_scalar(5, producer, consumer), Ok(()));
    Ok(())
}
