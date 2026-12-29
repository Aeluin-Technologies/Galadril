//! Exercise the real compiled fragment, authority latch and certificate store.

use std::collections::BTreeMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

use anyhow::{Context, Result, ensure};
use galadril_ontology::Classification;
use galadril_ontology::authorization::{Clearance, Flow};
use galadril_ontology::instance::{DefinitionPin, Instance, InstanceBody};
use galadril_ontology::rules::Program;
use serde_json::json;

use super::super::super::EvidencePages;
use super::super::super::receipts::ReceiptSigner;
use super::Question;
use super::custody::{History, Receipt, Selector};
use super::solve::{Admission, Gate, solve};

const RULES: &str = "
    domain Node = A | B | C;
    input Edge(Node, Node);
    output Reach(Node, Node);
    rule seed: Reach(?x, ?y) :- Edge(?x, ?y);
    rule step: Reach(?x, ?z) :- Reach(?x, ?y), Edge(?y, ?z);
    rule negative: !Reach(?x, ?y) :- !Edge(?x, ?y);
";

fn question() -> Question {
    Question {
        audience: super::Audience::Browser,
        expected_revision: None,
        program: "Paths".into(),
        instance_id: "d0000000-0000-4000-8000-000000000001".into(),
        predicate: "Reach".into(),
        arguments: vec!["A".into(), "C".into()],
        proof: None,
        previous_proof: None,
    }
}

#[test]
fn pins_are_checked_before_publication_and_model_transfer_is_host_only()
-> Result<()> {
    let source = row(2, "[]");
    let mut request = question();
    for pin in ["1", "02", "3", ""] {
        request.expected_revision = Some(pin.into());
        assert!(request.require_revision(&source).is_err());
    }
    request.expected_revision = Some("2".into());
    request.require_revision(&source)?;
    let wire = json!({"instance_id":source.instance_id,"program":"Paths",
        "predicate":"Reach","arguments":["A","C"],"audience":"Model"});
    assert!(serde_json::from_value::<Question>(wire).is_err());
    Ok(())
}

fn row(revision: u64, observations: &str) -> Instance {
    Instance {
        instance_id: question().instance_id,
        installation_id: "b0000000-0000-4000-8000-000000000001".into(),
        workspace_id: "c0000000-0000-4000-8000-000000000001".into(),
        tenant_id: "tenant".into(),
        actor_id: "owner".into(),
        state: "active".into(),
        revision,
        body: InstanceBody {
            fields: BTreeMap::from([(
                "observations".into(),
                json!(observations),
            )]),
            ..InstanceBody::default()
        },
        definition: DefinitionPin {
            ontology_id: "fixture.network".into(),
            module_version: "1.0.0".into(),
            source_revision: "a".repeat(64),
            generation: "b".repeat(32),
            sha256: "c".repeat(64),
            symbol: "Graph".into(),
            kind: "entity".into(),
        },
    }
}

fn admission() -> Result<Admission> {
    Ok(Admission {
        archive: [0xcc; 32],
        program: Program::compile(RULES)?,
        flow: Flow::new(Classification::Confidential),
        clearance: Clearance::new(Classification::Restricted),
    })
}

struct Policy(AtomicBool);

#[async_trait::async_trait]
impl Gate for Policy {
    async fn persist(
        &self,
        expected: &Admission,
        _: &mut Receipt,
    ) -> Result<()> {
        self.recheck(expected).await
    }

    async fn recheck(&self, _: &Admission) -> Result<()> {
        ensure!(!self.0.load(Ordering::SeqCst), "Denied");
        Ok(())
    }
}

fn selector() -> Selector {
    Selector {
        collection: [9; 32],
        query: [10; 32],
    }
}

const CHAIN: &str = r#"[{"predicate":"Edge","arguments":["A","B"],"refuted":false},{"predicate":"Edge","arguments":["B","C"],"refuted":false}]"#;

