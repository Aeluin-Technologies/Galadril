//! Boundary tests with real GOL contracts and a controlled authority.

use std::collections::BTreeSet;
use std::num::NonZeroU32;

use galadril_ontology::authorization::{Clearance, Computation, Flow};
use galadril_ontology::connection::{Connection, Stage};
use galadril_ontology::knowledge::{
    Dependency, Gate, Identity, ListPosition, ListView, Partition,
    ScientificContract, ScientificInput, ScientificRead, ScientificRoot,
};
use galadril_ontology::shapes::Schema;
use galadril_ontology::{
    Classification, ModuleVersion, Ontology, TypeRef, Version,
};
use sha2::Digest;

use super::{Evidence, Presentation, SCHEMA};

type Error = Box<dyn std::error::Error>;

fn endpoint(name: &str, kind: &str) -> Result<ScientificContract, Error> {
    let owner =
        ModuleVersion::new("gol.science".parse()?, Version::new(1, 0, 0));
    let body = serde_json::from_value(serde_json::json!({"fields":{
        "contractModule":"study.port","contractVersion":"1.0.0","contractName":name,
        "subjectModule":"study.subject","subjectVersion":"1.0.0","subjectName":"Effect",
        "payloadModule":"study.evidence","payloadVersion":"1.0.0","payloadName":"Receipt",
        "kind":kind
    }}))?;
    Ok(ScientificContract::decode(
        &owner.reference("ResultContract".parse()?),
        &body,
    )?)
}

fn context() -> Result<Computation, Error> {
    Ok(Computation::from_inputs(
        Clearance::new(Classification::Restricted),
        Flow::new(Classification::Public),
    )?)
}

const EVIDENCE: Evidence<'static> = Evidence {
    source: b"three original observations",
    plan: b"retain the first and last",
    archive: b"{\"estimate\":0.001}",
    roster: &[[8; 32], [9; 32], [10; 32]],
    selection: &[[8; 32], [10; 32]],
};

#[test]
fn rejects_invalid_subsets_without_silently_normalizing() {
    for selection in
        [[].as_slice(), &[[8; 32], [8; 32]], &[[1; 32]], &[[0; 32]]]
    {
        assert!(
            Evidence {
                selection,
                ..EVIDENCE
            }
            .canonical()
            .is_err()
        );
    }
    for roster in [
        [].as_slice(),
        &[[8; 32], [8; 32], [10; 32]],
        &[[8; 32], [0; 32], [10; 32]],
    ] {
        assert!(Evidence { roster, ..EVIDENCE }.canonical().is_err());
    }
}

#[test]
fn finite_profile_checks_the_byte_and_count_limits() {
    let mut bytes = vec![1; 1024 * 1024];
    assert!(
        Evidence {
            archive: &bytes,
            ..EVIDENCE
        }
        .canonical()
        .is_ok()
    );
    bytes.push(1);
    for part in [bytes.as_slice(), b""] {
        assert!(
            Evidence {
                archive: part,
                ..EVIDENCE
            }
            .canonical()
            .is_err()
        );
        assert!(
            Evidence {
                source: part,
                ..EVIDENCE
            }
            .canonical()
            .is_err()
        );
        assert!(
            Evidence {
                plan: part,
                ..EVIDENCE
            }
            .canonical()
            .is_err()
        );
    }
    let mut ids = (1_u32..=4096)
        .map(|id| sha2::Sha256::digest(id.to_be_bytes()).into())
        .collect::<Vec<super::Occurrence>>();
    assert!(
        Evidence {
            roster: &ids,
            selection: &ids,
            ..EVIDENCE
        }
        .canonical()
        .is_ok()
    );
    ids.push([3; 32]);
    assert!(
        Evidence {
            roster: &ids,
            selection: &ids,
            ..EVIDENCE
        }
        .canonical()
        .is_err()
    );
}

