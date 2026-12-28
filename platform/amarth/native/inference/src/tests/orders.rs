//! External witnesses are adversarial, including when a native solution
//! exists.
use super::*;

fn order(district: &[VariableId], steps: &[VariableId]) -> FixingOrder {
    FixingOrder {
        district: district.to_vec(),
        steps: steps.to_vec(),
    }
}

#[test]
fn frontdoor_checks_actual_order_before_estimation() -> Check {
    let [a, m, y] = ids()?;
    let pin = a.study().revision();
    let g = graph(
        Family::Admg,
        &[a, m, y],
        vec![
            Edge::directed(a, m, pin)?,
            Edge::directed(m, y, pin)?,
            Edge::bidirected(a, y, pin)?,
        ],
    )?;
    let q = question(&g, a, y);
    let valid = [order(&[m], &[y, a]), order(&[y], &[m, a])];
    let proof = import_orders(&q, &valid)?;
    let Verified::Functional(f) = verify(&q, &proof)? else {
        return Err("frontdoor certificate refused".into());
    };
    let risks = f.estimate(Sample {
        revision: q.law,
        axes: &[a, m, y],
        counts: &[36, 4, 5, 5, 5, 5, 4, 36],
    })?;
    assert!((risks.get(1).ok_or("missing risk")? - 0.62).abs() < 1e-12);
    let mut revised = q.clone();
    revised.law = Revision::new(pin.scope(), 7, 2)?;
    assert!(matches!(verify(&revised, &proof), Err(Error::InvalidProof)));

    let foreign = VariableId::new(a.study(), 8)?;
    for invalid in [
        vec![],
        vec![order(&[m], &[y, a])],
        vec![order(&[m, y], &[a])],
        vec![order(&[m], &[a, y]), order(&[y], &[m, a])],
        vec![order(&[m], &[y, a]), order(&[y], &[a, m])],
        vec![order(&[m], &[y, a]), order(&[y], &[m, m])],
        vec![order(&[m], &[y, a]), order(&[y], &[m])],
        vec![order(&[m], &[y, a]), order(&[m], &[y, a])],
        vec![order(&[m], &[y, a]), order(&[y, y], &[m])],
        vec![order(&[m], &[y, a]), order(&[y], &[foreign, a])],
        vec![order(&[m], &[y, a]), order(&[foreign], &[m, a])],
    ] {
        assert_eq!(import_orders(&q, &invalid), Err(Error::InvalidProof));
    }
    Ok(())
}

#[test]
fn both_legal_orders_are_preserved_and_no_bow_is_admitted() -> Check {
    let [a, m, y] = ids()?;
    let g = graph(Family::Admg, &[a, m, y], vec![])?;
    let q = question(&g, a, y);
    let left = import_orders(&q, &[order(&[y], &[a, m])])?;
    let right = import_orders(&q, &[order(&[y], &[m, a])])?;
    assert_ne!(left, right);
    let pin = a.study().revision();
    let bow = graph(
        Family::Admg,
        &[a, y],
        vec![Edge::directed(a, y, pin)?, Edge::bidirected(a, y, pin)?],
    )?;
    let witness = [order(&[y], &[a])];
    assert_eq!(
        import_orders(&question(&bow, a, y), &witness),
        Err(Error::InvalidProof)
    );
    let dag = graph(Family::Dag, &[a, y], vec![])?;
    assert_eq!(
        import_orders(&question(&dag, a, y), &witness),
        Err(Error::Unsupported)
    );
    Ok(())
}
