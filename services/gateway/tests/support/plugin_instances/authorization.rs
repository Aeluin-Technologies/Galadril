use std::sync::atomic::Ordering;

use serde_json::json;

use super::super::{
    Context, Instance, Query, Replacement, Result, Uuid, Value, ensure,
};
use super::fixture::{actor, install, item, service};
use crate::application::usecases::authorization::QueryContext;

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
    let rows = vec![root.clone(), other.clone(), edge];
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