fn with_manifest(
    check: impl FnOnce(
        &Presentation<'_>,
        &ScientificRead<'_>,
        &Gate<'_>,
        &ScientificInput<'_>,
    ) -> Result<(), Error>,
) -> Result<(), Error> {
    let schema = Schema::compile(SCHEMA)?;
    let module = Ontology::new(schema.module().clone());
    let ty = TypeRef::List {
        element: Box::new(TypeRef::Named(
            schema.module().reference("Receipt".parse()?),
        )),
        max_length: NonZeroU32::MIN,
    };
    let view =
        ListView::check(&schema, &module, &ty, &ty, ListPosition::Read)?;
    let source = endpoint("Estimate", "Estimate")?;
    let target = endpoint("Review", "Estimate")?;
    let read = ScientificRead::check(&source, &target, &view)?;
    let aliases = BTreeSet::new();
    let data = EVIDENCE.canonical()?;
    let values = [data.as_slice()];
    let payload =
        view.observe(&mut context()?, &aliases, view.requirements(), &values)?;
    let partition = Partition::new([1; 32], [2; 32])?;
    let sink = Flow::new(Classification::Restricted);
    let control = Dependency::new(
        partition,
        [3; 32],
        Flow::new(Classification::Public),
    )?;
    let seal = Dependency::new(
        partition,
        [4; 32],
        Flow::new(Classification::Internal),
    )?;
    let deps = [5, 6, 7]
        .map(|key| Dependency::new(partition, [key; 32], sink.clone()))
        .into_iter()
        .collect::<Result<Vec<_>, _>>()?;
    let roots = EVIDENCE
        .roster
        .iter()
        .zip(&deps)
        .map(|(&occurrence, dependency)| ScientificRoot {
            occurrence,
            dependency,
        })
        .collect::<Vec<_>>();
    let route = Connection {
        purpose: "audit".parse()?,
        destination: "lab".parse()?,
    };
    let gate = Gate {
        control: &control,
        sink: &sink,
        route: &route,
    };
    let run = Identity::new("research".parse()?, source.key().clone(), "one")?;
    let manifest = ScientificInput {
        producer: &source,
        payload: &payload,
        run: &run,
        seal: &seal,
        expected_roots: 3,
        roots: &roots,
    };
    let offer = Presentation {
        producer: &source,
        recipient: &target,
        run: &run,
        partition,
        evidence: EVIDENCE,
    };
    check(&offer, &read, &gate, &manifest)
}

#[test]
fn keeps_the_original_manifest_with_every_obligation() -> Result<(), Error> {
    with_manifest(|offer, read, gate, manifest| {
        let partition = offer.partition;

        let mut stages = Vec::new();
        let checked = offer.review(
            read,
            gate,
            &mut context()?,
            manifest,
            |stage, obligations| {
                assert_eq!(
                    obligations,
                    &[[3; 32], [4; 32], [5; 32], [6; 32], [7; 32]].into()
                );
                stages.push(stage);
                Some(partition)
            },
        )?;
        assert_eq!(stages, [Stage::Read, Stage::Release]);
        assert!(std::ptr::eq(checked.value().input(), manifest));
        assert_eq!(checked.label(), gate.sink);
        Ok(())
    })
}

#[test]
fn rejects_changes_to_evidence_and_selected_roles() -> Result<(), Error> {
    with_manifest(|offer, read, gate, manifest| {
        let partition = offer.partition;

        for evidence in [
            Evidence {
                roster: &[[9; 32], [8; 32], [10; 32]],
                ..EVIDENCE
            },
            Evidence {
                selection: &[[10; 32], [8; 32]],
                ..EVIDENCE
            },
            Evidence {
                selection: &[[8; 32], [9; 32]],
                ..EVIDENCE
            },
            Evidence {
                roster: &[[8; 32], [10; 32]],
                ..EVIDENCE
            },
            Evidence {
                source: b"revised",
                ..EVIDENCE
            },
            Evidence {
                plan: b"exploratory",
                ..EVIDENCE
            },
            Evidence {
                archive: b"{\"estimate\":1e-3}",
                ..EVIDENCE
            },
        ] {
            let mut ctx = context()?;
            let bad = Presentation { evidence, ..*offer };
            assert!(
                bad.review(read, gate, &mut ctx, manifest, |_, _| Some(
                    partition
                ))
                .is_err()
            );
            assert!(ctx.current_label().is_err());
        }
        Ok(())
    })
}

