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
fn fixing_a_shared_collider_does_not_reduce_to_observational_risk() -> Check {
    // See EXTERNAL.md for the two exact laws, in W, M, X, Y order.
    let [w, m, x] = ids()?;
    let y = VariableId::new(w.study(), 4)?;
    let pin = w.study().revision();
    let axes = [w, m, x, y];
    let g = graph(
        Family::Admg,
        &axes,
        vec![
            Edge::directed(w, m, pin)?,
            Edge::directed(m, x, pin)?,
            Edge::directed(x, y, pin)?,
            Edge::bidirected(w, x, pin)?,
            Edge::bidirected(w, y, pin)?,
        ],
    )?;
    let [one, two] = [
        (
            [
                447, 153, 87, 81, 53, 19, 93, 91, 91, 93, 19, 53, 81, 87, 153,
                447,
            ],
            [(3.0 / 8.0, 11.0 / 32.0), (5.0 / 8.0, 21.0 / 32.0)],
        ),
        (
            [
                324, 36, 20, 20, 45, 5, 25, 25, 115, 75, 31, 79, 156, 124,
                236, 684,
            ],
            [(3.0 / 10.0, 3.0 / 11.0), (7.0 / 10.0, 101.0 / 140.0)],
        ),
    ];
    let first = Revision::new(pin.scope(), 2, 1)?;
    let second = Revision::new(pin.scope(), 2, 2)?;
    for (law, other, (counts, answers)) in
        [(first, second, one), (second, first, two)]
    {
        for (arm, (expected, observed)) in answers.into_iter().enumerate() {
            let mut q = question(&g, x, y);
            q.law = law;
            q.interventions.insert(x, u32::try_from(arm)?);
            let sample = Sample {
                revision: q.law,
                axes: &axes,
                counts: &counts,
            };
            let mut mass = 0.0;
            let mut events = 0.0;
            for (index, &count) in counts.iter().enumerate() {
                if (index / 2) % 2 == arm {
                    mass += f64::from(count);
                    if index % 2 == 1 {
                        events += f64::from(count);
                    }
                }
            }
            assert!((events / mass - observed).abs() < 1e-12);
            let supplied = import_orders(&q, &[order(&[y], &[m, w, x])])?;
            for proof in [identify(&q)?, supplied] {
                let Verified::Functional(f) = verify(&q, &proof)? else {
                    return Err("identifiable response refused".into());
                };
                assert_eq!(
                    f.estimate(Sample {
                        revision: other,
                        ..sample
                    }),
                    Err(Error::Invalid)
                );
                let risks = f.estimate(sample)?;
                let [no, yes] = risks.as_slice() else {
                    return Err("missing response level".into());
                };
                assert!((*yes - expected).abs() < 1e-12);
                assert!((*no - (1.0 - expected)).abs() < 1e-12);
                assert!((*yes - observed).abs() > 0.01);
            }

            // A successful numerical answer from the observed chain cannot
            // erase the two bidirected edges of the admitted graph.
            let shortcut = Proof {
                query: q.clone(),
                expression: Expression::Dag(BTreeMap::from([
                    (w, Set::new()),
                    (m, Set::from([w])),
                    (y, Set::from([x])),
                ])),
            };
            assert!(matches!(verify(&q, &shortcut), Err(Error::InvalidProof)));
        }
    }
    Ok(())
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