#[tokio::test]
async fn revision_removes_stale_support_and_rechecks_empty_answers()
-> Result<()> {
    let policy = Policy(AtomicBool::new(false));
    let input = admission()?;
    let request = question();
    let first = row(1, CHAIN);
    let initial = History::new(vec![first.clone()], &first, selector(), None)?;
    let (answer, proof) = solve(&input, &policy, &initial, &request).await?;
    ensure!(answer == "supported");
    let next = row(2, "[]");
    let mut correction = question();
    correction.previous_proof = Some("previous".into());
    let corrected = History::new(
        vec![first, next.clone()],
        &next,
        selector(),
        Some(proof),
    )?;
    let (answer, updated) =
        solve(&input, &policy, &corrected, &correction).await?;
    ensure!(answer == "unknown");
    let fresh = History::new(vec![next.clone()], &next, selector(), None)?;
    let (_, complete) = solve(&input, &policy, &fresh, &request).await?;
    ensure!(updated.certificate == complete.certificate);
    policy.0.store(true, Ordering::SeqCst);
    ensure!(
        solve(&input, &policy, &corrected, &correction)
            .await
            .is_err()
    );
    ensure!(solve(&input, &policy, &fresh, &request).await.is_err());
    Ok(())
}

#[tokio::test]
async fn never_infer_absence_from_invalid_observations() -> Result<()> {
    let input = admission()?;
    let policy = Policy(AtomicBool::new(false));
    for observations in [
        "",
        "{}",
        "[{}]",
        r#"[{"predicate":"Reach","arguments":["A","B"],"refuted":false}]"#,
        r#"[{"predicate":"Edge","arguments":["A","D"],"refuted":false}]"#,
        r#"[{"predicate":"Edge","arguments":["A","B"],"refuted":false,"extra":false}]"#,
    ] {
        let record = row(1, observations);
        let history =
            History::new(vec![record.clone()], &record, selector(), None)?;
        ensure!(solve(&input, &policy, &history, &question()).await.is_err());
    }
    Ok(())
}

#[derive(Default)]
struct Pages(Mutex<BTreeMap<[u8; 32], Vec<u8>>>);
impl EvidencePages for Pages {
    fn insert(&self, _: &str, pages: &[([u8; 32], &[u8])]) -> Result<()> {
        let mut stored =
            self.0.lock().map_err(|_| anyhow::anyhow!("store"))?;
        for (id, bytes) in pages {
            stored.insert(*id, bytes.to_vec());
        }
        Ok(())
    }

    fn insert_knowledge(
        &self,
        tenant: &str,
        pages: &[([u8; 32], &[u8])],
    ) -> Result<()> {
        self.insert(tenant, pages)
    }

    fn fetch(&self, _: &str, id: [u8; 32]) -> Result<Vec<u8>> {
        self.0
            .lock()
            .map_err(|_| anyhow::anyhow!("store"))?
            .get(&id)
            .cloned()
            .context("missing")
    }
}

#[tokio::test]
async fn restart_requires_same_actor_exact_history_and_intact_pages()
-> Result<()> {
    let policy = Policy(AtomicBool::new(false));
    let input = admission()?;
    let mut request = question();
    let original = row(1, CHAIN);
    let history =
        History::new(vec![original.clone()], &original, selector(), None)?;
    let (_, issued) = solve(&input, &policy, &history, &request).await?;
    let pages = Arc::new(Pages::default());
    let reopen = || -> Result<ReceiptSigner> {
        Ok(ReceiptSigner::new(&[5; 32])?.with_pages(Arc::clone(&pages) as _))
    };
    let token = issued.seal(&reopen()?, "tenant")?;
    request.proof = Some(token.clone());
    ensure!(Receipt::open(&reopen()?, "foreign", &token).is_err());
    let restored = || Receipt::open(&reopen()?, "tenant", &token);
    let mut other = selector();
    other.query = [9; 32];
    ensure!(
        History::new(
            vec![original.clone()],
            &original,
            other,
            Some(restored()?)
        )
        .is_err()
    );
    let changed = row(1, "[]");
    ensure!(
        History::new(
            vec![changed.clone()],
            &changed,
            selector(),
            Some(restored()?)
        )
        .is_err()
    );
    let valid = History::new(
        vec![original.clone()],
        &original,
        selector(),
        Some(restored()?),
    )?;
    let (status, proof) = solve(&input, &policy, &valid, &request).await?;
    ensure!(status == "supported" && proof.certificate == issued.certificate);
    pages
        .0
        .lock()
        .map_err(|_| anyhow::anyhow!("store"))?
        .clear();
    ensure!(restored().is_err());
    Ok(())
}

