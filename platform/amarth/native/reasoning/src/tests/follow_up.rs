use amarth_discovery as search;
use amarth_discovery::Discover;
use amarth_graph::Edge;
use amarth_inference as inference;
use amarth_latent as latent;

use super::*;

struct Oracle;
impl search::Evidence for Oracle {
    fn check(&self, _: &search::Request) -> Result<(), search::Stop> {
        Ok(())
    }

    fn test(
        &mut self,
        q: &search::Query,
    ) -> Result<search::Decision, search::Stop> {
        Ok(if (q.left.key(), q.right.key()) == (1, 3) {
            search::Decision::Independent
        } else {
            search::Decision::Dependent
        })
    }
}

#[test]
fn ambiguity_survives_confirmation_request() -> Test {
    let s = study(1, 1)?;
    let mut request = search::Request {
        study: s,
        protocol: Revision::new(s.scope(), 10, 1)?,
        output: Revision::new(s.scope(), 11, 1)?,
        variables: (1..=3)
            .map(|key| {
                Variable::new(
                    VariableId::new(s, key)?,
                    Domain::Real,
                    Role::Observed,
                )
            })
            .collect::<Result<Vec<_>, _>>()?,
        premises: search::Premises {
            acyclic: Some(true),
            markov: Some(true),
            faithful: Some(true),
            sufficient: Some(true),
            independent_units: Some(true),
            selection_free: Some(true),
            valid_ci: Some(true),
        },
        budget: search::Budget {
            depth: 2,
            steps: 10000,
            tests: 100,
        },
    };
    let candidate = search::PcStable.discover(&request, &mut Oracle)?;
    let review = review_discovery(&request, &candidate)?;
    assert_eq!(review.next(), Next::IndependentConfirmation);
    assert_eq!(review.source().checked_class()?, None);
    request.protocol = Revision::new(s.scope(), 10, 2)?;
    assert!(matches!(
        review_discovery(&request, &candidate),
        Err(Error::Binding)
    ));
    Ok(())
}

#[test]
fn discriminating_measurements_are_requests_only() -> Test {
    let s = study(1, 1)?;
    let pin = |k| Revision::new(s.scope(), k, 1);
    let [x, h, y] = [
        VariableId::new(s, 1)?,
        VariableId::new(s, 2)?,
        VariableId::new(s, 3)?,
    ];
    let g = CandidateGraph::new(
        s,
        pin(4)?,
        Family::Dag,
        vec![
            Variable::new(x, Domain::Real, Role::Observed)?,
            Variable::new(h, Domain::Real, Role::Hidden)?,
            Variable::new(y, Domain::Real, Role::Observed)?,
        ],
        vec![
            Edge::directed(h, x, pin(5)?)?,
            Edge::directed(h, y, pin(5)?)?,
        ],
        Limits::default(),
    )?
    .validate()?;
    let plan = pin(10)?;
    for (mechanism, search, expected) in [
        (
            latent::Mechanism::CommonFactor,
            latent::Search::Undistinguished(plan),
            Next::Indistinguishable(plan),
        ),
        (
            latent::Mechanism::CommonFactor,
            latent::Search::Proposed(plan),
            Next::Observe(latent::Discriminator::IndependentInstrument, plan),
        ),
        (
            latent::Mechanism::Confounder,
            latent::Search::Proposed(plan),
            Next::DesignReview(plan),
        ),
    ] {
        let mut e = latent::Evidence {
            study: s,
            graph: g.revision(),
            assumptions: pin(6)?,
            support: pin(7)?,
            conflict: Some(pin(8)?),
            refuter: pin(9)?,
            alternative: latent::Alternative::SensorDrift,
            search,
        };
        let candidate = latent::explain(&g, [x, h, y], mechanism, e)?;
        assert_eq!(
            review_explanation(&candidate, [x, h, y], mechanism, e)?.next(),
            expected
        );
        assert!(
            review_explanation(&candidate, [y, h, x], mechanism, e).is_err()
        );
        e.conflict = None;
        assert!(
            review_explanation(&candidate, [x, h, y], mechanism, e).is_err()
        );
    }
    Ok(())
}

#[test]
fn obstruction_cannot_request_a_point_estimate() -> Test {
    let s = study(1, 1)?;
    let pin = |k| Revision::new(s.scope(), k, 1);
    let x = VariableId::new(s, 1)?;
    let y = VariableId::new(s, 2)?;
    for bow in [false, true] {
        let mut edges = vec![Edge::directed(x, y, pin(4)?)?];
        if bow {
            edges.push(Edge::bidirected(x, y, pin(5)?)?);
        }
        let g = CandidateGraph::new(
            s,
            pin(6)?,
            Family::Admg,
            vec![
                Variable::new(x, Domain::Binary, Role::Observed)?,
                Variable::new(y, Domain::Binary, Role::Observed)?,
            ],
            edges,
            Limits::default(),
        )?
        .validate()?;
        let mut q = inference::Query {
            graph: &g,
            law: pin(7)?,
            premises: pin(8)?,
            interventions: [(x, 0)].into(),
            outcomes: [y].into(),
        };
        let proof = inference::identify(&q)?;
        let verified = inference::verify(&q, &proof)?;
        let expected = if bow {
            Next::Nonidentifiable
        } else {
            Next::CheckSupport
        };
        assert_eq!(review_inference(&q, &verified)?.next(), expected);
        q.law = pin(9)?;
        assert!(review_inference(&q, &verified).is_err());
    }
    Ok(())
}
