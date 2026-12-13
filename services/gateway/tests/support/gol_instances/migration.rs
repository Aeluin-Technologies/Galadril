//! Exercise cyclic references through the forced-RLS PostgreSQL adapter.

use anyhow::{Result, ensure};
use galadril_ontology::instance::InstanceReference;

use super::super::{
    Instance, InstanceCommit, InstanceQuery, InstanceStore, PgInstanceStore,
};
use super::fixture::{Guard, create, sample_scope, update};

fn link(source: &mut InstanceCommit, target: &Instance) -> Result<()> {
    source
        .instance
        .body
        .roles
        .insert("peer".into(), vec![target.instance_id.clone()]);
    source.validated.references = vec![InstanceReference {
        member: "peer".into(),
        instance_id: target.instance_id.clone(),
        target: target.definition.target()?,
    }];
    Ok(())
}

fn upgrade(row: &Instance) -> InstanceCommit {
    let mut next = update(row);
    next.migrate_from = Some(row.definition.clone());
    let pin = &mut next.instance.definition;
    pin.module_version = "2.0.0".into();
    pin.generation = "d".repeat(32);
    pin.sha256 = "e".repeat(64);
    next.validated.business_key = None;
    next
}

pub(super) async fn assert_atomic_cycle(
    store: &PgInstanceStore,
) -> Result<()> {
    let scope = sample_scope();
    let allowed = Guard(true);
    let mut seed = create(&scope);
    seed.validated.business_key = None;
    let first = store.commit(&scope, &seed, &allowed).await?;
    let mut other = create(&scope);
    other.validated.business_key = None;
    link(&mut other, &first)?;
    let right = store.commit(&scope, &other, &allowed).await?;
    let mut close = update(&first);
    close.validated.business_key = None;
    link(&mut close, &right)?;
    let left = store.commit(&scope, &close, &allowed).await?;

    let mut one = upgrade(&left);
    let mut two = upgrade(&right);
    link(&mut one, &two.instance)?;
    link(&mut two, &one.instance)?;
    ensure!(store.commit(&scope, &one, &allowed).await.is_err());
    let mut plan = [one, two];
    ensure!(store.migrate(&scope, &plan, &Guard(false)).await.is_err());
    for row in [&left, &right] {
        ensure!(
            store.get(&scope, &row.instance_id).await?.as_ref() == Some(row)
        );
    }

    store.migrate(&scope, &plan, &allowed).await?;
    plan.reverse();
    store.migrate(&scope, &plan, &allowed).await?;
    ensure!(store.migrate(&scope, &plan, &Guard(false)).await.is_err());
    for cmd in &plan {
        let query = InstanceQuery {
            symbol: "Item".into(),
            related_to: Some(cmd.instance.instance_id.clone()),
            limit: 2,
            ..InstanceQuery::default()
        };
        let peers = store.search(&scope, &query).await?;
        ensure!(
            matches!(peers.as_slice(), [peer] if peer.instance_id != cmd.instance.instance_id &&
                peer.definition.module_version == "2.0.0")
        );
        ensure!(
            store.get(&scope, &cmd.instance.instance_id).await?.as_ref() ==
                Some(&cmd.instance)
        );
    }
    let [mut changed, untouched] = plan;
    changed.instance.body.fields.clear();
    ensure!(
        store
            .migrate(&scope, &[changed, untouched], &allowed)
            .await
            .is_err()
    );
    Ok(())
}