#[test]
fn only_one_specific_evidence_mode_is_admitted() -> Result<()> {
    let mut request = question();
    request.proof = Some("current".into());
    request.previous_proof = Some("previous".into());
    ensure!(request.validate().is_err());
    request.previous_proof = None;
    request.validate()?;
    for token in [json!(null), json!(""), json!("a".repeat(1025))] {
        let wire = json!({"instance_id":request.instance_id,"program":"Paths",
        "predicate":"Reach","arguments":["A","C"],"proof":token});
        ensure!(serde_json::from_value::<Question>(wire).is_err());
    }
    Ok(())
}

#[tokio::test]
async fn disagreement_and_refutation_remain_distinct_and_bounded() -> Result<()>
{
    let input = admission()?;
    let policy = Policy(AtomicBool::new(false));
    let negative =
        json!({"predicate":"Edge","arguments":["A","C"],"refuted":true});
    let positive =
        json!({"predicate":"Edge","arguments":["A","C"],"refuted":false});
    for (facts, status) in [
        (json!([negative]), "refuted"),
        (json!([positive, negative]), "conflicting"),
    ] {
        let current = row(1, &facts.to_string());
        let history =
            History::new(vec![current.clone()], &current, selector(), None)?;
        let (actual, proof) =
            solve(&input, &policy, &history, &question()).await?;
        ensure!(actual == status);
        ensure!(proof.first(selector(), 1, false)? == 1);
        ensure!(proof.first(selector(), 2, true)? == 1);
        for (head, revise) in [
            (0, false),
            (1, true),
            (2, false),
            (3, true),
            (u64::MAX, true),
        ] {
            ensure!(proof.first(selector(), head, revise).is_err());
        }
    }
    Ok(())
}

#[test]
fn every_authority_dimension_changes_the_recovery_key() -> Result<()> {
    use crate::application::usecases::instances::Installation;
    let request = question();
    let original = row(1, CHAIN);
    let release = Installation {
        capability_id: "data.paths".into(),
        version: "1".into(),
        revision: "active".into(),
        workspace_id: original.workspace_id.clone(),
    };
    let binding = Selector::bind("alice", &release, &original, &request)?;
    ensure!(binding != Selector::bind("bob", &release, &original, &request)?);
    for field in 0..9 {
        let mut record = original.clone();
        let mut modified = release.clone();
        let mut target = question();
        match field {
            0 => record.tenant_id.push('x'),
            1 => record.actor_id.push('x'),
            2 => record.installation_id.push('x'),
            3 => record.definition.generation.push('x'),
            4 => modified.revision.push('x'),
            5 => target.program.push('X'),
            6 => target.arguments.reverse(),
            7 => target.audience = super::Audience::Model,
            _ => record.instance_id.push('x'),
        }
        ensure!(
            binding != Selector::bind("alice", &modified, &record, &target)?
        );
    }
    Ok(())
}