#[test]
fn rejects_rebound_authority_roots() -> Result<(), Error> {
    with_manifest(|offer, read, gate, manifest| {
        let partition = offer.partition;

        // Even an internally consistent receipt cannot change which ordered
        // roots the host resolved to live permissions.
        let mut reversed: Vec<_> = manifest
            .roots
            .iter()
            .rev()
            .map(|root| ScientificRoot {
                occurrence: root.occurrence,
                dependency: root.dependency,
            })
            .collect();
        for repeat in [false, true] {
            if repeat {
                reversed.first_mut().ok_or("no root")?.occurrence = [9; 32];
            }
            let changed = ScientificInput {
                roots: &reversed,
                ..*manifest
            };
            let mut ctx = context()?;
            let mut trace = Vec::new();
            let result =
                offer.review(read, gate, &mut ctx, &changed, |stage, _| {
                    trace.push(stage);
                    Some(partition)
                });
            assert!(result.is_err());
            assert_eq!(trace, [Stage::Read]);
            assert!(ctx.current_label().is_err());
        }
        Ok(())
    })
}

#[test]
fn rejects_cross_kind_run_and_scope_changes() -> Result<(), Error> {
    with_manifest(|offer, read, gate, manifest| {
        let partition = offer.partition;

        let foreign = Partition::new([12; 32], [2; 32])?;
        let other = Partition::new([1; 32], [11; 32])?;
        let next = Identity::new(
            "research".parse()?,
            offer.producer.key().clone(),
            "two",
        )?;
        let wrong = endpoint("Mechanism", "Mechanism")?;
        for bad in [
            Presentation {
                recipient: &wrong,
                ..*offer
            },
            Presentation {
                producer: &wrong,
                ..*offer
            },
            Presentation {
                run: &next,
                ..*offer
            },
            Presentation {
                partition: other,
                ..*offer
            },
            Presentation {
                partition: foreign,
                ..*offer
            },
        ] {
            let mut ctx = context()?;
            assert!(
                bad.review(read, gate, &mut ctx, manifest, |_, _| Some(
                    partition
                ))
                .is_err()
            );
            assert!(ctx.current_label().is_err());
        }
        Ok(())
    })
}

#[test]
fn checks_scope_and_permissions_twice() -> Result<(), Error> {
    with_manifest(|offer, read, gate, manifest| {
        let partition = offer.partition;
        let foreign = Partition::new([12; 32], [2; 32])?;
        let other = Partition::new([1; 32], [11; 32])?;
        for stage in [Stage::Read, Stage::Release] {
            for granted in [None, Some(foreign), Some(other)] {
                let mut ctx = context()?;
                let mut trace = Vec::new();
                assert!(
                    offer
                        .review(read, gate, &mut ctx, manifest, |s, _| {
                            trace.push(s);
                            if s == stage { granted } else { Some(partition) }
                        })
                        .is_err()
                );
                assert_eq!(trace.last(), Some(&stage));
                assert!(ctx.current_label().is_err());
            }
        }
        let low = Gate {
            sink: &Flow::new(Classification::Public),
            ..*gate
        };
        let mut ctx = context()?;
        assert!(
            offer
                .review(read, &low, &mut ctx, manifest, |_, _| Some(partition))
                .is_err()
        );
        assert!(ctx.current_label().is_err());
        Ok(())
    })
}
