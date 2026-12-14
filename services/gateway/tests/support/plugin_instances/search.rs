use std::sync::atomic::Ordering;

use serde_json::json;

use super::super::{InstanceBody, Replacement, Result, Uuid};
use super::fixture::{actor, install, item, service};
use crate::application::usecases::authorization::QueryContext;

#[tokio::test]
async fn stale_attachments_do_not_block_unlink_or_unrelated_exact_matches()
-> Result<()> {
    let installation = install();
    let mut stale = item(&installation);
    stale.body.documents.push("d".repeat(32));
    let mut valid = item(&installation);
    valid
        .body
        .fields
        .insert("label".into(), json!(["one", "two"]));
    let (api, store) = service(vec![stale.clone(), valid.clone()], 4, None);
    let context = QueryContext::default();
    let user = actor(&context);
    for (filter, count) in [(json!(["one"]), 0), (json!(["one", "two"]), 1)] {
        let query = serde_json::from_value(
            json!({"operation":"search","symbol":"Item","fields":{"label":filter}}),
        )?;
        let result = api.query(&user, &installation, query).await?;
        assert_eq!(result.as_array().map(Vec::len), Some(count));
    }
    let unlink = Replacement {
        request_id: Uuid::new_v4().to_string(),
        instance_id: stale.instance_id,
        expected_revision: 1,
        definition: stale.definition,
        state: "active".into(),
        body: InstanceBody::default(),
        migrate_from: None,
        document_import: None,
    };
    api.commit(&user, &installation, unlink).await?;
    assert!(store.committed.load(Ordering::SeqCst));
    Ok(())
}

#[tokio::test]
async fn exact_search_distinguishes_exhaustion_from_the_last_full_page()
-> Result<()> {
    let installation = install();
    let context = QueryContext::default();
    let user = actor(&context);
    for size in [255, 256, 257] {
        let mut rows: Vec<_> =
            (0..size).map(|_| item(&installation)).collect();
        rows.sort_by(|a, b| a.instance_id.cmp(&b.instance_id));
        let Some(selected) = rows.last().cloned() else {
            anyhow::bail!("Missing test row");
        };
        let (api, _) = service(rows, 4, None);
        let lookup = serde_json::from_value(
            json!({"operation":"search","symbol":"Item","instance_id":selected.instance_id}),
        )?;
        assert_eq!(
            api.query(&user, &installation, lookup).await?,
            json!([selected])
        );
        let query = serde_json::from_value(
            json!({"operation":"search","symbol":"Item","fields":{"name":"absent"}}),
        )?;
        let result = api.query(&user, &installation, query).await;
        if size > 256 {
            assert!(result.is_err());
        } else {
            assert_eq!(result?, json!([]));
        }
    }
    Ok(())
}
