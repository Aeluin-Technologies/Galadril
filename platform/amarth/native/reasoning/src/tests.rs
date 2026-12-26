//! Scientific refusals, replay and counterexamples.
use super::*;
use amarth_graph::{
    CandidateGraph, Domain, Family, GraphError, Limits, Revision, Role, Scope,
    Study, Variable, VariableId,
};
type Test = Result<(), Box<dyn std::error::Error>>;

fn study(tenant: u64, cut: u64) -> Result<Study, GraphError> {
    let s = Scope::new(tenant, 1, 1, 1)?;
    Study::new(Revision::new(s, 1, 1)?, Revision::new(s, 2, cut)?)
}

fn fixture() -> Result<
    (amarth_graph::CheckedGraph, Design, Vec<Block>, Vec<Model>),
    GraphError,
> {
    let s = study(1, 1)?;
    let pin = |key| Revision::new(s.scope(), key, 1);
    let target = VariableId::new(s, 1)?;
    let predictor = VariableId::new(s, 2)?;
    let graph = CandidateGraph::new(
        s,
        pin(3)?,
        Family::Dag,
        vec![
            Variable::new(target, Domain::Real, Role::Observed)?,
            Variable::new(predictor, Domain::Real, Role::Observed)?,
        ],
        vec![],
        Limits::default(),
    )?
    .validate()?;
    let design = Design {
        target,
        graph: graph.revision(),
        manifest: pin(4)?,
        reference: pin(5)?,
        challenge: pin(6)?,
        support: Support::Matched,
        measurements: vec![
            (Measurement::SamplingFrame, 4),
            (Measurement::IndependentInstrument, 1),
        ],
    };
    let mut blocks = Vec::new();
    let mut predictions = Vec::new();
    for i in 0..20 {
        let unit = pin(i + 100)?;
        let x = if i % 2 == 0 { 1.0 } else { -1.0 };
        blocks.push(Block {
            unit,
            reference: x,
            challenge: x + 3.0,
        });
        predictions.push(Block {
            unit,
            reference: 0.0,
            challenge: 0.0,
        });
    }
    let models = vec![Model {
        target,
        graph: graph.revision(),
        fit: pin(9)?,
        training: vec![pin(10)?],
        predictors: vec![predictor],
        predictions,
    }];
    Ok((graph, design, blocks, models))
}

#[test]
fn sensor_change_requests_a_standard_without_editing_graph() -> Test {
    let (graph, mut design, mut blocks, mut models) = fixture()?;
    let report = challenge(&graph, &design, &blocks, &models, || true)?;
    assert_eq!(
        report.review,
        Review::Reconsider {
            predecessor: graph.revision(),
            measurement: Some(Measurement::IndependentInstrument)
        }
    );
    assert!(
        report
            .alternatives
            .iter()
            .any(|e| e.explanation == Explanation::SensorDrift)
    );
    assert!(
        report
            .alternatives
            .iter()
            .any(|e| e.explanation == Explanation::OmittedPredictor)
    );
    assert!(graph.edges().is_empty());
    blocks.reverse();
    design.measurements.reverse();
    for model in &mut models {
        model.predictions.reverse();
    }
    assert_eq!(
        report,
        challenge(&graph, &design, &blocks, &models, || true)?
    );
    design.measurements.clear();
    assert!(matches!(
        challenge(&graph, &design, &blocks, &models, || true)?.review,
        Review::Reconsider {
            measurement: None,
            ..
        }
    ));
    Ok(())
}

#[test]
fn rechecks_cut_training_and_authority() -> Test {
    let (graph, mut design, blocks, mut models) = fixture()?;
    let mut checks = 0;
    assert_eq!(
        challenge(&graph, &design, &blocks, &models, || {
            checks += 1;
            checks < 3
        }),
        Err(Error::Cancelled)
    );
    for other in [study(1, 2)?, study(2, 1)?] {
        design.target = VariableId::new(other, 1)?;
        assert_eq!(
            challenge(&graph, &design, &blocks, &models, || true),
            Err(Error::Binding)
        );
    }
    design.target = VariableId::new(graph.study(), 1)?;
    for model in &mut models {
        model.predictors.push(design.target);
    }
    assert_eq!(
        challenge(&graph, &design, &blocks, &models, || true),
        Err(Error::Design)
    );
    Ok(())
}

#[test]
fn measured_only_comparator_and_failed_family_members_are_retained() -> Test {
    let (graph, design, blocks, mut models) = fixture()?;
    let Some(mut rival) = models.first().cloned() else {
        return Err(Error::Design.into());
    };
    rival.fit = Revision::new(graph.study().scope(), 20, 1)?;
    for (i, p) in rival.predictions.iter_mut().enumerate() {
        p.challenge = match i % 4 {
            0 => 6.0,
            1 => 0.0,
            2 => 4.5,
            _ => 1.5,
        };
    }
    models.push(rival.clone());
    let report = challenge(&graph, &design, &blocks, &models, || true)?;
    assert_eq!(
        report.evidence.get(&rival.fit).map(|test| test.status),
        Some(Status::Unresolved)
    );
    models.reverse();
    assert_eq!(
        report,
        challenge(&graph, &design, &blocks, &models, || true)?
    );
    let Some(first) = models.first_mut() else {
        return Err(Error::Design.into());
    };
    first
        .training
        .push(Revision::new(graph.study().scope(), 100, 2)?);
    assert_eq!(
        challenge(&graph, &design, &blocks, &models, || true),
        Err(Error::Design)
    );
    Ok(())
}

#[test]
fn ties_invalid_units_and_duplicate_membership_fail_closed() -> Test {
    let (graph, mut design, mut blocks, mut models) = fixture()?;
    for b in &mut blocks {
        b.challenge = b.reference;
    }
    let report = challenge(&graph, &design, &blocks, &models, || true)?;
    assert_eq!(report.review, Review::Abstain(Status::Underpowered));
    assert!(report.alternatives.is_empty());
    design.support = Support::Unverified;
    assert_eq!(
        challenge(&graph, &design, &blocks, &models, || true),
        Err(Error::Design)
    );
    design.support = Support::Matched;
    if let Some(b) = blocks.first().copied() {
        blocks.push(b);
    }
    assert_eq!(
        challenge(&graph, &design, &blocks, &models, || true),
        Err(Error::Duplicate)
    );
    blocks.pop();
    for model in &mut models {
        model.predictions.pop();
    }
    assert_eq!(
        challenge(&graph, &design, &blocks, &models, || true),
        Err(Error::Binding)
    );
    for b in &mut blocks {
        b.reference = f64::INFINITY;
    }
    assert_eq!(
        challenge(&graph, &design, &blocks, &models, || true),
        Err(Error::InvalidValue)
    );
    Ok(())
}
