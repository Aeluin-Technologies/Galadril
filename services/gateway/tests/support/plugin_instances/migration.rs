//! A migration must withstand revocation between validation and commit.

use std::sync::atomic::Ordering;

use anyhow::{Context, Result, ensure};
use serde_json::json;
use uuid::Uuid;

use super::fixture::{actor, install, item, service};
use crate::application::usecases::authorization::QueryContext;

#[tokio::test]
async fn migration_checks_every_member_and_rechecks_live_release() -> Result<()>
{
    let installation = install();
    let context = QueryContext::default();
    let user = actor(&context);
    let left = item(&installation);
    let right = item(&installation);
    let mut pin = left.definition.clone();
    pin.module_version = "2.0.0".into();
    pin.generation = "d".repeat(32);
    pin.sha256 = "e".repeat(64);
    let command = |id: &str| {
        json!({
            "definition":pin,
            "migrate_from":left.definition,
            "request_id":Uuid::new_v4().to_string(),
            "instance_id":id,
            "expected_revision":1,
            "state":"active",
            "body":{}
        })
    };
    let first = command(&left.instance_id);
    let second = command(&right.instance_id);
    let group = |members: serde_json::Value| {
        serde_json::from_value(json!({"replacements":members}))
    };
    let (api, store) = service(vec![left, right], 2, None);
    let mut expired = second.clone();
    *expired.get_mut("body").context("Missing body")? =
        json!({"documents":["d".repeat(32)]});
    for invalid in [json!([]), json!([first, first]), json!([first, expired])]
    {
        ensure!(
            api.migrate(&user, &installation, group(invalid)?)
                .await
                .is_err()
        );
        ensure!(!store.committed.load(Ordering::SeqCst));
    }
    store.expire_at_commit.store(true, Ordering::SeqCst);
    ensure!(
        api.migrate(&user, &installation, group(json!([first, second]))?)
            .await
            .is_err()
    );
    ensure!(store.revoked.load(Ordering::SeqCst));
    ensure!(!store.committed.load(Ordering::SeqCst));
    Ok(())
}
