use std::sync::atomic::Ordering;

use serde_json::json;

use super::super::{
    Context, Instance, Query, Replacement, Result, Uuid, Value, ensure,
};
use super::fixture::{actor, install, item, service};
use crate::application::usecases::authorization::QueryContext;
use crate::application::usecases::instances::DocumentOrigin;

#[tokio::test]
async fn endpoints_are_admitted_before_graph_disclosure() -> Result<()> {
    let installation = install();
    let mut root = item(&installation);
    root.body.fields.insert("title".into(), json!("sensitive"));
    let other = item(&installation);
    let mut edge = item(&installation);
    edge.definition.kind = "relation".into();
    edge.definition.symbol = "Link".into();
    edge.body.roles.insert(
        "participants".into(),
        vec![root.instance_id.clone(), other.instance_id.clone()],
    );
    let rows = vec![root.clone(), other.clone(), edge.clone()];
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, _) = service(rows.clone(), 3, Some(other.instance_id.clone()));
    let human = api
        .query(
            &user,
            &installation,
            Query::Context {
                instance_id: root.instance_id.clone(),
            },
        )
        .await?;
    ensure!(human.to_string().contains("sensitive"));
    ensure!(
        api.model_context(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    for row in [&other, &edge] {
        let (limited, store) =
            service(rows.clone(), 2, Some(row.instance_id.clone()));
        let view = limited
            .model_context(&user, &installation, &root.instance_id)
            .await?;
        let nodes = view
            .get("instances")
            .and_then(Value::as_array)
            .context("No context")?;
        assert_eq!(nodes.len(), 1);
        assert!(!view.to_string().contains(&row.instance_id));
        store
            .revoked_read
            .set(row.instance_id.clone())
            .map_err(|_| anyhow::anyhow!("Already revoked"))?;
        ensure!(
            limited
                .model_context(&user, &installation, &root.instance_id)
                .await
                .is_err()
        );
        let (full, _) =
            service(rows.clone(), 3, Some(row.instance_id.clone()));
        ensure!(
            full.model_context(&user, &installation, &root.instance_id)
                .await
                .is_err()
        );
    }
    for capacity in 1..=4 {
        let (api, _) = service(rows.clone(), capacity, None);
        let view = api
            .model_context(&user, &installation, &root.instance_id)
            .await?;
        let nodes = view
            .get("instances")
            .and_then(Value::as_array)
            .context("No context")?;
        assert_eq!(nodes.len(), if capacity >= 3 { 3 } else { 1 });
        assert!(!view.to_string().contains("sensitive"));
    }
    Ok(())
}

#[tokio::test]
async fn only_consented_nonsecret_root_fields_leave_the_model_boundary()
-> Result<()> {
    let installation = install();
    let mut root = item(&installation);
    root.body.fields.insert("title".into(), json!("approved"));
    root.body.fields.insert("notes".into(), json!("private"));
    root.body.documents.push("a".repeat(32));
    let context = QueryContext::default();
    let user = actor(&context);
    let mut consent = crate::domain::pengolo::FieldConsent {
        deduction: false,
        selected_fields: vec!["title".into()],
        expected_revision: root.revision,
        expected_digest: root.definition.sha256.clone(),
        consent: true,
    };
    let (api, _) = service(vec![root.clone()], 3, None);
    let id = &root.instance_id;
    let payload = api
        .selected_facts(&user, &installation, id, &consent)
        .await?;
    assert_eq!(
        payload,
        json!({"fields":{"title":"approved"},"revision":1,"sha256":root.definition.sha256})
    );
    let (denied, _) = service(vec![root.clone()], 3, Some(id.clone()));
    assert!(
        denied
            .selected_facts(&user, &installation, id, &consent)
            .await
            .is_err()
    );
    for invalid in [
        json!("owner"),
        json!("tenant"),
        json!({"credential":"private"}),
        json!("a".repeat(32)),
        json!("☀".repeat(342)),
        json!(null),
    ] {
        let mut row = root.clone();
        row.body.fields.insert("title".into(), invalid);
        let (unsafe_value, _) = service(vec![row], 3, None);
        assert!(
            unsafe_value
                .selected_facts(&user, &installation, id, &consent)
                .await
                .is_err()
        );
    }
    consent.expected_revision += 1;
    assert!(
        api.selected_facts(&user, &installation, id, &consent)
            .await
            .is_err()
    );
    consent.expected_revision = 1;
    consent.expected_digest = "f".repeat(64);
    assert!(
        api.selected_facts(&user, &installation, id, &consent)
            .await
            .is_err()
    );
    consent.expected_digest.clone_from(&root.definition.sha256);
    consent.consent = false;
    assert!(
        api.selected_facts(&user, &installation, id, &consent)
            .await
            .is_err()
    );
    consent.consent = true;
    consent.selected_fields.push("notes".into());
    assert!(
        api.selected_facts(&user, &installation, id, &consent)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn document_search_never_expands_an_empty_or_unlinked_scope()
-> Result<()> {
    let installation = install();
    let mut root = item(&installation);
    let mut unrelated = item(&installation);
    unrelated.body.documents.push("a".repeat(32));
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, _) = service(vec![root.clone(), unrelated.clone()], 4, None);
    assert!(
        api.linked_documents(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    root.body.documents.push("b".repeat(32));
    let (api, inventory) = service(vec![root.clone(), unrelated], 4, None);
    let binding = api
        .linked_documents(&user, &installation, &root.instance_id)
        .await?;
    assert_eq!(
        binding.documents,
        std::collections::BTreeSet::from(["b".repeat(32)])
    );
    inventory.revoked.store(true, Ordering::SeqCst);
    assert!(
        api.linked_documents(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );

    root.body.documents.push("d".repeat(32));
    let (api, _) = service(vec![root.clone()], 4, None);
    assert!(
        api.linked_documents(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn wrong_scope_and_revocation_under_lock_fail_closed() -> Result<()> {
    let installation = install();
    let row = item(&installation);
    let context = QueryContext::default();
    let user = actor(&context);
    for field in ["actor_id", "tenant_id", "workspace_id", "installation_id"] {
        let mut data = serde_json::to_value(&row)?;
        *data.get_mut(field).context("No field")? = json!("foreign");
        let (api, _) = service(vec![serde_json::from_value(data)?], 3, None);
        let get = Query::Get {
            instance_id: row.instance_id.clone(),
        };
        assert!(api.query(&user, &installation, get).await.is_err());
    }
    let (api, store) = service(vec![], 3, None);
    store.expire_at_commit.store(true, Ordering::SeqCst);
    let request = Replacement {
        request_id: Uuid::new_v4().to_string(),
        instance_id: row.instance_id,
        expected_revision: 0,
        definition: row.definition,
        state: "active".into(),
        body: row.body,
        migrate_from: None,
        document_import: None,
    };
    assert!(api.commit(&user, &installation, request).await.is_err());
    assert!(!store.committed.load(Ordering::SeqCst));
    Ok(())
}

#[tokio::test]
async fn evidence_reuses_entity_provenance_without_converting_business_roles()
-> Result<()> {
    let installation = install();
    let mut entity = item(&installation);
    entity
        .body
        .fields
        .insert("title".into(), json!("sensitive"));
    let mut edge = item(&installation);
    edge.definition.symbol = "Link".into();
    edge.definition.kind = "relation".into();
    let (api, _) = service(vec![entity.clone(), edge.clone()], 4, None);
    let context = QueryContext::default();
    let user = actor(&context);
    let request = |row: &Instance| {
        serde_json::from_value::<Query>(
            json!({"operation":"entity_reference","instance_id":row.instance_id}),
        )
    };
    let value = api.query(&user, &installation, request(&entity)?).await?;
    let reference: crate::application::ports::relations_store::GolReference =
        serde_json::from_value(value)?;
    assert_eq!(reference.symbol_key, "test.inventory::Item");
    assert_eq!(reference.source_revision, entity.definition.source_revision);
    assert_eq!(reference.generation_id, entity.definition.generation);
    assert!(
        api.query(&user, &installation, request(&edge)?)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn document_origin_requires_the_current_active_root_and_live_release()
-> Result<()> {
    let installation = install();
    let pin = Uuid::parse_str(&installation.revision)?;
    let root = item(&installation);
    let id = root.instance_id.clone();
    let mut stale = item(&installation);
    stale.body.documents.push("d".repeat(32));
    let stale_id = stale.instance_id.clone();
    let (api, store) = service(vec![root, stale], 2, None);
    let context = QueryContext::default();
    let user = actor(&context);
    let origin = DocumentOrigin::parse(&id, 1, vec![])?;
    api.document_sources(&user, &installation, &origin, pin)
        .await?;
    ensure!(
        api.document_sources(
            &user,
            &installation,
            &DocumentOrigin::parse(&id, 2, vec![])?,
            pin
        )
        .await
        .is_err()
    );
    ensure!(
        api.document_sources(&user, &installation, &origin, Uuid::new_v4())
            .await
            .is_err()
    );
    ensure!(
        api.document_sources(
            &user,
            &installation,
            &DocumentOrigin::parse(&stale_id, 1, vec![])?,
            pin
        )
        .await
        .is_err()
    );
    store.revoked.store(true, Ordering::SeqCst);
    ensure!(
        api.document_sources(&user, &installation, &origin, pin)
            .await
            .is_err()
    );
    Ok(())
}

#[test]
fn document_sources_require_distinct_canonical_revision_pins() -> Result<()> {
    let root = Uuid::new_v4().to_string();
    let pin = (Uuid::new_v4().to_string(), 1);
    for invalid in [
        vec![(root.clone(), 2)],
        vec![pin.clone(), pin],
        vec![(Uuid::nil().to_string(), 1)],
        vec![(Uuid::new_v4().simple().to_string(), 1)],
        vec![(Uuid::new_v4().to_string(), 0)],
        (0..64).map(|_| (Uuid::new_v4().to_string(), 1)).collect(),
    ] {
        ensure!(DocumentOrigin::parse(&root, 1, invalid).is_err());
    }
    let mut limit = vec![(root.clone(), 1)];
    limit.extend((0..63).map(|_| (Uuid::new_v4().to_string(), 1)));
    DocumentOrigin::parse(&root, 1, limit)?;
    Ok(())
}

#[tokio::test]
async fn document_sources_recheck_records_relations_and_attached_files()
-> Result<()> {
    let selection = install();
    let installation_id = Uuid::parse_str(&selection.revision)?;
    let root = item(&selection);
    let mut source = item(&selection);
    source.body.documents.push("a".repeat(32));
    let mut edge = item(&selection);
    edge.definition.kind = "relation".into();
    edge.definition.symbol = "Link".into();
    edge.body.roles.insert(
        "participants".into(),
        vec![root.instance_id.clone(), source.instance_id.clone()],
    );
    let origin = DocumentOrigin::parse(
        &root.instance_id,
        root.revision,
        vec![
            (source.instance_id.clone(), source.revision),
            (edge.instance_id.clone(), edge.revision),
        ],
    )?;
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, inventory) =
        service(vec![root.clone(), source.clone(), edge.clone()], 3, None);
    api.document_sources(&user, &selection, &origin, installation_id)
        .await?;
    ensure!(
        inventory
            .revoked_read
            .set(source.instance_id.clone())
            .is_ok()
    );
    ensure!(
        api.document_sources(&user, &selection, &origin, installation_id)
            .await
            .is_err()
    );
    let root_only =
        DocumentOrigin::parse(&root.instance_id, root.revision, vec![])?;
    api.document_sources(&user, &selection, &root_only, installation_id)
        .await?;
    for change in [
        "file",
        "record",
        "relation",
        "endpoint",
        "retired",
        "workspace",
        "installation",
        "missing",
    ] {
        let mut record = source.clone();
        let mut link = edge.clone();
        match change {
            "file" => record.body.documents.push("d".repeat(32)),
            "record" => record.revision += 1,
            "relation" => link.revision += 1,
            "endpoint" => link
                .body
                .roles
                .entry("participants".into())
                .or_default()
                .push(Uuid::new_v4().to_string()),
            "retired" => record.state = "retired".into(),
            "workspace" => record.workspace_id = Uuid::new_v4().to_string(),
            "installation" => {
                record.installation_id = Uuid::new_v4().to_string()
            },
            _ => link.instance_id = Uuid::new_v4().to_string(),
        }
        let (api, _) = service(vec![root.clone(), record, link], 3, None);
        ensure!(
            api.document_sources(&user, &selection, &origin, installation_id)
                .await
                .is_err(),
            "Accepted a changed source"
        );
    }
    Ok(())
}

#[tokio::test]
async fn shared_endpoints_have_fresh_admission_per_operation() -> Result<()> {
    let installation = install();
    let root = item(&installation);
    let mut other = item(&installation);
    let outside = item(&installation);
    other
        .body
        .roles
        .insert("participants".into(), vec![outside.instance_id.clone()]);
    let mut rows = vec![root.clone(), other.clone(), outside.clone()];
    for _ in 0..7 {
        let mut edge = item(&installation);
        edge.definition.kind = "relation".into();
        edge.definition.symbol = "Link".into();
        edge.body.roles.insert(
            "participants".into(),
            vec![root.instance_id.clone(), other.instance_id.clone()],
        );
        rows.push(edge);
    }
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, store) = service(rows.clone(), 16, None);
    let view = api
        .model_context(&user, &installation, &root.instance_id)
        .await?;
    let members = view
        .get("instances")
        .and_then(Value::as_array)
        .context("Missing graph")?;
    assert_eq!(members.len(), 9);
    // The tenth record is an endpoint outside the one-hop projection.
    assert_eq!(store.admissions.load(Ordering::SeqCst), 20);
    store
        .change_on_reload
        .set(other.instance_id.clone())
        .map_err(|_| anyhow::anyhow!("Already configured"))?;
    ensure!(
        api.model_context(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    let (denied, _) = service(rows, 16, Some(outside.instance_id));
    ensure!(
        denied
            .model_context(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn projection_batches_live_reads_and_rejects_mixed_revisions()
-> Result<()> {
    let installation = install();
    let root = item(&installation);
    let mut targets = (0..15).map(|_| item(&installation)).collect::<Vec<_>>();
    targets.sort_by(|a, b| a.instance_id.cmp(&b.instance_id));
    let mut edge = item(&installation);
    edge.definition.kind = "relation".into();
    edge.definition.symbol = "Link".into();
    let mut expected = vec![root.instance_id.clone()];
    expected.extend(targets.iter().map(|item| item.instance_id.clone()));
    edge.body
        .roles
        .insert("participants".into(), expected.clone());
    expected.push(edge.instance_id.clone());
    targets.extend([root.clone(), edge]);
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, store) = service(targets, 32, None);
    let view = api
        .model_context(&user, &installation, &root.instance_id)
        .await?;
    let ids = view
        .get("instances")
        .and_then(Value::as_array)
        .context("No context")?
        .iter()
        .map(|item| {
            item.get("instance_id")
                .and_then(Value::as_str)
                .context("No pin")
        })
        .collect::<Result<Vec<_>>>()?;
    assert_eq!(ids, expected);
    // Each distinct member requires fresh live admission on traversal and
    // disclosure, independently of the number of incoming references.
    assert_eq!(store.admissions.load(Ordering::SeqCst), 2 * ids.len());
    let peak = store.concurrent_reads.load(Ordering::SeqCst);
    assert!(
        (2..=4).contains(&peak),
        "Unexpected read concurrency {peak}"
    );
    store
        .change_on_reload
        .set(root.instance_id.clone())
        .map_err(|_| anyhow::anyhow!("Already configured"))?;
    ensure!(
        api.model_context(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn analytics_rechecks_each_endpoint_and_never_grants_model_transfer()
-> Result<()> {
    let installation = install();
    let target = item(&installation);
    let mut relation = item(&installation);
    relation.definition.symbol = "Link".into();
    relation.definition.kind = "relation".into();
    relation
        .body
        .roles
        .insert("participants".into(), vec![target.instance_id.clone()]);
    let rows = vec![relation.clone(), target.clone()];
    let context = QueryContext::default();
    let principal = actor(&context);
    let id = relation.instance_id.as_str();
    let (api, store) = service(rows.clone(), 3, Some(id.into()));
    let record = api
        .analytical_instance(&principal, &installation, id)
        .await?;
    ensure!(record == relation);
    assert!(
        api.model_context(&principal, &installation, id)
            .await
            .is_err()
    );
    let mut foreign = actor(&context);
    foreign.tenant = "other";
    assert!(
        api.analytical_instance(&foreign, &installation, id)
            .await
            .is_err()
    );
    ensure!(store.revoked_read.set(target.instance_id).is_ok());
    assert!(
        api.analytical_instance(&principal, &installation, id)
            .await
            .is_err()
    );
    let (api, store) = service(rows, 3, None);
    ensure!(store.change_on_reload.set(id.into()).is_ok());
    assert!(
        api.analytical_instance(&principal, &installation, id)
            .await
            .is_err()
    );
    Ok(())
}

#[test]
fn knowledge_accepts_only_the_observation_selector() -> Result<()> {
    let request = json!({
        "operation": "knowledge",
        "instance_id": Uuid::new_v4().to_string(),
        "program": "Paths", "predicate": "Reach", "arguments": ["A", "B"],
    });
    let _: Query = serde_json::from_value(request.clone())?;
    for field in [
        "tenant_id",
        "program_bytes",
        "observations",
        "certificate",
        "revision",
        "source",
    ] {
        let mut injected = request.clone();
        injected
            .as_object_mut()
            .context("missing request")?
            .insert(field.into(), json!("untrusted"));
        ensure!(serde_json::from_value::<Query>(injected).is_err());
    }
    Ok(())
}

#[tokio::test]
async fn knowledge_rechecks_the_head_before_releasing_any_answer() -> Result<()>
{
    let installation = install();
    let row = item(&installation);
    let id = row.instance_id.clone();
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, inventory) = service(vec![row], 1, None);
    let query = || {
        serde_json::from_value::<Query>(json!({
            "operation": "knowledge", "instance_id": id, "program": "Paths",
            "predicate": "Reach", "arguments": ["A","B"]
        }))
    };
    ensure!(
        api.query(&user, &installation, query()?).await? ==
            json!("authorized")
    );
    inventory
        .change_on_reload
        .set(id.clone())
        .map_err(|_| anyhow::anyhow!("duplicate race"))?;
    ensure!(api.query(&user, &installation, query()?).await.is_err());
    inventory.revoked.store(true, Ordering::SeqCst);
    ensure!(api.query(&user, &installation, query()?).await.is_err());
    Ok(())
}

#[tokio::test]
async fn document_admission_is_bounded_and_repeated_before_release()
-> Result<()> {
    let installation = install();
    let mut root = item(&installation);
    root.body.documents = (1..=9).map(|id| format!("{id:032x}")).collect();
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, store) = service(vec![root.clone()], 1, None);
    let view = api
        .model_context(&user, &installation, &root.instance_id)
        .await?;
    assert_eq!(store.document_reads.load(Ordering::SeqCst), 18);
    assert_eq!(store.document_peak.load(Ordering::SeqCst), 4);
    for id in &root.body.documents {
        ensure!(!view.to_string().contains(id));
    }
    // A grant can disappear between the two passes on a single request.
    store.deny_document_at.store(28, Ordering::SeqCst);
    ensure!(
        api.model_context(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn endpoint_batches_share_the_document_limit() -> Result<()> {
    let installation = install();
    let root = item(&installation);
    let mut edge = item(&installation);
    edge.definition.kind = "relation".into();
    edge.definition.symbol = "Link".into();
    let mut rows = vec![root.clone()];
    for _ in 0..6 {
        let mut target = item(&installation);
        target.body.documents =
            (1..=5).map(|id| format!("{id:032x}")).collect();
        rows.push(target);
    }
    edge.body.roles.insert(
        "participants".into(),
        rows.iter().map(|row| row.instance_id.clone()).collect(),
    );
    rows.push(edge);
    let (api, store) = service(rows, 16, None);
    let context = QueryContext::default();
    let user = actor(&context);
    api.model_context(&user, &installation, &root.instance_id)
        .await?;
    assert_eq!(store.document_reads.load(Ordering::SeqCst), 60);
    assert_eq!(store.document_peak.load(Ordering::SeqCst), 4);
    Ok(())
}

#[tokio::test]
async fn disjoint_edges_overlap_without_changing_the_order_or_budget()
-> Result<()> {
    let installation = install();
    let root = item(&installation);
    let mut rows = vec![root.clone()];
    for id in 1..=4 {
        let mut target = item(&installation);
        target.body.documents.push(format!("{id:032x}"));
        let mut edge = item(&installation);
        edge.definition.kind = "relation".into();
        edge.definition.symbol = "Link".into();
        edge.body.roles.insert(
            "participants".into(),
            vec![root.instance_id.clone(), target.instance_id.clone()],
        );
        rows.extend([target, edge]);
    }
    let context = QueryContext::default();
    let user = actor(&context);
    for capacity in 1..=9_u8 {
        let (api, store) = service(rows.clone(), capacity, None);
        let view = api
            .model_context(&user, &installation, &root.instance_id)
            .await?;
        let expected = 1 + 2 * usize::from((capacity - 1) / 2);
        let members = view
            .get("instances")
            .and_then(Value::as_array)
            .context("No context")?;
        assert_eq!(members.len(), expected);
        for (node, row) in members.iter().zip(&rows) {
            assert_eq!(
                node.get("instance_id").and_then(Value::as_str),
                Some(row.instance_id.as_str())
            );
        }
        let candidates = usize::from(capacity - 1).min(4);
        assert_eq!(
            store.document_reads.load(Ordering::SeqCst),
            candidates + expected / 2
        );
        assert_eq!(store.document_peak.load(Ordering::SeqCst), candidates);
    }
    let (api, store) = service(rows, 9, None);
    store.deny_document_at.store(5, Ordering::SeqCst);
    ensure!(
        api.model_context(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn shared_endpoints_retain_each_edge_and_reject_a_changed_head()
-> Result<()> {
    let installation = install();
    let root = item(&installation);
    let mut shared = item(&installation);
    shared.body.documents.push("a".repeat(32));
    let mut rows = vec![root.clone(), shared.clone()];
    for _ in 0..4 {
        let mut edge = item(&installation);
        edge.definition.kind = "relation".into();
        edge.definition.symbol = "Link".into();
        edge.body.roles.insert(
            "participants".into(),
            vec![root.instance_id.clone(), shared.instance_id.clone()],
        );
        rows.push(edge);
    }
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, store) = service(rows.clone(), 6, None);
    let view = api
        .model_context(&user, &installation, &root.instance_id)
        .await?;
    let members = view
        .get("instances")
        .and_then(Value::as_array)
        .context("No context")?;
    assert_eq!(members.len(), rows.len());
    for (node, row) in members.iter().zip(&rows) {
        assert_eq!(
            node.get("instance_id").and_then(Value::as_str),
            Some(row.instance_id.as_str())
        );
    }
    assert_eq!(store.document_reads.load(Ordering::SeqCst), 2);
    store
        .change_on_reload
        .set(shared.instance_id)
        .map_err(|_| anyhow::anyhow!("Already changing"))?;
    ensure!(
        api.model_context(&user, &installation, &root.instance_id)
            .await
            .is_err()
    );
    Ok(())
}

#[tokio::test]
async fn relation_search_bounds_live_endpoint_and_document_checks()
-> Result<()> {
    let installation = install();
    let context = QueryContext::default();
    let user = actor(&context);
    let mut targets = (0..13).map(|_| item(&installation)).collect::<Vec<_>>();
    for target in &mut targets {
        target.body.documents = vec!["a".repeat(32), "b".repeat(32)];
    }
    let mut edge = item(&installation);
    edge.definition.kind = "relation".into();
    edge.definition.symbol = "Link".into();
    edge.body.roles.insert(
        "participants".into(),
        targets.iter().map(|row| row.instance_id.clone()).collect(),
    );
    let query = || {
        serde_json::from_value(json!({
            "operation": "search", "symbol": "Link", "instance_id": edge.instance_id
        }))
    };
    let denied = targets
        .last()
        .context("Missing participant")?
        .instance_id
        .clone();
    targets.push(edge.clone());
    let (api, store) = service(targets, 32, None);
    assert_eq!(
        api.query(&user, &installation, query()?).await?,
        json!([edge])
    );
    assert_eq!(store.admissions.load(Ordering::SeqCst), 14);
    assert_eq!(store.document_reads.load(Ordering::SeqCst), 26);
    assert!(store.document_peak.load(Ordering::SeqCst) <= 4);
    let peak = store.concurrent_reads.load(Ordering::SeqCst);
    assert!(
        (2..=4).contains(&peak),
        "Unexpected endpoint concurrency {peak}"
    );

    store.deny_document_at.store(27, Ordering::SeqCst);
    assert_eq!(api.query(&user, &installation, query()?).await?, json!([]));
    ensure!(store.revoked_read.set(denied).is_ok());
    ensure!(api.query(&user, &installation, query()?).await.is_err());
    Ok(())
}

#[tokio::test]
async fn paged_document_reauthorizes_the_last_record_and_file() -> Result<()> {
    let selection = install();
    let installation_id = Uuid::parse_str(&selection.revision)?;
    let mut rows = (0..86).map(|_| item(&selection)).collect::<Vec<_>>();
    rows.sort_by(|a, b| a.instance_id.cmp(&b.instance_id));
    let last = rows
        .last_mut()
        .ok_or_else(|| anyhow::anyhow!("No last source"))?;
    last.body.documents.push("a".repeat(32));
    let denied = last.instance_id.clone();
    let root = rows.first().ok_or_else(|| anyhow::anyhow!("No root"))?;
    let pins: Vec<_> = rows
        .iter()
        .map(|r| (r.instance_id.clone(), r.revision))
        .collect();
    let pages = || pins.chunks(64).map(<[_]>::to_vec).collect();
    let origin = DocumentOrigin::paged(
        &root.instance_id,
        root.revision,
        rows.len(),
        pages(),
    )?;
    let mut stale: Vec<Vec<_>> = pages();
    if let Some((_, revision)) =
        stale.last_mut().and_then(|page| page.last_mut())
    {
        *revision += 1;
    }
    let outdated = DocumentOrigin::paged(
        &root.instance_id,
        root.revision,
        rows.len(),
        stale,
    )?;
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, store) = service(rows, 64, None);
    api.document_sources(&user, &selection, &origin, installation_id)
        .await?;
    assert_eq!(store.admissions.load(Ordering::SeqCst), 86);
    assert_eq!(store.document_reads.load(Ordering::SeqCst), 1);
    ensure!(
        api.document_sources(&user, &selection, &outdated, installation_id)
            .await
            .is_err()
    );
    store.deny_document_at.store(2, Ordering::SeqCst);
    ensure!(
        api.document_sources(&user, &selection, &origin, installation_id)
            .await
            .is_err()
    );
    ensure!(store.revoked_read.set(denied).is_ok());
    ensure!(
        api.document_sources(&user, &selection, &origin, installation_id)
            .await
            .is_err()
    );
    assert!(store.concurrent_reads.load(Ordering::SeqCst) <= 4);
    Ok(())
}

#[tokio::test]
async fn document_pin_batches_do_not_multiply_endpoint_concurrency()
-> Result<()> {
    let selection = install();
    let installation_id = Uuid::parse_str(&selection.revision)?;
    let root = item(&selection);
    let mut rows = vec![root.clone()];
    let mut pins = Vec::new();
    for _ in 0..7 {
        let mut edge = item(&selection);
        edge.definition.kind = "relation".into();
        edge.definition.symbol = "Link".into();
        let endpoints = (0..5).map(|_| item(&selection)).collect::<Vec<_>>();
        edge.body.roles.insert(
            "participants".into(),
            endpoints
                .iter()
                .map(|row| row.instance_id.clone())
                .collect(),
        );
        pins.push((edge.instance_id.clone(), edge.revision));
        rows.extend(endpoints);
        rows.push(edge);
    }
    let origin =
        DocumentOrigin::parse(&root.instance_id, root.revision, pins)?;
    let context = QueryContext::default();
    let user = actor(&context);
    let (api, store) = service(rows, 64, None);
    api.document_sources(&user, &selection, &origin, installation_id)
        .await?;
    assert_eq!(store.admissions.load(Ordering::SeqCst), 43);
    assert!(store.concurrent_reads.load(Ordering::SeqCst) <= 4);
    Ok(())
}

#[tokio::test]
async fn search_classifies_endpoint_failures_in_canonical_order() -> Result<()>
{
    let installation = install();
    let context = QueryContext::default();
    let user = actor(&context);
    let mut edge = item(&installation);
    edge.definition.kind = "relation".into();
    edge.definition.symbol = "Link".into();
    let mut first = item(&installation);
    let mut last = item(&installation);
    if first.instance_id > last.instance_id {
        std::mem::swap(&mut first, &mut last);
    }
    // A missing second reference fails immediately. The first is a slower
    // document denial which must filter out this row just as in a serial scan.
    first.body.documents.push("d".repeat(32));
    edge.body.roles.insert(
        "participants".into(),
        vec![last.instance_id, first.instance_id.clone()],
    );
    let (api, _) = service(vec![first, edge], 4, None);
    let query =
        serde_json::from_value(json!({"operation":"search","symbol":"Link"}))?;
    assert_eq!(api.query(&user, &installation, query).await?, json!([]));
    Ok(())
}