#[tokio::test]
async fn retained_classification_and_scope_cannot_be_substituted() -> Result<()>
{
    let policy = Policy(AtomicBool::new(false));
    let input = admission()?;
    let request = question();
    let first = row(1, CHAIN);
    let initial = History::new(vec![first.clone()], &first, selector(), None)?;
    let (_, issued) = solve(&input, &policy, &initial, &request).await?;
    let current =
        History::new(vec![first.clone()], &first, selector(), Some(issued))?;
    let mut denied = admission()?;
    denied.clearance = Clearance::new(Classification::Internal);
    denied.flow = Flow::new(Classification::Internal);
    ensure!(solve(&denied, &policy, &current, &request).await.is_err());
    let mut other = admission()?;
    other.archive = [33; 32];
    ensure!(solve(&other, &policy, &current, &request).await.is_err());
    let mut no_release = admission()?;
    no_release.flow.destinations = Some(["registry".parse()?].into());
    ensure!(
        solve(&no_release, &policy, &current, &request)
            .await
            .is_err()
    );
    let missing = row(3, "[]");
    ensure!(
        History::new(
            vec![first.clone(), missing.clone()],
            &missing,
            selector(),
            current.previous
        )
        .is_err()
    );
    let mut wrong = row(2, "[]");
    wrong.tenant_id = "other".into();
    ensure!(
        History::new(vec![first, wrong.clone()], &wrong, selector(), None)
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn independent_consumer_can_replay_the_exact_logical_proof() -> Result<()>
{
    use galadril_ontology::certification::{Pin, verify};
    use galadril_ontology::deduction::Scope;
    use galadril_ontology::rules::Polarity;
    use sha2::{Digest, Sha256};

    use crate::application::usecases::instances::Installation;

    let source = row(1, CHAIN);
    let release = Installation {
        capability_id: "data.paths".into(),
        version: "1".into(),
        revision: "active".into(),
        workspace_id: source.workspace_id.clone(),
    };
    let request = question();
    let selector = Selector::bind("alice", &release, &source, &request)?;
    let history = History::new(vec![source.clone()], &source, selector, None)?;
    let (_, issued) = solve(
        &admission()?,
        &Policy(AtomicBool::new(false)),
        &history,
        &request,
    )
    .await?;

    let program = Program::compile(RULES)?;
    let tenant =
        Sha256::digest(b"galadril.knowledge.tenant.v1\0\"tenant\"").into();
    let scope = Scope::new(tenant, program.digest()?, 1)?;
    let edge =
        |a: &str, b: &str| program.atom("Edge", &[a, b], Polarity::Support);
    let snapshot =
        program.snapshot(scope, &[edge("A", "B")?, edge("B", "C")?])?;
    let collection = Sha256::new()
        .chain_update(b"galadril.knowledge.collection.v1\0")
        .chain_update(serde_json::to_vec(&(
            "tenant",
            "owner",
            &source.installation_id,
            &source.workspace_id,
            &source.instance_id,
            &release,
            &source.definition,
            "Paths",
        ))?)
        .finalize()
        .into();
    let inputs = Sha256::new()
        .chain_update(b"galadril.knowledge.revision.v1\0")
        .chain_update(serde_json::to_vec(&source)?)
        .finalize()
        .into();
    let pin = Pin::new(collection, [0xcc; 32], inputs)?;
    let model = verify(pin, &snapshot, &issued.bytes()?)?;
    ensure!(model.contains(program.atom(
        "Reach",
        &["A", "C"],
        Polarity::Support
    )?));
    ensure!(
        verify(
            pin,
            &program.snapshot(scope, &[edge("A", "B")?])?,
            &issued.bytes()?
        )
        .is_err()
    );
    Ok(())
}

/// Simulate a revocation while the replica is synchronizing durable pages.
struct RevokingPages(Arc<Policy>);

impl EvidencePages for RevokingPages {
    fn insert(&self, _: &str, _: &[([u8; 32], &[u8])]) -> Result<()> {
        anyhow::bail!("knowledge may not use operational reserve")
    }

    fn insert_knowledge(
        &self,
        _: &str,
        _: &[([u8; 32], &[u8])],
    ) -> Result<()> {
        self.0.0.store(true, Ordering::SeqCst);
        Ok(())
    }

    fn fetch(&self, _: &str, _: [u8; 32]) -> Result<Vec<u8>> {
        anyhow::bail!("unexpected read")
    }
}

#[tokio::test]
async fn revocation_during_page_publication_suppresses_the_reply() -> Result<()>
{
    let gate = Arc::new(Policy(AtomicBool::new(false)));
    let input = admission()?;
    let request = question();
    let head = row(1, CHAIN);
    let history = History::new(vec![head.clone()], &head, selector(), None)?;
    let signer = ReceiptSigner::new(&[5; 32])?
        .with_pages(Arc::new(RevokingPages(Arc::clone(&gate))));
    let outcome = request
        .answer(&signer, &history, gate.as_ref(), &input)
        .await;
    ensure!(gate.0.load(Ordering::SeqCst));
    ensure!(outcome.is_err());
    Ok(())
}

#[test]
fn occurrence_custody_and_retraction_survive_the_gol_bridge() -> Result<()> {
    use eskg_core::Key;
    use eskg_gol::maintenance::{Cut, State};
    use galadril_ontology::certification::Pin;
    let input = admission()?;
    let cut = |row: &Instance| -> Result<Cut> {
        let mut cut = Cut {
            tenant: super::projection::checked(Key::new(&row.tenant_id))?,
            domain: super::projection::checked(Key::new("paths"))?,
            tenant_pin: [1; 32],
            pin: Pin::new(
                selector().collection,
                input.archive,
                super::custody::hash(b"record", row)?,
            )?,
            revision: row.revision,
            claims: BTreeMap::new(),
            proofs: Vec::new(),
        };
        let origin = crate::application::ports::instances::Origin {
            writer: "actual-author".into(),
            request: "immutable-command".into(),
        };
        super::projection::occurrences(
            &mut cut,
            row,
            &input.program,
            &origin,
        )?;
        Ok(cut)
    };
    let initial = cut(&row(1, CHAIN))?;
    assert_eq!(initial.claims.len(), 2);
    assert_eq!(initial.proofs.len(), 4);
    let source = initial.proofs.first().context("missing support")?;
    assert_eq!(source.activity().key(), "immutable-command");
    assert!(
        source
            .inputs()
            .iter()
            .any(|d| d.reference().key() == "actual-author")
    );
    let active = super::projection::checked(State::rebuild(
        &input.program,
        initial.clone(),
    ))?;
    assert!(!active.postings().is_empty());
    let restored = super::projection::checked(State::recover(
        &input.program,
        initial,
        active.certificate(),
    ))?;
    assert!(
        State::recover(
            &input.program,
            cut(&row(1, "[]"))?,
            active.certificate()
        )
        .is_err()
    );
    let empty = cut(&row(2, "[]"))?;
    let delta = super::projection::checked(
        restored.advance(&input.program, empty.clone()),
    )?;
    let reference =
        super::projection::checked(State::rebuild(&input.program, empty))?;
    assert!(!delta.removed.is_empty());
    assert_eq!(reference.output(), delta.next.output());
    assert_eq!(reference.postings(), delta.next.postings());
    Ok(())
}

#[test]
fn recovery_roles_require_one_history_and_an_exact_revision() -> Result<()> {
    use crate::application::ports::instances::ProjectionRecovery;
    let current = row(3, CHAIN);
    let anchor = [7; 32];
    let recovery = |candidate: &Instance| {
        super::custody::recovery_role(candidate, &current, anchor)
    };
    ensure!(matches!(
        recovery(&current)?,
        ProjectionRecovery::Current(value) if value == anchor
    ));
    ensure!(matches!(
        recovery(&row(2, "[]"))?,
        ProjectionRecovery::Predecessor(value) if value == anchor
    ));

    ensure!(
        super::custody::recovery_role(&row(0, CHAIN), &row(1, CHAIN), anchor)
            .is_err()
    );
    let mut foreign = row(2, CHAIN);
    foreign.tenant_id = "other".into();
    let mut different = row(2, CHAIN);
    different.instance_id = "other".into();
    for candidate in [
        foreign,
        different,
        row(3, "[]"),
        row(1, CHAIN),
        row(4, CHAIN),
        row(u64::MAX, CHAIN),
    ] {
        ensure!(recovery(&candidate).is_err());
    }
    Ok(())
}
