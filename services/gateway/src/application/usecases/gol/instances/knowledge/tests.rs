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
use super::custody::{History, Receipt, Selector};
use super::solve::{Admission, Gate, solve};
use super::*;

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
        program: "Paths".into(),
        instance_id: "d0000000-0000-4000-8000-000000000001".into(),
        predicate: "Reach".into(),
        arguments: vec!["A".into(), "C".into()],
        proof: None,
        previous_proof: None,
    }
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
